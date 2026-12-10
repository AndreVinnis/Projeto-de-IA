import json
import time
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from celery.utils.log import get_task_logger
from sqlalchemy import insert
from sqlalchemy.exc import IntegrityError

from app.agente import ganchos as ganchos_agente
from app.ai import consumo as consumo_normalizacao
from app.ai.embeddings import gerar_embeddings, selecionar_candidatos_similares, serializar_embedding
from app.ai.normalizador_produtos import ItemParaNormalizar, sugerir_normalizacao
from app.core.config import settings
from app.core.database import SessionLocal
from app.core.email import enviar_email
from app.contagem import filtro_nomes
from app.contagem.marca import marcas_na_descricao, marca_na_descricao
from app.contagem.marca import normalizar_texto as normalizar_marca
from app.contagem.motor import atribuir_marcas, recalcular_contagem
from app.contagem.nome_canonico import chave_nome_canonico, limpar_nome_canonico
from app.core import trava_contagem, trava_normalizacao, trava_reprocessamento
from app.core.tokens import gerar_token_aprovacao
from app.models.models import (
    AprovacaoFiltroNormalizacao,
    ArquivoLote,
    ClienteCaso,
    EventoNFe,
    ExecucaoReprocessamento,
    ItemNota,
    LogAuditoria,
    Lote,
    Nota,
    NotaReferencia,
    ProdutoCanonico,
    RoleUsuario,
    SituacaoNota,
    StatusCadastro,
    StatusProcessamento,
    StatusRevisao,
    SugestaoNormalizacao,
    TipoNota,
    Usuario,
)
from app.contagem.eventos import (  # noqa: F401 -- reexportados (testes importam daqui)
    CSTAT_EVENTO_REGISTRADO,
    TIPOS_CANCELAMENTO,
    TP_AMB_PRODUCAO,
    evento_registrado,
)
from app.parsers.evento_parser import (
    TIPO_NFE_REFERENCIADA,
    EventoParseError,
    parse_evento_xml,
)
from app.parsers.nfe_parser import NFeParseError, classificar_tipo, parse_nfe_xml
from app.reprocessamento.registro import REPROCESSAMENTOS
from app.workers.celery_app import celery_app

logger = get_task_logger(__name__)

TAMANHO_LOTE_IA = 50

# Cada lote da normalização é enviado, salvo (commit) e só então o próximo
# segue. Um lote que falha é tentado de novo até TENTATIVAS_POR_LOTE vezes
# no total, com as esperas abaixo entre uma tentativa e outra; na última
# falha a task para e devolve o erro, mantendo os lotes anteriores já
# salvos. É a única camada de retry das chamadas ao Claude -- o normalizador
# não usa retry_anthropic, senão cada tentativa daqui viraria até 3 chamadas.
# (gerar_embeddings mantém o retry_gemini próprio, para erros transitórios
# do Gemini dentro de uma mesma tentativa.)
TENTATIVAS_POR_LOTE = 3
ESPERAS_ENTRE_TENTATIVAS = (10, 30)

# Pré-filtro por embeddings: catálogos até esse tamanho continuam indo
# inteiros no prompt (comportamento e precisão de hoje, sem custo extra de
# embedding). Acima disso, cada lote recebe só a união dos TOP_K_CANDIDATOS
# canônicos mais similares (cosseno) a cada descrição do lote, capada em
# MAX_CANDIDATOS_POR_LOTE -- ver app/ai/embeddings.py.
LIMIAR_FILTRO_EMBEDDING = 150
TOP_K_CANDIDATOS = 15
MAX_CANDIDATOS_POR_LOTE = 150


def _atualizar_status_arquivo_lote(db, arquivo_lote_id: int, resultado: dict) -> None:
    """
    Grava o desfecho terminal do processamento na linha ArquivoLote
    correspondente. Chamada a partir do `finally` de processar_xml_nfe só
    quando há de fato um resultado terminal (sucesso, duplicado ou erro sem
    mais tentativas) -- uma exceção que ainda vai ser retentada não passa por
    aqui, para não sobrescrever o PROCESSANDO com um ERRO prematuro.
    """
    arquivo_lote = db.get(ArquivoLote, arquivo_lote_id)
    if arquivo_lote is None:
        return  # não deveria acontecer, mas não é motivo para derrubar a task

    if resultado["status"] == "ok":
        arquivo_lote.status = StatusProcessamento.SUCESSO
        arquivo_lote.nota_id = resultado.get("nota_id")
    elif resultado["status"] == "ja_existente":
        arquivo_lote.status = StatusProcessamento.DUPLICADO
        # Diz ao usuário qual registro já existia (reaproveita motivo_erro,
        # que o relatório do lote já exibe para todo status).
        arquivo_lote.motivo_erro = resultado.get("motivo")
    elif resultado["status"] == "evento":
        # Nunca preenche nota_id aqui -- routes_notas.py busca ArquivoLote
        # por nota_id com .one_or_none() e um outerjoin que assume no máximo
        # um arquivo por nota; o rastro do arquivo de evento vive em
        # EventoNFe.arquivo_lote_id.
        arquivo_lote.status = StatusProcessamento.EVENTO
        arquivo_lote.motivo_erro = resultado.get("motivo")  # efeito do evento, em texto curto
    else:  # "erro" ou "erro_inesperado"
        arquivo_lote.status = StatusProcessamento.ERRO
        arquivo_lote.motivo_erro = resultado.get("motivo")

    lote_id = arquivo_lote.lote_id
    db.commit()

    _disparar_varredura_se_lote_terminou(db, lote_id)


def _disparar_varredura_se_lote_terminou(db, lote_id: str) -> None:
    """
    Dispara aplicar_eventos_pendentes assim que o último ArquivoLote do lote
    chega a um status terminal, em vez de um countdown fixo depois do
    enfileiramento (routes_upload.py chegou a usar um countdown de 60s, mas
    o tamanho do lote não tem relação com esse número -- um lote grande pode
    não ter terminado, e um pequeno já terminou bem antes).

    A consulta roda em transação nova, aberta depois do commit acima -- vê o
    estado mais recente de todo ArquivoLote do lote, inclusive os que outros
    workers acabaram de commitar (mesma invariante de leitura cruzada usada
    em _aplicar_efeito_evento). Mais de um arquivo pode terminar "ao mesmo
    tempo" e cada um ver zero pendentes, disparando a varredura mais de uma
    vez -- inofensivo, porque aplicar_eventos_pendentes é idempotente.
    """
    pendentes = (
        db.query(ArquivoLote.id)
        .filter(
            ArquivoLote.lote_id == lote_id,
            ArquivoLote.status.in_(
                [StatusProcessamento.PENDENTE, StatusProcessamento.PROCESSANDO]
            ),
        )
        .first()
    )
    if pendentes is not None:
        return  # ainda tem arquivo do lote em andamento

    lote = db.get(Lote, lote_id)
    if lote is not None:
        aplicar_eventos_pendentes.delay(lote.cliente_caso_id)
        ganchos_agente.ao_concluir_upload(lote.cliente_caso_id, lote_id)


@celery_app.task(name="agente_janela_expirou")
def agente_janela_expirou(cliente_caso_id: int, marca: str) -> None:
    ganchos_agente.ao_expirar_janela(cliente_caso_id, marca)


def _marcar_processando(db, arquivo_lote_id: int) -> None:
    """
    Marca o início do processamento com commit imediato, antes de qualquer
    trabalho de fato. Separa "nunca foi processado" (PENDENTE) de "começou e
    morreu no meio" (PROCESSANDO sem nunca virar um status terminal) -- antes
    os dois casos eram indistinguíveis se o worker morresse (kill -9/OOM)
    durante o processamento, e o ArquivoLote ficava preso em PENDENTE para
    sempre.
    """
    arquivo_lote = db.get(ArquivoLote, arquivo_lote_id)
    if arquivo_lote is None:
        return
    arquivo_lote.status = StatusProcessamento.PROCESSANDO
    db.commit()


def _evento_cancela_nota(evento: EventoNFe) -> bool:
    """Política de quando um evento tem efeito jurídico sobre a nota --
    mantida separada do parser (app/parsers/evento_parser.py só extrai
    dados), no mesmo espírito de app/core/sql_seguranca.py: a leitura não
    decide, a regra decide."""
    return evento.tipo_evento in TIPOS_CANCELAMENTO and evento_registrado(evento.cstat, evento.tp_amb)


def aplicar_cancelamentos_retroativos(db, cliente_caso_id: int | None = None) -> list[tuple[int, int]]:
    """Cancela as notas de eventos de cancelamento já gravados como
    `aplicado=True` sem efeito (o 110112 era só armazenado antes de passar a
    cancelar). Idempotente: nota já cancelada não é tocada, e rodar de novo
    não muda nada. Devolve [(nota_id, cliente_caso_id)] das notas canceladas
    agora (vazio se nada mudou). Faz commit."""
    consulta = db.query(EventoNFe).filter(
        EventoNFe.tipo_evento.in_(sorted(TIPOS_CANCELAMENTO)),
        EventoNFe.aplicado.is_(True),
    )
    if cliente_caso_id is not None:
        consulta = consulta.filter(EventoNFe.cliente_caso_id == cliente_caso_id)
    canceladas: list[tuple[int, int]] = []
    for evento in consulta.order_by(EventoNFe.id).all():
        if not _evento_cancela_nota(evento):
            continue
        nota = (
            db.query(Nota)
            .filter(Nota.chave_acesso == evento.chave_acesso, Nota.cliente_caso_id == evento.cliente_caso_id)
            .one_or_none()
        )
        if nota is None:
            continue
        if evento.nota_id is None:
            evento.nota_id = nota.id
        if nota.situacao != SituacaoNota.CANCELADA:
            nota.situacao = SituacaoNota.CANCELADA
            nota.cancelada_em = evento.data_evento
            canceladas.append((nota.id, nota.cliente_caso_id))
    db.commit()
    return canceladas


def _aplicar_efeito_evento(db, evento_id: int) -> None:
    """
    Aplica o efeito de um evento sobre a nota correspondente, se a nota já
    existir e o evento for elegível (ver _evento_cancela_nota). Idempotente:
    pode ser chamado de novo para o mesmo evento sem duplicar efeito, e sem
    reverter uma nota já cancelada.

    Só deve ser chamado a partir de uma transação aberta DEPOIS do commit do
    registro (evento ou nota) que disparou a checagem -- nunca antes. Sob
    REPEATABLE READ (default do MySQL/InnoDB), o read view nasce na primeira
    leitura da transação, não no BEGIN; ler no mesmo bloco que ainda vai
    commitar enxergaria um snapshot anterior ao commit do lado oposto
    (nota↔evento processados em paralelo por workers diferentes) e o efeito
    se perderia em silêncio. Isso está garantido hoje porque cada chamada
    ocorre logo após um db.commit() desta mesma função chamadora.
    """
    evento = db.get(EventoNFe, evento_id)
    if evento is None or evento.aplicado:
        return

    nota = (
        db.query(Nota)
        .filter(Nota.chave_acesso == evento.chave_acesso, Nota.cliente_caso_id == evento.cliente_caso_id)
        .one_or_none()
    )
    if nota is None:
        return  # órfão -- aplicado quando a nota desta chave for importada

    evento.nota_id = nota.id

    if _evento_cancela_nota(evento):
        # UPDATE condicional em vez de SELECT ... FOR UPDATE como sonda: em
        # REPEATABLE READ, FOR UPDATE numa chave que talvez não exista toma
        # gap lock e monta ciclo com o outro lado (deadlock 1213). O WHERE
        # abaixo já torna a operação um no-op se a nota já estiver cancelada.
        db.query(Nota).filter(Nota.id == nota.id, Nota.situacao != SituacaoNota.CANCELADA).update(
            {"situacao": SituacaoNota.CANCELADA, "cancelada_em": evento.data_evento}
        )

    evento.aplicado = True
    db.commit()


def _aplicar_eventos_pendentes_da_chave(db, chave_acesso: str, cliente_caso_id: int) -> None:
    """Aplica todo evento ainda não aplicado daquela chave, assim que a nota
    aparece (seja porque acabou de ser criada, seja num reprocessamento que
    caiu no ramo "já existente"). Falha aqui não pode derrubar o sucesso de
    quem chamou -- o evento continua com aplicado=False e é pego depois pela
    task aplicar_eventos_pendentes."""
    try:
        pendentes = (
            db.query(EventoNFe.id)
            .filter(
                EventoNFe.chave_acesso == chave_acesso,
                EventoNFe.cliente_caso_id == cliente_caso_id,
                EventoNFe.aplicado.is_(False),
            )
            .all()
        )
        for (evento_id,) in pendentes:
            _aplicar_efeito_evento(db, evento_id)
    except Exception:  # noqa: BLE001
        db.rollback()


def _descrever_efeito_evento(evento: EventoNFe) -> str:
    """Frase curta do que o evento fez, para ArquivoLote.motivo_erro. Chamar
    depois de aplicar os eventos pendentes da chave (evento já refrescado)."""
    tipo = evento.tipo_evento
    if tipo == TIPO_NFE_REFERENCIADA:
        if evento.chave_referenciadora:
            return f"Evento {tipo} (NF-e referenciada por {evento.chave_referenciadora}) registrado"
        return f"Evento {tipo} (NF-e referenciada) registrado, chave referenciadora não encontrada no XML"
    if not evento.aplicado or evento.nota_id is None:
        return f"Evento {tipo} registrado, aguardando nota"
    if tipo in TIPOS_CANCELAMENTO:
        if _evento_cancela_nota(evento):
            return f"Evento {tipo} (Cancelamento) aplicado à nota id {evento.nota_id}"
        return (
            f"Evento {tipo} (Cancelamento) registrado na nota id {evento.nota_id}, "
            f"sem efeito (cStat {evento.cstat or 'ausente'})"
        )
    return f"Evento {tipo} registrado na nota id {evento.nota_id}"


def _processar_evento(db, caminho_arquivo: str, cliente_caso_id: int, arquivo_lote_id: int) -> dict:
    """Persiste um evento de NF-e e tenta aplicar o efeito imediatamente
    (a nota pode já existir). Chamado só depois que parse_nfe_xml falhou
    (ver processar_xml_nfe) -- se parse_evento_xml também falhar, quem
    decide o que reportar é o chamador, não esta função."""
    evento_dto = parse_evento_xml(caminho_arquivo)
    # Nunca NULL: MySQL/SQLite não aplicam UNIQUE entre linhas com NULL na
    # coluna, e cstat entra na chave natural do evento (ver EventoNFe).
    cstat = evento_dto.cstat or ""
    protocolo = evento_dto.protocolo or ""
    chave_referenciadora = evento_dto.chave_referenciadora or ""

    evento = EventoNFe(
        cliente_caso_id=cliente_caso_id,
        chave_acesso=evento_dto.chave_acesso,
        tipo_evento=evento_dto.tipo_evento,
        numero_sequencia=evento_dto.numero_sequencia,
        descricao_evento=evento_dto.descricao_evento,
        data_evento=evento_dto.data_evento,
        justificativa=evento_dto.justificativa,
        tp_amb=evento_dto.tp_amb,
        protocolo=protocolo,
        chave_referenciadora=chave_referenciadora,
        chave_documento=evento_dto.chave_documento or None,
        cstat=cstat,
        motivo=evento_dto.motivo,
        arquivo_lote_id=arquivo_lote_id,
        arquivo_origem=caminho_arquivo,
    )
    db.add(evento)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        # Reupload do mesmo evento (mesma chave+tipo+sequência+cstat+protocolo
        # +chave referenciadora, dentro do mesmo caso) -- trata como duplicado, mas ainda tenta aplicar
        # pendente: o primeiro upload pode ter chegado antes da nota
        # existir. Filtra por cliente_caso_id também: sem isso, o mesmo
        # evento importado em dois casos colidiria na unique e o segundo
        # caso leria (e "aplicaria pendente" para) a linha do primeiro.
        evento = (
            db.query(EventoNFe)
            .filter_by(
                cliente_caso_id=cliente_caso_id,
                chave_acesso=evento_dto.chave_acesso,
                tipo_evento=evento_dto.tipo_evento,
                numero_sequencia=evento_dto.numero_sequencia,
                cstat=cstat,
                protocolo=protocolo,
                chave_referenciadora=chave_referenciadora,
            )
            .one_or_none()
        )
        if evento is None:
            # IntegrityError por outro motivo (FK inválida etc.) -- não é
            # duplicata de verdade, deixa subir para o retry genérico em vez
            # de mascarar como "ja_existente".
            raise
        _aplicar_eventos_pendentes_da_chave(db, evento.chave_acesso, cliente_caso_id)
        return {
            "status": "ja_existente",
            "chave_acesso": evento_dto.chave_acesso,
            "motivo": (
                f"Evento já importado (tipo {evento_dto.tipo_evento}, "
                f"chave {evento_dto.chave_acesso}, protocolo {protocolo or 'ausente'})"
            ),
        }

    _aplicar_eventos_pendentes_da_chave(db, evento.chave_acesso, cliente_caso_id)
    db.refresh(evento)  # aplicado/nota_id podem ter mudado nesta varredura

    return {
        "status": "evento",
        "chave_acesso": evento_dto.chave_acesso,
        "tipo_evento": evento_dto.tipo_evento,
        "motivo": _descrever_efeito_evento(evento),
    }


@celery_app.task(
    name="processar_xml_nfe",
    bind=True,
    acks_late=True,
    reject_on_worker_lost=True,
    max_retries=3,
)
def processar_xml_nfe(
    self, caminho_arquivo: str, cnpj_cliente: str, cliente_caso_id: int, arquivo_lote_id: int
) -> dict:
    """
    Processa um único arquivo XML de NF-e OU de evento de NF-e:
    1. Tenta parsing determinístico de nota; se não achar <infNFe>, tenta
       parsing de evento (cancelamento, carta de correção, manifestação).
       Se os dois falharem, reporta o erro do parser de NOTA (é o caminho
       comum, e é a mensagem que o usuário já conhece para XML malformado).
    2. Nota: classifica entrada/saída, persiste nota + itens, e aplica
       qualquer evento pendente daquela chave (pode ter chegado antes).
    3. Evento: persiste em EventoNFe e aplica o efeito na nota se ela já
       existir (ver _aplicar_efeito_evento) -- senão fica órfão até a nota
       chegar num upload futuro.
    4. Atualiza o ArquivoLote correspondente (criado antes do enfileiramento,
       em routes_upload.py) com o desfecho do processamento.

    acks_late+reject_on_worker_lost: se o worker morrer no meio, a mensagem
    volta pra fila e outra execução tenta de novo -- seguro porque
    chave_acesso é UNIQUE e a checagem de `existente` abaixo já trata
    reprocessamento do mesmo arquivo sem duplicar Nota/ItemNota.
    """
    db = SessionLocal()
    resultado: dict | None = None
    try:
        _marcar_processando(db, arquivo_lote_id)

        try:
            nota_dto = parse_nfe_xml(caminho_arquivo)
        except NFeParseError as erro_nota:
            # Escopo estreito de propósito: classificar_tipo (chamado só
            # abaixo, fora deste try) também levanta NFeParseError, e não
            # pode cair aqui -- senão uma nota legítima com CNPJ divergente
            # do cliente do caso seria mandada, errado, para o parser de
            # evento.
            try:
                resultado = _processar_evento(db, caminho_arquivo, cliente_caso_id, arquivo_lote_id)
                return resultado
            except EventoParseError:
                # Nem nota nem evento -- reporta o erro ORIGINAL do parser
                # de nota, que é o caminho comum e a mensagem já conhecida.
                db.rollback()
                resultado = {"status": "erro", "arquivo": caminho_arquivo, "motivo": str(erro_nota)}
                return resultado

        tipo = classificar_tipo(nota_dto, cnpj_cliente)

        existente = db.query(Nota).filter_by(chave_acesso=nota_dto.chave_acesso).first()
        if existente:
            _aplicar_eventos_pendentes_da_chave(db, existente.chave_acesso, cliente_caso_id)
            resultado = {
                "status": "ja_existente",
                "chave_acesso": nota_dto.chave_acesso,
                "motivo": (
                    f"Chave já importada (nota id {existente.id}, caso {existente.cliente_caso_id})"
                ),
            }
            return resultado

        nota = Nota(
            chave_acesso=nota_dto.chave_acesso,
            tipo=TipoNota(tipo),
            numero=nota_dto.numero,
            serie=nota_dto.serie,
            data_emissao=nota_dto.data_emissao,
            emitente_cnpj=nota_dto.emitente_cnpj,
            emitente_nome=nota_dto.emitente_nome,
            destinatario_cnpj=nota_dto.destinatario_cnpj,
            destinatario_nome=nota_dto.destinatario_nome,
            valor_total=nota_dto.valor_total,
            cliente_caso_id=cliente_caso_id,
            arquivo_origem=caminho_arquivo,
            tp_nf=nota_dto.tp_nf,
            fin_nfe=nota_dto.fin_nfe,
            natureza_operacao=nota_dto.natureza_operacao,
            modalidade_frete=nota_dto.modalidade_frete,
            tem_transporte=nota_dto.tem_transporte,
        )
        db.add(nota)
        db.flush()  # garante nota.id antes de criar os itens

        for chave_referenciada in nota_dto.chaves_referenciadas:
            db.add(NotaReferencia(nota_id=nota.id, chave_referenciada=chave_referenciada))

        for item_dto in nota_dto.itens:
            db.add(
                ItemNota(
                    nota_id=nota.id,
                    numero_item=item_dto.numero_item,
                    codigo_produto=item_dto.codigo_produto,
                    descricao_original=item_dto.descricao_original,
                    ncm=item_dto.ncm,
                    cfop=item_dto.cfop,
                    unidade=item_dto.unidade,
                    quantidade=item_dto.quantidade,
                    valor_unitario=item_dto.valor_unitario,
                    valor_total=item_dto.valor_total,
                    cean=item_dto.cean,
                    cean_trib=item_dto.cean_trib,
                    unidade_trib=item_dto.unidade_trib,
                    quantidade_trib=item_dto.quantidade_trib,
                )
            )

        db.commit()

        _aplicar_eventos_pendentes_da_chave(db, nota.chave_acesso, cliente_caso_id)

        resultado = {
            "status": "ok",
            "chave_acesso": nota_dto.chave_acesso,
            "itens": len(nota_dto.itens),
            "nota_id": nota.id,
        }
        return resultado

    except NFeParseError as exc:
        # classificar_tipo caiu aqui (CNPJ do cliente não bate com emitente
        # nem destinatário) -- determinístico, reprocessar não muda o
        # resultado, então não passa pelo retry abaixo.
        db.rollback()
        resultado = {"status": "erro", "arquivo": caminho_arquivo, "motivo": str(exc)}
        return resultado
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        # Possivelmente transitório (banco, IO): tenta de novo antes de
        # desistir. Enquanto ainda há tentativas, `resultado` fica None de
        # propósito -- o finally abaixo só grava status terminal quando há
        # um resultado, então uma tentativa que vai se repetir não marca
        # ERRO prematuramente por cima do PROCESSANDO.
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=30) from exc
        resultado = {"status": "erro_inesperado", "arquivo": caminho_arquivo, "motivo": str(exc)}
        return resultado
    finally:
        if resultado is not None:
            _atualizar_status_arquivo_lote(db, arquivo_lote_id, resultado)
        db.close()


@celery_app.task(name="enviar_notificacao_novo_cadastro")
def enviar_notificacao_novo_cadastro(usuario_id: int) -> dict:
    """
    Avisa todos os administradores já aprovados sobre um novo cadastro
    pendente, com links individuais de aprovação/reprovação (token assinado,
    de uso único e que expira em settings.token_aprovacao_expira_minutos).
    """
    db = SessionLocal()
    try:
        usuario = db.get(Usuario, usuario_id)
        if usuario is None:
            return {"status": "erro", "motivo": "usuário não encontrado"}

        admins = (
            db.query(Usuario)
            .filter(Usuario.role.in_([RoleUsuario.ADMINISTRADOR, RoleUsuario.SUPERADMINISTRADOR]))
            .filter(Usuario.status_cadastro == StatusCadastro.APROVADO)
            .filter(Usuario.is_active.is_(True))  # admin bloqueado não recebe
            .all()
        )

        for admin in admins:
            token_aprovar = gerar_token_aprovacao(admin.id, usuario.id, "aprovar")
            token_reprovar = gerar_token_aprovacao(admin.id, usuario.id, "reprovar")
            link_aprovar = f"{settings.api_base_url}/api/auth/aprovar-cadastro?token={token_aprovar}"
            link_reprovar = f"{settings.api_base_url}/api/auth/reprovar-cadastro?token={token_reprovar}"

            corpo = (
                "Novo cadastro aguardando aprovação:\n\n"
                f"Nome: {usuario.nome}\n"
                f"E-mail: {usuario.email}\n\n"
                f"Aprovar: {link_aprovar}\n"
                f"Reprovar: {link_reprovar}\n\n"
                f"Este link expira em {settings.token_aprovacao_expira_minutos} minutos."
            )
            enviar_email(admin.email, "Novo cadastro aguardando aprovação", corpo)

        return {"status": "ok", "admins_notificados": len(admins)}
    finally:
        db.close()


@celery_app.task(name="enviar_notificacao_resultado_cadastro")
def enviar_notificacao_resultado_cadastro(usuario_id: int, aprovado: bool) -> dict:
    """Avisa o próprio usuário se o cadastro dele foi aprovado ou reprovado."""
    db = SessionLocal()
    try:
        usuario = db.get(Usuario, usuario_id)
        if usuario is None:
            return {"status": "erro", "motivo": "usuário não encontrado"}

        if aprovado:
            assunto = "Seu cadastro foi aprovado"
            corpo = (
                f"Olá, {usuario.nome}.\n\n"
                "Seu cadastro no sistema foi aprovado por um administrador. "
                "Você já pode fazer login normalmente."
            )
        else:
            assunto = "Seu cadastro não foi aprovado"
            corpo = (
                f"Olá, {usuario.nome}.\n\n"
                "Seu cadastro no sistema não foi aprovado por um administrador. "
                "Se acredita que isso é um engano, entre em contato com o "
                "responsável pelo sistema."
            )

        enviar_email(usuario.email, assunto, corpo)
        return {"status": "ok"}
    finally:
        db.close()


@celery_app.task(name="enviar_email_redefinicao_senha")
def enviar_email_redefinicao_senha(usuario_id: int, token: str) -> dict:
    """
    Envia o e-mail de redefinição de senha, disparado por
    UserManager.on_after_forgot_password (app/core/auth.py) sempre que
    POST /api/auth/forgot-password é chamado para um e-mail cadastrado.

    O link aponta para settings.frontend_base_url + a rota de frontend
    "/redefinir-senha" (Projeto/web/src/paginas/RedefinirSenha).
    """
    db = SessionLocal()
    try:
        usuario = db.get(Usuario, usuario_id)
        if usuario is None:
            return {"status": "erro", "motivo": "usuário não encontrado"}

        link = f"{settings.frontend_base_url}/redefinir-senha?token={token}"
        corpo = (
            f"Olá, {usuario.nome}.\n\n"
            "Recebemos um pedido para redefinir sua senha. Se foi você, "
            f"clique no link abaixo:\n\n{link}\n\n"
            "Se não foi você, ignore este e-mail -- sua senha continua a mesma."
        )
        enviar_email(usuario.email, "Redefinição de senha", corpo)
        return {"status": "ok"}
    finally:
        db.close()


def _normalizar_chave(descricao: str) -> str:
    return descricao.strip().upper()


def _chave_item(descricao: str, marca: str | None) -> str:
    """Chave de deduplicação da normalização: (descrição normalizada, marca).
    Duas descrições iguais com marcas diferentes (ex.: o GTIN de um deles
    revelou a marca) são produtos diferentes e não podem virar um só."""
    return f"{_normalizar_chave(descricao)}\x1f{normalizar_marca(marca or '')}"


def _mesma_marca(a: str | None, b: str | None) -> bool:
    """Marcas iguais depois de normalizadas (sem acento/caixa). None e vazio
    são "sem marca"; sem marca só é igual a sem marca."""
    return normalizar_marca(a or "") == normalizar_marca(b or "")


TAMANHO_MAX_NOME_CANONICO = 255  # ProdutoCanonico.nome_canonico String(255)


def _marca_efetiva_canonico(canonico: dict | None) -> str | None:
    """Marca que o canônico realmente representa: a coluna `marca` ou, no
    legado (canônico criado antes de existir a coluna, com marca NULL), a
    marca escrita no próprio nome ("Carré Suíno Sadia 20kg" é Sadia). Sem
    isso, a guarda de marca compararia o item com "sem marca" e deixaria
    passar o canônico de outra marca."""
    if canonico is None:
        return None
    return canonico.get("marca") or marca_na_descricao(canonico.get("nome_canonico") or "")


def _nome_proposto_contradiz_marca(nome: str, marca_item: str | None) -> bool:
    """True se o nome de canônico NOVO proposto pela IA escreve uma marca
    conhecida que não é a do item (ou escreve marca para um item de marca
    indeterminada): a IA estaria escolhendo a marca pelo nome."""
    no_nome = {normalizar_marca(m) for m in marcas_na_descricao(nome)}
    if not no_nome:
        return False
    esperado = {normalizar_marca(marca_item)} if marca_item else set()
    return no_nome != esperado


def _nome_com_marca(nome: str, marca_item: str | None) -> str:
    """Nome determinístico para quando o nome proposto já existe com outra
    marca: item com marca vira "<nome> <Marca>" (ou "<nome> (<Marca>)" se a
    marca já aparece no nome); item sem marca, "<nome> (sem marca)"."""
    if not marca_item:
        return f"{nome} (sem marca)"
    ja_no_nome = normalizar_marca(marca_item) in {normalizar_marca(m) for m in marcas_na_descricao(nome)}
    return f"{nome} ({marca_item})" if ja_no_nome else f"{nome} {marca_item}"


def _chave_semantica_canonico(canonico: dict) -> tuple[str, str]:
    return chave_nome_canonico(canonico["nome_canonico"], _marca_efetiva_canonico(canonico))


class _CatalogoEmMemoria:
    """
    Catálogo de canônicos do caso usado como contexto da IA durante uma
    execução de normalizar_produtos_pendentes. Só recebe um canônico novo
    via `registrar`, chamado depois do commit do lote que o criou -- um
    lote que falha e sofre rollback não pode deixar aqui um id que não
    existe mais no banco (a tentativa seguinte o ofereceria à IA como
    candidato válido).
    """

    def __init__(self, canonicos_orm: list[ProdutoCanonico]):
        self.existentes = [
            {
                "id": c.id,
                "nome_canonico": c.nome_canonico,
                "categoria": c.categoria,
                "marca": c.marca,
            }
            for c in canonicos_orm
        ]
        self.por_id = {c["id"]: c for c in self.existentes}
        # Quantos canônicos havia na carga: os `existentes[:quantos_da_carga]`
        # são o prefixo estável do prompt (cacheado entre os lotes); o que
        # `registrar` acrescenta depois vai num bloco à parte, sem cache.
        self.quantos_da_carga = len(self.existentes)
        # Por nome normalizado (mesma chave de _normalizar_chave) -- usado
        # para não tentar inserir um produto_canonico com nome que já existe
        # (uq_produto_canonico_caso_nome). A IA não coordena "produto novo"
        # entre descrições de um mesmo lote nem enxerga um canônico fora do
        # pré-filtro de embedding, então pode sugerir o mesmo nome como novo
        # mais de uma vez dentro desta mesma execução.
        self.por_nome = {_normalizar_chave(c["nome_canonico"]): c["id"] for c in self.existentes}
        # Por (nome sem tamanho, conservação e embalagem; marca efetiva) --
        # app/contagem/nome_canonico.py. É a trava depois da IA: "Carré Suíno
        # Congelado Sadia" proposto como novo vai para o "Carré Suíno Sadia"
        # que já existe. Entre canônicos legados com a mesma chave, fica o de
        # menor id.
        self.por_chave_semantica: dict[tuple[str, str], int] = {}
        for c in sorted(self.existentes, key=lambda c: c["id"]):
            self._indexar_chave_semantica(c)
        # Só entram no pré-filtro canônicos com embedding do modelo
        # atualmente configurado -- um embedding de modelo antigo é tratado
        # como inexistente, nunca comparado por cosseno contra um vetor de
        # espaço diferente (ver app/models/models.py::ProdutoCanonico.embedding_modelo).
        self.embeddings = {
            c.id: c.embedding
            for c in canonicos_orm
            if c.embedding and c.embedding_modelo == settings.gemini_embedding_model
        }

    def _indexar_chave_semantica(self, canonico: dict) -> None:
        chave = _chave_semantica_canonico(canonico)
        if chave[0]:
            self.por_chave_semantica.setdefault(chave, canonico["id"])

    def registrar(self, canonico: dict, chave_nome: str, embedding: bytes | None) -> None:
        # Sem isso, o canônico criado (ou reaproveitado de uma colisão) em um
        # lote não apareceria como candidato real (nem na lista cheia, nem no
        # pré-filtro de embedding, nem na dedução por nome) nos lotes
        # seguintes desta mesma execução.
        if canonico["id"] not in self.por_id:
            self.existentes.append(canonico)
            self.por_id[canonico["id"]] = canonico
        self.por_nome[chave_nome] = canonico["id"]
        self._indexar_chave_semantica(canonico)
        if embedding is not None:
            self.embeddings[canonico["id"]] = embedding


def filtrar_pendentes(query, cliente_caso_id: int):
    """Aplica a mesma regra de pendência à consulta inicial e às releituras."""
    return (
        query.join(Nota, Nota.id == ItemNota.nota_id)
        .outerjoin(SugestaoNormalizacao, SugestaoNormalizacao.item_nota_id == ItemNota.id)
        .filter(ItemNota.produto_canonico_id.is_(None))
        .filter(SugestaoNormalizacao.id.is_(None))
        # Item que a IA já tentou e não sugeriu só volta com repetir_sem_sugestao
        # (que limpa a marca antes). Nas releituras, cobre também o commit
        # ambíguo que já gravou a marca: reenviar seria pagar de novo.
        .filter(ItemNota.ia_sem_sugestao_em.is_(None))
        .filter(Nota.cliente_caso_id == cliente_caso_id)
        .filter(Nota.situacao != SituacaoNota.CANCELADA)
    )


def _exigir_sessao_sem_escrita(db) -> None:
    """O rollback que renova o snapshot antes das releituras descartaria em
    silêncio uma escrita pendente na sessão: falha a tentativa em vez disso.
    Escrita via Core (db.execute) não aparece aqui e continua proibida antes
    das releituras."""
    if db.new or db.dirty or db.deleted:
        raise RuntimeError("escrita pendente na sessão antes da releitura de pendentes")


def _processar_lote_normalizacao(
    db,
    cliente_caso_id: int,
    lote_chaves: list[str],
    dados_por_chave: dict[str, dict],
    itens_por_chave: dict[str, list[int]],
    catalogo: _CatalogoEmMemoria,
    usar_filtro_embedding: bool,
    embeddings_descricoes: dict[str, list[float]],
    memoria_resposta: dict | None = None,
    campos_por_item: dict[int, dict] | None = None,
) -> dict:
    """
    Pede à IA as sugestões de um lote e adiciona na sessão os canônicos
    novos e as SugestaoNormalizacao. Não faz commit nem altera `catalogo`:
    quem chama commita e, só então, registra os canônicos devolvidos em
    "canonicos_novos".

    A resposta da IA casa com os itens do lote pelo `indice` (posição na
    lista enviada), nunca pelo texto da descrição. A marca do item é a
    determinística (ItemNota.marca); sugestão cujo canônico tem outra marca é
    descartada, e canônico novo nasce com a marca do item.

    `memoria_resposta` (um dict por lote, vivo entre as tentativas): guarda a
    resposta já paga do Claude, com a chave (chaves efetivas do lote, ids dos
    candidatos enviados). Se a tentativa seguinte monta exatamente o mesmo
    lote e os mesmos candidatos (a falha foi depois da chamada: embedding,
    banco), reaproveita a resposta em vez de chamar de novo. Lote ou candidatos
    diferentes, ou falha da própria chamada, chamam o Claude outra vez.

    Item que a IA não conseguiu sugerir fica marcado em itens_nota
    (ia_sem_sugestao_em/motivo), na mesma transação do lote: um rollback
    desfaz a marcação, e o item não volta ao Claude no próximo "Normalizar".
    """
    # Relê a pendência a cada tentativa, inclusive após um commit ambíguo.
    # Sem escritas pendentes: o lote anterior já foi commitado. O rollback
    # renova o snapshot do MySQL (REPEATABLE READ) para ver decisões humanas.
    ids_do_lote = [item_id for chave in lote_chaves for item_id in itens_por_chave[chave]]
    _exigir_sessao_sem_escrita(db)
    db.rollback()
    ids_pendentes = {
        item_id
        for (item_id,) in filtrar_pendentes(db.query(ItemNota.id), cliente_caso_id).filter(
            ItemNota.id.in_(ids_do_lote)
        )
    }
    itens_ja_resolvidos = len(ids_do_lote) - len(ids_pendentes)
    itens_por_chave = {
        chave: [i for i in itens_por_chave[chave] if i in ids_pendentes] for chave in lote_chaves
    }
    lote_chaves = [chave for chave in lote_chaves if itens_por_chave[chave]]
    if not lote_chaves:
        return {
            "sugestoes_criadas": 0,
            "produtos_canonicos_criados": 0,
            "canonicos_novos": [],
            "itens_ja_resolvidos": itens_ja_resolvidos,
            "itens_sem_resposta": 0,
            "sugestoes_descartadas_marca": 0,
            "itens_marcados_sem_sugestao": 0,
        }

    itens_lote = [
        ItemParaNormalizar(
            indice=indice,
            descricao=dados_por_chave[chave]["descricao"],
            marca=dados_por_chave[chave]["marca"],
            ncm=dados_por_chave[chave]["ncm"],
            unidade=dados_por_chave[chave]["unidade"],
            emitente=dados_por_chave[chave]["emitente"],
        )
        for indice, chave in enumerate(lote_chaves)
    ]

    if usar_filtro_embedding:
        ids_candidatos = selecionar_candidatos_similares(
            lote_chaves,
            embeddings_descricoes,
            catalogo.embeddings,
            top_k=TOP_K_CANDIDATOS,
            max_total=MAX_CANDIDATOS_POR_LOTE,
        )
        candidatos_lote = [catalogo.por_id[cid] for cid in ids_candidatos]
        # Candidatos mudam a cada lote: nada do catálogo é prefixo estável.
        opcoes_ia = {"quantos_estaveis": 0}
    else:
        candidatos_lote = catalogo.existentes
        # Os canônicos criados nesta execução ficam depois do prefixo estável.
        opcoes_ia = (
            {"quantos_estaveis": catalogo.quantos_da_carga}
            if catalogo.quantos_da_carga != len(candidatos_lote)
            else {}
        )

    # A chave inclui o que o Claude enxergou de cada candidato (nome, marca,
    # categoria), não só o id: um canônico renomeado entre as tentativas
    # invalida a resposta guardada.
    chave_memoria = (
        tuple(lote_chaves),
        tuple((c["id"], c["nome_canonico"], c.get("marca"), c.get("categoria")) for c in candidatos_lote),
    )
    if memoria_resposta is not None and chave_memoria in memoria_resposta:
        logger.info("Normalização: resposta da IA reaproveitada da tentativa anterior (mesmo lote e candidatos)")
        resultados = memoria_resposta[chave_memoria]
    else:
        resultados = sugerir_normalizacao(itens_lote, candidatos_lote, **opcoes_ia)
        if memoria_resposta is not None:
            memoria_resposta.clear()
            memoria_resposta[chave_memoria] = resultados

    # A IA pode demorar: renova o snapshot e relê só os itens que restaram.
    # Até aqui não houve escrita; o lote usa apenas ids e dicts após rollback.
    # Se a checagem disparar aqui, cada tentativa já pagou a chamada à IA.
    ids_do_lote = [item_id for chave in lote_chaves for item_id in itens_por_chave[chave]]
    _exigir_sessao_sem_escrita(db)
    db.rollback()
    ids_pendentes = {
        item_id
        for (item_id,) in filtrar_pendentes(db.query(ItemNota.id), cliente_caso_id).filter(
            ItemNota.id.in_(ids_do_lote)
        )
    }
    itens_ja_resolvidos += len(ids_do_lote) - len(ids_pendentes)
    itens_por_chave = {
        chave: [i for i in itens_por_chave[chave] if i in ids_pendentes] for chave in lote_chaves
    }

    # Casamento por índice. Índice fora da faixa ou repetido não tem dono
    # confiável: descarta (todas as ocorrências do repetido) e registra.
    contagem_indices: dict[int, int] = {}
    for r in resultados:
        contagem_indices[r.indice] = contagem_indices.get(r.indice, 0) + 1
    resultados_por_indice: dict[int, object] = {}
    for r in resultados:
        if not 0 <= r.indice < len(itens_lote):
            logger.warning(
                "Normalização: sugestão com índice %d fora da faixa 0..%d descartada (lote de %d itens)",
                r.indice, len(itens_lote) - 1, len(itens_lote),
            )
        elif contagem_indices[r.indice] > 1:
            if r.indice not in resultados_por_indice:
                logger.warning(
                    "Normalização: índice %d repetido na resposta da IA; todas as "
                    "sugestões desse índice foram descartadas (descrição: %r)",
                    r.indice, itens_lote[r.indice].descricao,
                )
            resultados_por_indice[r.indice] = None
        else:
            resultados_por_indice[r.indice] = r

    # Canônicos novos deste lote, por nome normalizado -- deduplica dentro
    # do lote sem tocar em `catalogo` antes do commit.
    novos_no_lote: dict[str, tuple[dict, bytes | None]] = {}
    sugestoes_criadas = 0
    produtos_canonicos_criados = 0
    itens_sem_resposta = 0
    sugestoes_descartadas_marca = 0
    itens_marcados_sem_sugestao = 0
    agora = datetime.utcnow()

    marcas_pendentes: dict[str, list[int]] = {}

    def _marcar_sem_sugestao(chave: str, codigo: str) -> None:
        """Acumula a marca; o UPDATE (um por motivo) sai no fim do lote, para
        não segurar trava de linha enquanto o laço chama o Gemini."""
        nonlocal itens_marcados_sem_sugestao
        ids = itens_por_chave[chave]
        marcas_pendentes.setdefault(codigo, []).extend(ids)
        itens_marcados_sem_sugestao += len(ids)

    def _sem_resposta(chave: str, motivo: str, codigo: str) -> int:
        logger.warning(
            "Normalização: item sem sugestão aproveitável (%s): %r (marca %s)",
            motivo, dados_por_chave[chave]["descricao"], dados_por_chave[chave]["marca"] or "indeterminada",
        )
        _marcar_sem_sugestao(chave, codigo)
        return len(itens_por_chave[chave])

    for indice, chave in enumerate(lote_chaves):
        if not itens_por_chave[chave]:
            continue  # preserva o índice enviado à IA, sem contar como sem resposta
        resultado = resultados_por_indice.get(indice)
        marca_item = dados_por_chave[chave]["marca"]
        if resultado is None:
            itens_sem_resposta += _sem_resposta(chave, "IA não retornou o índice", "sem_resposta")
            continue

        produto_canonico_id = resultado.produto_canonico_id
        if produto_canonico_id is not None and produto_canonico_id not in catalogo.por_id:
            produto_canonico_id = None  # segurança: IA apontou id inexistente

        if produto_canonico_id is None:
            if resultado.novo_produto_canonico is None:
                # sem correspondência e sem produto novo -- ignora
                itens_sem_resposta += _sem_resposta(
                    chave, "sem canônico existente nem produto novo", "sem_canonico_nem_novo"
                )
                continue

            nome_proposto = resultado.novo_produto_canonico.nome_canonico
            if _nome_proposto_contradiz_marca(nome_proposto, marca_item):
                # A marca é do sistema (determinística), não do modelo: nome
                # novo que escreve outra marca (ou marca para item
                # indeterminado) não é criado.
                logger.warning(
                    "Normalização: canônico novo %r recusado, a marca no nome não é a do item "
                    "(%r, marca %s)",
                    nome_proposto, dados_por_chave[chave]["descricao"], marca_item or "indeterminada",
                )
                sugestoes_descartadas_marca += len(itens_por_chave[chave])
                _marcar_sem_sugestao(chave, "marca_no_nome")
                continue

            def _por_nome(chave_do_nome: str) -> int | None:
                achado = catalogo.por_nome.get(chave_do_nome)
                if achado is None and chave_do_nome in novos_no_lote:
                    achado = novos_no_lote[chave_do_nome][0]["id"]
                return achado

            def _canonico_por_id(canonico_id: int | None) -> dict | None:
                achado = catalogo.por_id.get(canonico_id)
                if achado is None:
                    achado = next((c for c, _ in novos_no_lote.values() if c["id"] == canonico_id), None)
                return achado

            # Trava determinística: o nome não leva tamanho, conservação nem
            # embalagem (app/contagem/nome_canonico.py). Se já existe canônico
            # com o mesmo nome limpo e a mesma marca, o item vai para ele.
            chave_semantica = chave_nome_canonico(nome_proposto, marca_item)
            vinculado = None
            if chave_semantica[0]:
                vinculado = catalogo.por_chave_semantica.get(chave_semantica)
                if vinculado is None:
                    vinculado = next(
                        (
                            c["id"]
                            for c, _ in novos_no_lote.values()
                            if _chave_semantica_canonico(c) == chave_semantica
                        ),
                        None,
                    )

            nome_limpo = limpar_nome_canonico(nome_proposto)
            nome_final = nome_limpo
            nome_nao_cabe = False
            chave_nome = _normalizar_chave(nome_final)
            produto_canonico_id = vinculado if vinculado is not None else _por_nome(chave_nome)
            if produto_canonico_id is not None and not _mesma_marca(
                _marca_efetiva_canonico(_canonico_por_id(produto_canonico_id)), marca_item
            ):
                # O nome colide (unique por caso) com canônico de outra marca:
                # em vez de largar o item preso, cria/reaproveita o canônico
                # com o nome sufixado de forma determinística.
                nome_final = _nome_com_marca(nome_limpo, marca_item)
                chave_nome = _normalizar_chave(nome_final)
                nome_nao_cabe = len(nome_final) > TAMANHO_MAX_NOME_CANONICO
                produto_canonico_id = None if nome_nao_cabe else _por_nome(chave_nome)

            if nome_nao_cabe:
                logger.warning(
                    "Normalização: nome sufixado de %r não cabe no canônico; sugestão descartada",
                    nome_proposto,
                )
                sugestoes_descartadas_marca += len(itens_por_chave[chave])
                _marcar_sem_sugestao(chave, "nome_nao_cabe")
                continue

            if produto_canonico_id is None:
                novo = ProdutoCanonico(
                    cliente_caso_id=cliente_caso_id,
                    nome_canonico=nome_final,
                    categoria=resultado.novo_produto_canonico.categoria,
                    marca=marca_item,  # a do sistema, nunca a do modelo
                )
                novo.embedding = serializar_embedding(gerar_embeddings([novo.nome_canonico])[0])
                novo.embedding_modelo = settings.gemini_embedding_model
                try:
                    with db.begin_nested():
                        db.add(novo)
                        db.flush()  # garante novo.id
                except IntegrityError:
                    # uq_produto_canonico_caso_nome: outra execução
                    # concorrente desta task para o mesmo cliente_caso_id
                    # criou esse nome entre a consulta do catálogo e este
                    # flush. Reusa o canônico existente em vez de abortar
                    # o lote inteiro (e com ele as sugestões já válidas).
                    existente = (
                        db.query(ProdutoCanonico)
                        .filter(
                            ProdutoCanonico.cliente_caso_id == cliente_caso_id,
                            ProdutoCanonico.nome_canonico == nome_final,
                        )
                        .one()
                    )
                    embedding_existente = (
                        existente.embedding
                        if existente.embedding
                        and existente.embedding_modelo == settings.gemini_embedding_model
                        else None
                    )
                    novos_no_lote[chave_nome] = (
                        {
                            "id": existente.id,
                            "nome_canonico": existente.nome_canonico,
                            "categoria": existente.categoria,
                            "marca": existente.marca,
                        },
                        embedding_existente,
                    )
                    produto_canonico_id = existente.id
                else:
                    novos_no_lote[chave_nome] = (
                        {
                            "id": novo.id,
                            "nome_canonico": novo.nome_canonico,
                            "categoria": novo.categoria,
                            "marca": novo.marca,
                        },
                        novo.embedding,
                    )
                    produto_canonico_id = novo.id
                    produtos_canonicos_criados += 1

        # Guarda determinística: a IA não pode ligar o item a um canônico de
        # outra marca (nem item com marca a canônico sem marca, nem o
        # inverso). Vale para canônico existente, reaproveitado por nome ou
        # criado neste lote.
        canonico_alvo = catalogo.por_id.get(produto_canonico_id)
        if canonico_alvo is None:
            canonico_alvo = next(
                (c for c, _ in novos_no_lote.values() if c["id"] == produto_canonico_id), None
            )
        # Marca EFETIVA: a coluna, ou a escrita no nome quando a coluna é NULL
        # (canônico legado).
        marca_canonico = _marca_efetiva_canonico(canonico_alvo)
        if not _mesma_marca(marca_canonico, marca_item):
            logger.warning(
                "Normalização: sugestão descartada por marca diferente: %r (marca %s) -> canônico id=%s (marca %s)",
                dados_por_chave[chave]["descricao"], marca_item or "indeterminada",
                produto_canonico_id, marca_canonico or "sem marca",
            )
            sugestoes_descartadas_marca += len(itens_por_chave[chave])
            _marcar_sem_sugestao(chave, "marca_diferente")
            continue

        campos_resposta = ganchos_agente.campos_da_resposta(resultado)
        for item_id in itens_por_chave[chave]:
            db.add(
                SugestaoNormalizacao(
                    item_nota_id=item_id,
                    produto_canonico_sugerido_id=produto_canonico_id,
                    confianca=resultado.confianca,
                    status=StatusRevisao.PENDENTE,
                    **ganchos_agente.campos_validos(
                        {**campos_resposta, **(campos_por_item or {}).get(item_id, {})},
                        catalogo.por_id,
                    ),
                )
            )
            sugestoes_criadas += 1

    # Mesma transação do lote: se o commit não vier, a marcação também some.
    for codigo, ids in marcas_pendentes.items():
        db.query(ItemNota).filter(ItemNota.id.in_(ids)).update(
            {ItemNota.ia_sem_sugestao_em: agora, ItemNota.ia_sem_sugestao_motivo: codigo},
            synchronize_session=False,
        )

    return {
        "sugestoes_criadas": sugestoes_criadas,
        "produtos_canonicos_criados": produtos_canonicos_criados,
        "canonicos_novos": [
            (canonico, chave_nome, embedding)
            for chave_nome, (canonico, embedding) in novos_no_lote.items()
        ],
        "itens_ja_resolvidos": itens_ja_resolvidos,
        "itens_sem_resposta": itens_sem_resposta,
        "sugestoes_descartadas_marca": sugestoes_descartadas_marca,
        "itens_marcados_sem_sugestao": itens_marcados_sem_sugestao,
    }


class _TravaPerdida(Exception):
    """A trava do caso expirou e pode já pertencer a outra execução."""


def _executar_com_tentativas(db, etapa: str, funcao, verificar_trava=None):
    """
    Executa `funcao(tentativa)` e commita. Em erro, faz rollback e tenta de
    novo, até TENTATIVAS_POR_LOTE vezes no total. Devolve (resultado, None)
    no sucesso ou (None, ultimo_erro) quando todas as tentativas falharam.

    `verificar_trava` roda antes de cada tentativa (renovando o TTL) e logo
    antes do commit: se a trava foi perdida, desfaz e propaga _TravaPerdida
    sem tentar de novo -- commitar ali arriscaria duplicar sugestões com a
    execução que assumiu o caso.
    """
    ultimo_erro: Exception | None = None
    for tentativa in range(1, TENTATIVAS_POR_LOTE + 1):
        try:
            if verificar_trava is not None:
                verificar_trava()
            resultado = funcao(tentativa)
            if verificar_trava is not None:
                verificar_trava()
            db.commit()
            return resultado, None
        except _TravaPerdida:
            db.rollback()
            raise
        except Exception as exc:  # noqa: BLE001 -- qualquer erro conta como tentativa falha
            db.rollback()
            ultimo_erro = exc
            logger.warning(
                "Normalização: %s falhou (tentativa %d de %d): %r",
                etapa, tentativa, TENTATIVAS_POR_LOTE, exc,
            )
            if tentativa < TENTATIVAS_POR_LOTE:
                indice_espera = min(tentativa - 1, len(ESPERAS_ENTRE_TENTATIVAS) - 1)
                time.sleep(ESPERAS_ENTRE_TENTATIVAS[indice_espera])
    return None, ultimo_erro


def _motivo_falha(erro: Exception) -> str:
    return (
        f"{TENTATIVAS_POR_LOTE} tentativas falharam. Último erro: "
        f"{str(erro) or type(erro).__name__}"
    )


def _assumir_trava(cliente_caso_id: int, task_id: str) -> bool:
    """
    A rota POST /api/produtos/normalizar já adquire a trava com o task_id
    antes de enfileirar; aqui confirma e renova o TTL (o tempo na fila já
    consumiu parte dele). Se a trava expirou na fila, ou a task foi
    enfileirada por outro caminho, tenta adquirir de novo.
    """
    return trava_normalizacao.renovar(cliente_caso_id, task_id) or trava_normalizacao.adquirir(
        cliente_caso_id, task_id
    )


@celery_app.task(bind=True, name="normalizar_produtos_pendentes")
def normalizar_produtos_pendentes(
    self,
    cliente_caso_id: int,
    repetir_sem_sugestao: bool = False,
    nomes: list[str] | None = None,
    usuario_id: int | None = None,
    disparo: str = "manual",
) -> dict:
    """
    Busca itens de nota sem produto_canonico e sem sugestão pendente/já
    revisada, deduplica pela descrição original e pede à IA para sugerir
    um produto canônico (existente ou novo) para cada descrição distinta.
    Cria as SugestaoNormalizacao com status=PENDENTE para revisão humana --
    a IA nunca grava produto_canonico_id diretamente em itens_nota.

    Escopado por cliente_caso_id: tanto os itens pendentes quanto o catálogo
    de canônicos existentes usado como contexto para a IA são restritos ao
    caso, para não misturar vocabulário/dados de produto entre clientes.

    Item que a IA já tentou e não conseguiu sugerir (itens_nota.ia_sem_sugestao_em)
    também fica de fora, para não voltar ao Claude em todo clique. Com
    `repetir_sem_sugestao=True` as marcações do caso são limpas antes de montar
    os lotes e esses itens são tentados de novo.

    Item de nota CANCELADA fica de fora: não vale gastar chamada de IA
    normalizando produto de uma nota que não conta mais para reconciliação.

    Lote a lote: cada lote de TAMANHO_LOTE_IA descrições é enviado à IA e
    commitado antes do próximo (ver TENTATIVAS_POR_LOTE). Se um lote esgota
    as tentativas, a task para com status "falha_lote" e os lotes anteriores
    ficam salvos -- um novo disparo continua de onde parou, porque os itens
    já com sugestão saem da consulta de pendentes.

    Com `nomes` (digitados pelo usuário `usuario_id` no modal da tela de
    Produtos), cada descrição pendente passa antes pelo filtro por nome
    (app/contagem/filtro_nomes.py): só as que atingem
    settings.normalizacao_filtro_limiar seguem para a IA, e cada item aprovado
    fica registrado em AprovacaoFiltroNormalizacao antes do 1º lote. As
    reprovadas não recebem nenhuma escrita do filtro nem da IA e continuam
    pendentes (a marca determinística, atribuída antes no caso inteiro, segue
    valendo como sempre). Sem `nomes`, nada muda.

    Protegida por trava por caso (app/core/trava_normalizacao.py). Chamada
    direta, fora do Celery (self.request.id é None), roda sem trava.
    """
    task_id = self.request.id
    try:
        # Dentro do try: se o Redis falhar aqui, o finally ainda libera a
        # trava que a rota adquiriu com este task_id (liberar só apaga a
        # trava se ela for deste task_id, então o caminho "ja_em_andamento"
        # não mexe na de outra execução).
        if task_id is not None and not _assumir_trava(cliente_caso_id, task_id):
            return {
                "status": "ja_em_andamento",
                "motivo": "Já existe uma normalização em andamento para este caso.",
            }
        return _normalizar_produtos_pendentes(
            self, cliente_caso_id, task_id, repetir_sem_sugestao, nomes, usuario_id, disparo
        )
    finally:
        if task_id is not None:
            try:
                trava_normalizacao.liberar(cliente_caso_id, task_id)
            except Exception as exc:  # noqa: BLE001
                # Fail-open: sem Redis a trava não sai agora, mas expira
                # sozinha pelo TTL -- não vale trocar o resultado da task
                # (lotes já salvos) por um erro de infraestrutura.
                logger.warning(
                    "Normalização: falha ao liberar trava do caso %s: %r", cliente_caso_id, exc
                )


def _registrar_consumo_normalizacao(cliente_caso_id: int, task_id: str | None, resultado: dict) -> None:
    try:
        # Só campos estruturados: o motivo de uma falha pode conter descrições
        # de itens devolvidas pela API ou pelo banco e não entra na auditoria.
        campos = (
            "status", "descricoes_unicas", "itens_pendentes", "total_lotes",
            "lotes_salvos", "lote_com_falha", "produtos_canonicos_criados",
            "sugestoes_criadas", "itens_ja_resolvidos", "itens_sem_resposta", "sugestoes_descartadas_marca",
            "itens_marcados_sem_sugestao", "consumo", "duracao_segundos",
            "itens_aprovados_filtro", "itens_retidos_filtro", "descricoes_aprovadas_filtro",
            # Só existem com o agente ligado (app/agente/ganchos.py).
            "ciclo_id", "chaves_pendentes", *ganchos_agente.CONTADORES_TRIAGEM,
        )
        resumo = {"cliente_caso_id": cliente_caso_id, "task_id": task_id}
        resumo.update({campo: resultado[campo] for campo in campos if campo in resultado})
        with SessionLocal() as db_log:
            db_log.add(LogAuditoria(
                usuario_id=None,
                acao="normalizacao_execucao",
                resultado_resumo=json.dumps(resumo, ensure_ascii=False),
            ))
            db_log.commit()
    except Exception as exc:  # noqa: BLE001
        # Fail-open: a medição não pode alterar o resultado nem desfazer lotes
        # salvos. A sessão e o commit do log são independentes dos de negócio.
        logger.warning("Normalização: falha ao registrar consumo do caso %s: %r", cliente_caso_id, exc)


_TAMANHO_INSERT_APROVACOES = 1000


def _filtrar_por_nome(
    db,
    cliente_caso_id: int,
    task_id: str | None,
    usuario_id: int | None,
    nomes: list[str],
    itens_pendentes: list,
    dados_por_chave: dict[str, dict],
    itens_por_chave: dict[str, list[int]],
) -> tuple[list[str], dict]:
    """Classifica as descrições pendentes pelos nomes digitados e grava a
    auditoria das aprovações (LogAuditoria "normalizacao_filtro" + uma
    AprovacaoFiltroNormalizacao por item aprovado), sem commit: quem chama
    confere a trava e commita. Devolve as chaves aprovadas, na ordem de
    `itens_por_chave`, e os contadores do filtro."""
    termos = filtro_nomes.preparar_termos(nomes)
    limiar = settings.normalizacao_filtro_limiar
    correspondencias = filtro_nomes.classificar(
        {chave: dados["descricao"] for chave, dados in dados_por_chave.items()}, termos
    )
    # A nota já vem arredondada (a mesma que vai para a auditoria): comparar
    # com ela garante que todo aprovado gravado tem similaridade >= limite.
    limite = Decimal(str(limiar))
    aprovadas = [chave for chave in itens_por_chave if correspondencias[chave].nota >= limite]

    itens_aprovados = sum(len(itens_por_chave[chave]) for chave in aprovadas)
    contadores = {
        "itens_aprovados_filtro": itens_aprovados,
        "itens_retidos_filtro": len(itens_pendentes) - itens_aprovados,
        "descricoes_aprovadas_filtro": len(aprovadas),
    }
    log = LogAuditoria(
        usuario_id=usuario_id,
        acao="normalizacao_filtro",
        resultado_resumo=json.dumps(
            {
                "cliente_caso_id": cliente_caso_id,
                "task_id": task_id,
                "nomes": termos,
                "limiar": limiar,
                "versao_filtro": filtro_nomes.VERSAO_FILTRO,
                "itens_pendentes": len(itens_pendentes),
                "descricoes_unicas": len(itens_por_chave),
                **contadores,
            },
            ensure_ascii=False,
        ),
    )
    db.add(log)
    db.flush()

    # Cada item com a própria descrição: a chave junta grafias que só
    # diferem na normalização, e a auditoria mostra o texto da nota.
    descricao_por_item = {linha[0]: linha[1] for linha in itens_pendentes}
    agora = datetime.utcnow()
    linhas: list[dict] = []
    for chave in aprovadas:
        for item_id in itens_por_chave[chave]:
            linhas.append({
                "log_auditoria_id": log.id,
                "cliente_caso_id": cliente_caso_id,
                "item_nota_id": item_id,
                "descricao_original": descricao_por_item[item_id],
                "termo_correspondente": correspondencias[chave].termo,
                "similaridade": correspondencias[chave].nota,
                "criado_em": agora,
            })
            if len(linhas) == _TAMANHO_INSERT_APROVACOES:
                db.execute(insert(AprovacaoFiltroNormalizacao), linhas)
                linhas = []
    if linhas:
        db.execute(insert(AprovacaoFiltroNormalizacao), linhas)
    return aprovadas, contadores


def _normalizar_produtos_pendentes(
    task,
    cliente_caso_id: int,
    task_id: str | None,
    repetir_sem_sugestao: bool = False,
    nomes: list[str] | None = None,
    usuario_id: int | None = None,
    disparo: str = "manual",
) -> dict:
    inicio_execucao = time.perf_counter()
    db = SessionLocal()
    token_consumo = consumo_normalizacao.iniciar()
    consumo = consumo_normalizacao.atual()
    resultado = {}
    # Contadores do filtro por nome (vazio sem `nomes`): entram em todo
    # retorno a partir do filtro, no progresso e no log de consumo.
    contadores_filtro: dict = {}
    # Ciclo do agente (None em desligado ou se o registro falhar) e os números
    # dele que o resultado da normalização não carrega.
    ciclo_id: int | None = None
    contadores_ciclo: dict = {}
    contadores_triagem: dict = {}
    try:
        ciclo_id = ganchos_agente.iniciar_ciclo(cliente_caso_id, task_id, disparo)
        # A marca de cada item é determinística (app/contagem/marca.py) e tem
        # de estar gravada antes de montar os lotes: ela entra no prompt, na
        # chave de deduplicação e na guarda contra canônico de outra marca.
        # Renova a trava antes (a passada pelo caso todo pode demorar).
        if task_id is not None and not trava_normalizacao.renovar(cliente_caso_id, task_id):
            resultado = {
                "status": "falha_lote",
                "motivo": "A trava da normalização expirou antes do fim; processamento "
                "interrompido para não duplicar sugestões.",
                "lote_com_falha": 1,
                "lotes_salvos": 0,
            }
            return resultado
        atribuir_marcas(db, cliente_caso_id)
        if repetir_sem_sugestao:
            # Mesmo commit da passada de marcas, logo abaixo.
            db.query(ItemNota).filter(
                ItemNota.nota_id.in_(db.query(Nota.id).filter(Nota.cliente_caso_id == cliente_caso_id)),
                ItemNota.ia_sem_sugestao_em.is_not(None),
            ).update(
                {ItemNota.ia_sem_sugestao_em: None, ItemNota.ia_sem_sugestao_motivo: None},
                synchronize_session=False,
            )
        # Rechecagem do dono logo antes do commit (mesmo padrão do commit de
        # cada lote): a passada de marcas pode ter demorado além do TTL.
        if task_id is not None and not trava_normalizacao.renovar(cliente_caso_id, task_id):
            db.rollback()
            resultado = {
                "status": "falha_lote",
                "motivo": "A trava da normalização expirou antes do fim; processamento "
                "interrompido para não duplicar sugestões.",
                "lote_com_falha": 1,
                "lotes_salvos": 0,
            }
            return resultado
        db.commit()

        itens_pendentes = (
            filtrar_pendentes(
                db.query(
                    ItemNota.id,
                    ItemNota.descricao_original,
                    ItemNota.marca,
                    ItemNota.ncm,
                    ItemNota.unidade,
                    Nota.emitente_nome,
                ),
                cliente_caso_id,
            )
            .order_by(ItemNota.id)
            .all()
        )
        if not itens_pendentes:
            resultado = {
                "status": "ok",
                "descricoes_unicas": 0,
                "sugestoes_criadas": 0,
                "itens_marcados_sem_sugestao": 0,
            }
            return resultado

        # Deduplica por (descrição normalizada, marca) -- poucas descrições
        # distintas, muitas notas repetindo a mesma descrição. Guarda só ids e
        # valores simples (não objetos ORM): o rollback de um lote que falha
        # expira a sessão.
        itens_por_chave: dict[str, list[int]] = {}
        dados_por_chave: dict[str, dict] = {}
        for item_id, descricao, marca, ncm, unidade, emitente in itens_pendentes:
            chave = _chave_item(descricao, marca)
            itens_por_chave.setdefault(chave, []).append(item_id)
            dados_por_chave.setdefault(
                chave,
                {
                    "descricao": descricao,
                    "marca": marca,
                    "ncm": ncm,
                    "unidade": unidade,
                    "emitente": emitente,
                },
            )

        # `is not None`: lista vazia vinda de chamada direta cai em falha_filtro
        # (preparar_termos recusa), nunca em "normalizar tudo".
        if nomes is not None:
            # Antes de qualquer custo de IA: só as descrições aprovadas
            # seguem. A auditoria é gravada e commitada aqui, com a trava
            # conferida antes; se ela falhar, nada vai para a IA (sem
            # fail-open: a rastreabilidade das aprovações é requisito).
            try:
                aprovadas, contadores_filtro = _filtrar_por_nome(
                    db, cliente_caso_id, task_id, usuario_id, nomes,
                    itens_pendentes, dados_por_chave, itens_por_chave,
                )
                if task_id is not None and not trava_normalizacao.renovar(cliente_caso_id, task_id):
                    db.rollback()
                    contadores_filtro = {}
                    resultado = {
                        "status": "falha_lote",
                        "motivo": "A trava da normalização expirou antes do fim; processamento "
                        "interrompido para não duplicar sugestões.",
                        "lote_com_falha": 1,
                        "lotes_salvos": 0,
                    }
                    return resultado
                db.commit()
            except Exception:  # noqa: BLE001
                db.rollback()
                contadores_filtro = {}
                logger.exception("Normalização: falha no filtro por nome do caso %s", cliente_caso_id)
                resultado = {
                    "status": "falha_filtro",
                    "motivo": "Não foi possível aplicar o filtro por nome nem registrar a auditoria; "
                    "nenhum item foi enviado à IA.",
                }
                return resultado
            itens_por_chave = {chave: itens_por_chave[chave] for chave in aprovadas}
            dados_por_chave = {chave: dados_por_chave[chave] for chave in aprovadas}
            if not aprovadas:
                resultado = {
                    "status": "ok",
                    "descricoes_unicas": 0,
                    "itens_pendentes": len(itens_pendentes),
                    "sugestoes_criadas": 0,
                    "itens_marcados_sem_sugestao": 0,
                }
                return resultado

        def _verificar_trava() -> None:
            if task_id is not None and not trava_normalizacao.renovar(cliente_caso_id, task_id):
                raise _TravaPerdida()

        motivo_trava_perdida = (
            "A trava da normalização expirou antes do fim; processamento "
            "interrompido para não duplicar sugestões."
        )

        # Contados antes da triagem do agente, que pode tirar chaves do envio.
        contadores_ciclo = {
            "itens_pendentes": len(itens_pendentes),
            "chaves_pendentes": len(itens_por_chave),
        }
        try:
            triagem_agente = ganchos_agente.triar_pendentes(
                db, cliente_caso_id, ciclo_id, itens_por_chave, dados_por_chave, _verificar_trava
            )
        except _TravaPerdida:
            resultado = {
                "status": "falha_lote",
                "motivo": motivo_trava_perdida,
                "lote_com_falha": 1,
                "lotes_salvos": 0,
            }
            return resultado
        itens_por_chave = triagem_agente.itens_por_chave
        contadores_triagem = triagem_agente.contadores
        contadores_ciclo["enviadas_ia"] = len(itens_por_chave)

        def _carregar_catalogo() -> _CatalogoEmMemoria:
            return _CatalogoEmMemoria(
                db.query(ProdutoCanonico)
                .filter(ProdutoCanonico.cliente_caso_id == cliente_caso_id)
                .order_by(ProdutoCanonico.id)  # ordem estável: o bloco cacheado do prompt
                .all()
            )

        catalogo = _carregar_catalogo()

        chaves = list(itens_por_chave.keys())
        total_lotes = -(-len(chaves) // TAMANHO_LOTE_IA)  # divisão com arredondamento para cima
        sugestoes_criadas = 0
        produtos_canonicos_criados = 0
        itens_ja_resolvidos = 0
        itens_sem_resposta = 0
        sugestoes_descartadas_marca = 0
        itens_marcados_sem_sugestao = 0

        def _falha(numero_lote: int, motivo: str) -> dict:
            return {
                "status": "falha_lote",
                "motivo": motivo,
                "lote_com_falha": numero_lote,
                "total_lotes": total_lotes,
                "lotes_salvos": numero_lote - 1,
                "descricoes_unicas": len(chaves),
                "itens_pendentes": len(itens_pendentes),
                "produtos_canonicos_criados": produtos_canonicos_criados,
                "sugestoes_criadas": sugestoes_criadas,
                "itens_ja_resolvidos": itens_ja_resolvidos,
                "itens_sem_resposta": itens_sem_resposta,
                "sugestoes_descartadas_marca": sugestoes_descartadas_marca,
                "itens_marcados_sem_sugestao": itens_marcados_sem_sugestao,
            }

        def _publicar_progresso(lotes_salvos: int) -> None:
            if task_id is None:
                return
            # Best-effort: progresso é só informativo -- uma oscilação no
            # backend de resultados não pode abortar uma execução saudável.
            try:
                task.update_state(
                    state="PROGRESS",
                    meta={
                        "lotes_salvos": lotes_salvos,
                        "total_lotes": total_lotes,
                        "sugestoes_criadas": sugestoes_criadas,
                        "itens_sem_resposta": itens_sem_resposta,
                        "sugestoes_descartadas_marca": sugestoes_descartadas_marca,
                        "itens_marcados_sem_sugestao": itens_marcados_sem_sugestao,
                        **contadores_filtro,
                    },
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Normalização: falha ao publicar progresso: %r", exc)

        _publicar_progresso(0)

        # Catálogo pequeno: mantém o comportamento de sempre (lista cheia no
        # prompt, sem custo de embedding). Catálogo grande: gera embedding de
        # cada descrição uma vez, de antemão, e usa como pré-filtro em cada
        # lote -- ver LIMIAR_FILTRO_EMBEDDING acima.
        usar_filtro_embedding = len(catalogo.existentes) > LIMIAR_FILTRO_EMBEDDING
        embeddings_descricoes: dict[str, list[float]] = {}
        if usar_filtro_embedding and chaves:
            try:
                vetores, erro = _executar_com_tentativas(
                    db,
                    "embedding das descrições",
                    lambda tentativa: gerar_embeddings(
                        [dados_por_chave[c]["descricao"] for c in chaves], task_type="RETRIEVAL_QUERY"
                    ),
                    _verificar_trava,
                )
            except _TravaPerdida:
                resultado = _falha(1, motivo_trava_perdida)
                return resultado
            if erro is not None:
                resultado = _falha(1, _motivo_falha(erro))
                return resultado
            embeddings_descricoes = dict(zip(chaves, vetores))

        for indice, inicio in enumerate(range(0, len(chaves), TAMANHO_LOTE_IA)):
            numero_lote = indice + 1
            lote_chaves = chaves[inicio : inicio + TAMANHO_LOTE_IA]
            # Resposta do Claude já paga neste lote, viva entre as tentativas.
            memoria_resposta: dict = {}

            def _tentar_lote(tentativa: int) -> dict:
                nonlocal catalogo
                if tentativa > 1:
                    # O revisor pode ter transferido/apagado um canônico
                    # enquanto a task roda (os lotes anteriores já estão
                    # visíveis) -- recarrega em vez de repetir um erro de FK.
                    catalogo = _carregar_catalogo()
                return _processar_lote_normalizacao(
                    db,
                    cliente_caso_id,
                    lote_chaves,
                    dados_por_chave,
                    itens_por_chave,
                    catalogo,
                    usar_filtro_embedding,
                    embeddings_descricoes,
                    memoria_resposta,
                    triagem_agente.campos_por_item,
                )

            try:
                resultado_lote, erro = _executar_com_tentativas(
                    db, f"lote {numero_lote} de {total_lotes}", _tentar_lote, _verificar_trava
                )
            except _TravaPerdida:
                resultado = _falha(numero_lote, motivo_trava_perdida)
                return resultado
            if erro is not None:
                resultado = _falha(numero_lote, _motivo_falha(erro))
                return resultado

            # Só depois do commit o lote passa a valer para os seguintes.
            for canonico, chave_nome, embedding in resultado_lote["canonicos_novos"]:
                catalogo.registrar(canonico, chave_nome, embedding)
            sugestoes_criadas += resultado_lote["sugestoes_criadas"]
            itens_ja_resolvidos += resultado_lote["itens_ja_resolvidos"]
            itens_sem_resposta += resultado_lote["itens_sem_resposta"]
            sugestoes_descartadas_marca += resultado_lote["sugestoes_descartadas_marca"]
            itens_marcados_sem_sugestao += resultado_lote["itens_marcados_sem_sugestao"]
            produtos_canonicos_criados += resultado_lote["produtos_canonicos_criados"]
            _publicar_progresso(numero_lote)

        resultado = {
            "status": "ok",
            "descricoes_unicas": len(chaves),
            "itens_pendentes": len(itens_pendentes),
            "total_lotes": total_lotes,
            "produtos_canonicos_criados": produtos_canonicos_criados,
            "sugestoes_criadas": sugestoes_criadas,
            "itens_ja_resolvidos": itens_ja_resolvidos,
            "itens_sem_resposta": itens_sem_resposta,
            "sugestoes_descartadas_marca": sugestoes_descartadas_marca,
            "itens_marcados_sem_sugestao": itens_marcados_sem_sugestao,
        }
        return resultado
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        resultado = {"status": "erro_inesperado", "motivo": str(exc)}
        return resultado
    finally:
        try:
            db.close()
            # Completa o mesmo dicionário devolvido em qualquer retorno,
            # com a sessão de negócio já fechada antes da auditoria. Sem
            # status, a execução foi interrompida por BaseException (nada é
            # devolvido) e o log ainda precisa dizer o que aconteceu.
            resultado.setdefault("status", "interrompida")
            resultado.update(contadores_filtro)
            # O que a regra fez aparece mesmo que o registro do ciclo falhe.
            resultado.update(contadores_triagem)
            if ciclo_id is not None:
                resultado.update(contadores_ciclo, ciclo_id=ciclo_id)
            resultado["consumo"] = consumo.para_dict()
            resultado["duracao_segundos"] = time.perf_counter() - inicio_execucao
            ganchos_agente.encerrar_ciclo(ciclo_id, resultado)
            _registrar_consumo_normalizacao(cliente_caso_id, task_id, resultado)
        finally:
            consumo_normalizacao.encerrar(token_consumo)


@celery_app.task(name="aplicar_eventos_pendentes")
def aplicar_eventos_pendentes(cliente_caso_id: int) -> dict:
    """
    Varre eventos ainda não aplicados (aplicado=False) de um caso e tenta
    aplicar de novo. Fecha a janela que a ordenação de commits de
    processar_xml_nfe não fecha sozinha: um crash entre o commit do evento
    (ou da nota) e o UPDATE que aplica o efeito deixa aplicado=False para
    sempre, sem nada que reprocesse aquela chave -- exceto esta varredura.

    Enfileirada pela rota de upload com um `countdown`, para rodar depois do
    lote assentar (ver app/api/routes_upload.py). Não existe celery-beat
    configurado neste projeto; se um dia existir, esta task é a candidata
    natural a virar periódica.
    """
    db = SessionLocal()
    try:
        pendentes = (
            db.query(EventoNFe.id)
            .filter(EventoNFe.cliente_caso_id == cliente_caso_id, EventoNFe.aplicado.is_(False))
            .all()
        )
        aplicados = 0
        com_falha = 0
        for (evento_id,) in pendentes:
            # Cada evento em try/except próprio -- um erro num evento (ex.:
            # nota apagada, dado inconsistente) não pode abortar a varredura
            # inteira e deixar os demais pendentes sem chance de aplicar.
            try:
                _aplicar_efeito_evento(db, evento_id)
            except Exception:  # noqa: BLE001
                db.rollback()
                com_falha += 1
                continue
            evento = db.get(EventoNFe, evento_id)
            if evento is not None and evento.aplicado:
                aplicados += 1
        # Eventos aplicados (cancelamento) mudam a situação das notas, então a
        # contagem do caso é refeita depois da varredura. Best-effort: broker
        # fora do ar não pode transformar a varredura em erro.
        try:
            recalcular_contagem_caso.delay(cliente_caso_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Contagem: falha ao enfileirar recálculo do caso %s: %r", cliente_caso_id, exc)
        return {
            "status": "ok",
            "verificados": len(pendentes),
            "aplicados": aplicados,
            "com_falha": com_falha,
        }
    finally:
        db.close()


# Quantas vezes o dono da trava recalcula seguidas por causa da marca "sujo";
# passado disso, reenfileira em vez de segurar o worker.
MAX_RODADAS_CONTAGEM = 5


def _situacao_da_trava(cliente_caso_id: int, task_id: str) -> str:
    """Confere a trava antes de gravar o recálculo: "dono" (renovada),
    "readquirida" (expirou durante o cálculo e NINGUÉM a pegou: SET NX a
    retomou) ou "perdida" (outra execução é a dona). Redis fora do ar conta
    como dono (fail-open, igual ao resto da trava)."""
    try:
        if trava_contagem.renovar(cliente_caso_id, task_id):
            return "dono"
        # renovar devolve 0 tanto para "de outro dono" quanto para "sem dono"
        # (TTL estourou). SET NX só vence no segundo caso.
        if trava_contagem.adquirir(cliente_caso_id, task_id):
            return "readquirida"
        return "perdida"
    except Exception as exc:  # noqa: BLE001
        logger.warning("Contagem: falha ao renovar trava do caso %s: %r", cliente_caso_id, exc)
        return "dono"


@celery_app.task(bind=True, name="recalcular_contagem_caso")
def recalcular_contagem_caso(self, cliente_caso_id: int) -> dict:
    """
    Recalcula contagem_itens do caso (app/contagem/motor.py), uma execução
    por caso de cada vez (app/core/trava_contagem.py). Quem não consegue a
    trava marca o caso como "sujo" e sai; o dono, ao terminar, consome a marca
    e recalcula de novo, até MAX_RODADAS_CONTAGEM. Sem Redis a trava é
    ignorada (fail-open): o recálculo é idempotente, pior caso é trabalho
    repetido.
    """
    task_id = self.request.id or f"direto-{uuid4()}"
    com_trava = True
    try:
        # Marca "sujo" ANTES de tentar a trava: se o dono estiver terminando,
        # ele olha a marca depois de soltar a trava e nos recalcula. Marcar
        # depois de falhar abria uma janela em que o dono já tinha conferido a
        # marca e saído, e esta mudança ficava sem recálculo.
        trava_contagem.marcar_sujo(cliente_caso_id)
        if not trava_contagem.adquirir(cliente_caso_id, task_id):
            return {"status": "ja_em_andamento", "motivo": "recálculo em andamento; marcado para repetir"}
        # Dono: a marca (nossa ou de quem chegou antes) é anterior à leitura
        # dos dados abaixo, então este cálculo já a cobre.
        trava_contagem.consumir_sujo(cliente_caso_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Contagem: trava indisponível no caso %s: %r", cliente_caso_id, exc)
        com_trava = False

    rodadas = 0
    resumo: dict = {}
    inicio = time.monotonic()
    try:
        while True:
            rodadas += 1
            db = SessionLocal()
            try:
                inicio_rodada = time.monotonic()
                resumo = recalcular_contagem(db, cliente_caso_id)
                logger.info(
                    "Contagem: caso %s recalculado em %.2fs (%s itens, rodada %s)",
                    cliente_caso_id, time.monotonic() - inicio_rodada, resumo.get("itens"), rodadas,
                )
                situacao_trava = _situacao_da_trava(cliente_caso_id, task_id) if com_trava else "dono"
                if situacao_trava == "perdida":
                    # Trava expirou e outra execução assumiu: não grava por
                    # cima dela; deixa a marca para alguém recalcular.
                    db.rollback()
                    com_trava = False
                    try:
                        trava_contagem.marcar_sujo(cliente_caso_id)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("Contagem: falha ao marcar caso %s como sujo: %r", cliente_caso_id, exc)
                    trava_contagem.registrar_falha(cliente_caso_id, "trava perdida para outra execução")
                    logger.warning("Contagem: trava do caso %s perdida; cálculo descartado", cliente_caso_id)
                    return {"status": "trava_perdida", "motivo": "outra execução assumiu o caso", "rodadas": rodadas}
                if situacao_trava == "readquirida":
                    # Ninguém mais tinha a trava, mas ela caiu no meio do
                    # cálculo: outra execução pode ter rodado e consumido a
                    # marca. Grava, e pede mais uma rodada com dados frescos.
                    logger.warning("Contagem: trava do caso %s expirou durante o cálculo; readquirida", cliente_caso_id)
                    trava_contagem.marcar_sujo(cliente_caso_id)
                db.commit()
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                logger.exception("Contagem: falha ao recalcular o caso %s", cliente_caso_id)
                trava_contagem.registrar_falha(cliente_caso_id, f"{type(exc).__name__}: {exc}")
                return {"status": "erro_inesperado", "motivo": str(exc), "rodadas": rodadas}
            finally:
                db.close()
            trava_contagem.limpar_falha(cliente_caso_id)

            if not com_trava:
                break
            try:
                if not trava_contagem.consumir_sujo(cliente_caso_id):
                    # Fecha a janela entre a última checagem e a liberação:
                    # solta a trava e olha a marca de novo.
                    trava_contagem.liberar(cliente_caso_id, task_id)
                    com_trava = False
                    if trava_contagem.consumir_sujo(cliente_caso_id):
                        if trava_contagem.adquirir(cliente_caso_id, task_id):
                            com_trava = True
                        else:
                            # Outra execução pegou a trava depois de a soltarmos:
                            # devolve a marca que consumimos, senão a mudança
                            # que ela representa não teria quem a recalculasse.
                            trava_contagem.marcar_sujo(cliente_caso_id)
                            break
                    else:
                        break
                else:
                    trava_contagem.renovar(cliente_caso_id, task_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Contagem: falha na trava do caso %s: %r", cliente_caso_id, exc)
                break
            if rodadas >= MAX_RODADAS_CONTAGEM:
                # Solta a trava antes de reenfileirar, senão a nova execução
                # só marcaria "sujo" e ninguém recalcularia.
                trava_contagem.liberar(cliente_caso_id, task_id)
                com_trava = False
                recalcular_contagem_caso.delay(cliente_caso_id)
                break
        duracao = round(time.monotonic() - inicio, 3)
        logger.info(
            "Contagem: caso %s concluído em %.2fs (%s itens, %s rodada(s))",
            cliente_caso_id, duracao, resumo.get("itens"), rodadas,
        )
        return {"status": "ok", "rodadas": rodadas, "duracao_segundos": duracao, **resumo}
    finally:
        if com_trava:
            try:
                trava_contagem.liberar(cliente_caso_id, task_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Contagem: falha ao liberar trava do caso %s: %r", cliente_caso_id, exc)


# ---------------------------------------------------------------------------
# Reprocessamentos de dados (app/reprocessamento/registro.py)
# ---------------------------------------------------------------------------

# Execução automática que não pegou a trava global (outra está rodando)
# volta para a fila depois deste intervalo, sem log.
ESPERA_REENFILEIRAR_REPROCESSAMENTO = 60
STATUS_REPROCESSAMENTO_ATIVOS = ("na_fila", "em_andamento")
# `na_fila` mais velha que isto, com a trava livre, é mensagem perdida (maior que
# o countdown de reenfileiramento).
MAX_ESPERA_NA_FILA = timedelta(minutes=15)
_MAX_ERRO_NO_LOG = 300


def _registrar_log_reprocessamento(db, execucao, acao: str, resumo: str) -> None:
    db.add(
        LogAuditoria(
            usuario_id=execucao.disparado_por_id,
            acao=acao,
            resultado_resumo=resumo,
            reprocessamento_id=execucao.id,
        )
    )


def _descrever_execucao(execucao) -> str:
    escopo = "todos" if execucao.escopo == "todos" else f"caso {execucao.cliente_caso_id}"
    texto = f"{execucao.nome} · {escopo}"
    if execucao.origem_id is not None:
        texto += " · repetição"
    return texto


def _encerrar_execucao(execucao_id: int, status: str, resultado: dict | None, erro: str | None) -> None:
    """Grava o fim da execução e o log correspondente numa sessão própria
    (a do script já foi fechada e pode ter ficado em estado ruim)."""
    db = SessionLocal()
    try:
        execucao = db.get(ExecucaoReprocessamento, execucao_id)
        if execucao is None:
            return
        execucao.status = status
        execucao.terminado_em = datetime.utcnow()
        execucao.resultado = json.dumps(resultado, ensure_ascii=False) if resultado is not None else None
        execucao.erro = erro
        duracao = round((execucao.terminado_em - execucao.iniciado_em).total_seconds())
        if status == "concluido":
            resultado = resultado or {}
            resumo = (
                f"{_descrever_execucao(execucao)} · {resultado.get('notas_processadas', 0)} nota(s), "
                f"{resultado.get('notas_com_problema', 0)} problema(s), "
                f"{resultado.get('casos_recalculados', 0)} caso(s) com recálculo enfileirado, "
                f"{duracao}s"
            )
            _registrar_log_reprocessamento(db, execucao, "reprocessamento_concluido", resumo)
        else:
            resumo = f"{_descrever_execucao(execucao)} · {(erro or '')[:_MAX_ERRO_NO_LOG]}"
            _registrar_log_reprocessamento(db, execucao, "reprocessamento_falhou", resumo)
        db.commit()
    finally:
        db.close()


@celery_app.task(bind=True, name="executar_reprocessamento")
def executar_reprocessamento(self, execucao_id: int) -> dict:
    """
    Executa uma ExecucaoReprocessamento (nome do registro + escopo) sob a trava
    global. Sem a trava: execução automática (sem usuário) volta para a fila
    com countdown; a manual falha na hora. Grava o log `reprocessamento_iniciado`
    só quando começa de fato e `reprocessamento_concluido` ou
    `reprocessamento_falhou` ao terminar.
    """
    task_id = self.request.id or f"direto-{uuid4()}"
    db = SessionLocal()
    try:
        execucao = db.get(ExecucaoReprocessamento, execucao_id)
        if execucao is None:
            return {"status": "inexistente"}
        if execucao.status not in STATUS_REPROCESSAMENTO_ATIVOS:
            return {"status": "ignorada", "motivo": f"execução já {execucao.status}"}
        automatica = execucao.disparado_por_id is None
        nome = execucao.nome
        escopo_caso = execucao.cliente_caso_id if execucao.escopo == "caso" else None
    finally:
        db.close()

    com_trava = True
    try:
        adquirida = trava_reprocessamento.adquirir(task_id)
    except Exception as exc:  # noqa: BLE001 -- Redis fora do ar: segue sem trava (fail-open)
        logger.warning("Reprocessamento: trava indisponível: %r", exc)
        com_trava = False
        adquirida = True

    if not adquirida:
        # Daqui em diante, falha de fila ou de banco encerra a task: nunca se
        # segue para a execução sem a trava.
        if automatica:
            try:
                executar_reprocessamento.apply_async(
                    args=[execucao_id], countdown=ESPERA_REENFILEIRAR_REPROCESSAMENTO
                )
            except Exception as exc:  # noqa: BLE001
                logger.exception("Reprocessamento: falha ao reenfileirar a execução %s", execucao_id)
                _tentar_encerrar_como_falha(execucao_id, f"não foi possível reenfileirar: {exc!r}"[:2000])
                raise
            return {"status": "reenfileirada"}
        db = SessionLocal()
        try:
            execucao = db.get(ExecucaoReprocessamento, execucao_id)
            execucao.status = "falhou"
            execucao.terminado_em = datetime.utcnow()
            execucao.erro = "já havia outro reprocessamento em andamento"
            db.commit()
        finally:
            db.close()
        return {"status": "ja_em_andamento"}

    try:
        # Com a trava na mão: caso excluído e execução automática repetida
        # (dois boots criaram duas) encerram sem rodar.
        db = SessionLocal()
        try:
            execucao = db.get(ExecucaoReprocessamento, execucao_id)
            motivo_encerrar = None
            if execucao.escopo == "caso" and (
                execucao.cliente_caso_id is None or db.get(ClienteCaso, execucao.cliente_caso_id) is None
            ):
                motivo_encerrar = "caso excluído"
            elif automatica and (
                db.query(ExecucaoReprocessamento.id)
                .filter(
                    ExecucaoReprocessamento.nome == nome,
                    ExecucaoReprocessamento.escopo == "todos",
                    ExecucaoReprocessamento.status == "concluido",
                )
                .first()
                is not None
            ):
                # Não existe status "ignorada" no enum e a execução não pode
                # ficar ativa: termina como `falhou`, com o motivo no erro.
                motivo_encerrar = "já concluído por outra execução"
        finally:
            db.close()
        if motivo_encerrar is not None:
            _encerrar_execucao(execucao_id, "falhou", None, motivo_encerrar)
            return {"status": "falhou", "motivo": motivo_encerrar}

        db = SessionLocal()
        try:
            execucao = db.get(ExecucaoReprocessamento, execucao_id)
            execucao.status = "em_andamento"
            execucao.iniciado_em = datetime.utcnow()
            _registrar_log_reprocessamento(db, execucao, "reprocessamento_iniciado", _descrever_execucao(execucao))
            db.commit()
        finally:
            db.close()

        def renovar() -> None:
            if not com_trava:
                return
            try:
                dono = trava_reprocessamento.renovar(task_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Reprocessamento: falha ao renovar a trava: %r", exc)
                return
            if not dono:
                raise RuntimeError("trava do reprocessamento perdida para outra execução")

        try:
            definicao = REPROCESSAMENTOS.get(nome)
            if definicao is None:
                raise RuntimeError(f"reprocessamento '{nome}' não está mais no registro")
            resultado = definicao.executar(escopo_caso, renovar)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Reprocessamento %s (execução %s) falhou", nome, execucao_id)
            _encerrar_execucao(execucao_id, "falhou", None, f"{type(exc).__name__}: {exc}"[:2000])
            return {"status": "falhou", "motivo": str(exc)}
        _encerrar_execucao(execucao_id, "concluido", resultado, None)
        return {"status": "ok"}
    finally:
        if com_trava:
            try:
                trava_reprocessamento.liberar(task_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Reprocessamento: falha ao liberar a trava: %r", exc)


def _tentar_encerrar_como_falha(execucao_id: int, erro: str) -> None:
    try:
        _encerrar_execucao(execucao_id, "falhou", None, erro)
    except Exception:  # noqa: BLE001 -- melhor esforço; quem chamou vai relevantar o erro original
        logger.exception("Reprocessamento: não foi possível marcar a execução %s como falha", execucao_id)


def recuperar_orfas_reprocessamento(db) -> int:
    """
    Marca como `falhou` as execuções que ninguém mais vai terminar. Só age com
    a trava LIVRE (ocupada, pode ser uma execução viva ou o TTL de um worker
    morto que ainda não venceu): `em_andamento` vira "interrompido: worker
    reiniciou" e `na_fila` mais velha que MAX_ESPERA_NA_FILA vira "mensagem
    perdida na fila". Grava o log `reprocessamento_falhou`. Devolve quantas
    recuperou. Chamada no boot do worker e, de forma preguiçosa, pelas rotas
    `GET /api/reprocessamentos/{id}` e `POST .../repetir`.
    """
    # Livre CONFIRMADA: com o Redis fora do ar a task roda sem trava, e uma
    # leitura que falhou não prova que a execução em_andamento morreu.
    if not trava_reprocessamento.livre_confirmada():
        return 0
    agora = datetime.utcnow()
    limite_fila = agora - MAX_ESPERA_NA_FILA
    candidatas = (
        db.query(ExecucaoReprocessamento)
        .filter(ExecucaoReprocessamento.status.in_(STATUS_REPROCESSAMENTO_ATIVOS))
        .all()
    )
    recuperadas = 0
    for execucao in candidatas:
        if execucao.status == "em_andamento":
            erro = "interrompido: worker reiniciou"
        elif execucao.iniciado_em is not None and execucao.iniciado_em < limite_fila:
            erro = "mensagem perdida na fila"
        else:
            continue
        execucao.status = "falhou"
        execucao.terminado_em = agora
        execucao.erro = erro
        _registrar_log_reprocessamento(
            db, execucao, "reprocessamento_falhou", f"{_descrever_execucao(execucao)} · {erro}"
        )
        recuperadas += 1
    if recuperadas:
        db.commit()
    return recuperadas


@celery_app.task(name="agendar_reprocessamentos_pendentes")
def agendar_reprocessamentos_pendentes_task() -> dict:
    """Reexecuta o agendador (agendada com atraso pelo boot quando a trava
    estava ocupada, para rever órfãs e pendentes depois que ela vencer)."""
    return agendar_reprocessamentos_pendentes()


def agendar_reprocessamentos_pendentes() -> dict:
    """
    Chamado quando o worker sobe (sinal worker_ready, app/workers/celery_app.py)
    e pela task `agendar_reprocessamentos_pendentes_task`.
    1) Recupera as órfãs (`recuperar_orfas_reprocessamento`). Se a trava estiver
       ocupada, agenda uma nova passada para depois que ela expirar (TTL + 60s),
       porque a ocupante pode ser a trava de um worker morto. 2) Cada nome do
       registro sem execução `concluido` com escopo `todos` e sem execução já
       agendada (na_fila/em_andamento) ganha uma execução automática e vai para
       a fila. Nunca levanta: um erro aqui não pode derrubar o worker.
    """
    resumo = {"orfas": 0, "agendadas": []}
    try:
        db = SessionLocal()
        try:
            resumo["orfas"] = recuperar_orfas_reprocessamento(db)
            if trava_reprocessamento.em_andamento():
                try:
                    agendar_reprocessamentos_pendentes_task.apply_async(
                        countdown=trava_reprocessamento.TTL_TRAVA + 60
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Reprocessamento: falha ao reagendar o agendador: %r", exc)

            for nome in REPROCESSAMENTOS:
                concluida = (
                    db.query(ExecucaoReprocessamento.id)
                    .filter(
                        ExecucaoReprocessamento.nome == nome,
                        ExecucaoReprocessamento.escopo == "todos",
                        ExecucaoReprocessamento.status == "concluido",
                    )
                    .first()
                )
                agendada = (
                    db.query(ExecucaoReprocessamento.id)
                    .filter(
                        ExecucaoReprocessamento.nome == nome,
                        ExecucaoReprocessamento.status.in_(STATUS_REPROCESSAMENTO_ATIVOS),
                    )
                    .first()
                )
                if concluida is not None or agendada is not None:
                    continue
                execucao = ExecucaoReprocessamento(
                    nome=nome, escopo="todos", status="na_fila", iniciado_em=datetime.utcnow()
                )
                db.add(execucao)
                db.commit()
                try:
                    executar_reprocessamento.delay(execucao.id)
                except Exception as exc:  # noqa: BLE001 -- sem fila, tenta de novo no próximo boot
                    logger.warning("Reprocessamento %s: falha ao enfileirar: %r", nome, exc)
                    execucao.status = "falhou"
                    execucao.terminado_em = datetime.utcnow()
                    execucao.erro = f"não foi possível enfileirar: {exc!r}"[:2000]
                    db.commit()
                    continue
                resumo["agendadas"].append(nome)
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        logger.exception("Reprocessamento: falha ao agendar os pendentes no boot")
    return resumo
