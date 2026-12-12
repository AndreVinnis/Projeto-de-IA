"""
Único módulo do agente que o código existente importa.

Em `AGENTE_MODO=desligado` todo gancho é neutro. Fora dele, uma falha aqui é
logada e engolida (o agente não pode derrubar o upload, a normalização nem a
revisão), com exceção do congelamento da primeira revisão, que faz parte da
transação da revisão. Não importar app.workers.tasks no topo (ele importa este
módulo).
"""

import json
import logging
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import wraps

from sqlalchemy.orm import Session

from app.agente import config, desempenho, gerador
from app.agente import atuadores as atuadores_agente
from app.agente.acoes import SugerirPorRegra
from app.agente.agente import AgenteNormalizacao
from app.agente.aprendizagem import ler_mapeamentos
from app.agente.estado import carregar_estado, carregar_vocabulario_ativo
from app.agente.percepcoes import DecisaoSugestao, JanelaExpirou, UploadConcluido
from app.agente import janela
from app.contagem import triagem
from app.contagem.triagem_nucleo import ItemTriagem
from app.core.database import SessionLocal
from app.models.models import (
    CicloAgente, ItemNota, Nota, ProdutoCanonico, StatusRevisao, SugestaoNormalizacao,
)

logger = logging.getLogger(__name__)

# Contadores que a triagem devolve e o ciclo grava com o mesmo nome.
CONTADORES_TRIAGEM = ("resolvidas_sim_exato", "resolvidas_vocabulario", "sugestoes_regra", "enviadas_ia")


@dataclass(frozen=True)
class ResultadoGanchoTriagem:
    itens_por_chave: dict[str, list[int]]  # o que segue para a IA
    # colunas extras da sugestão, por item (previsão em sombra, ciclo_id)
    campos_por_item: dict[int, dict[str, object]] = field(default_factory=dict)
    contadores: dict[str, int] = field(default_factory=dict)  # CONTADORES_TRIAGEM


def _gancho(neutro: Callable[..., object]):
    """`neutro` recebe os mesmos argumentos do gancho e devolve o valor usado
    em `desligado` ou quando o gancho falha."""

    def decorar(funcao):
        @wraps(funcao)
        def envolvida(*args, **kwargs):
            if config.modo() == "desligado":
                return neutro(*args, **kwargs)
            try:
                return funcao(*args, **kwargs)
            except Exception:  # noqa: BLE001
                logger.exception("Agente: falha no gancho %s", funcao.__name__)
                return neutro(*args, **kwargs)

        return envolvida

    return decorar


def _nada(*args, **kwargs) -> None:
    return None


def _sem_campos(*args, **kwargs) -> dict:
    return {}


def _sem_triagem(db, cliente_caso_id, ciclo_id, itens_por_chave, *args, **kwargs) -> ResultadoGanchoTriagem:
    """Tudo vai à IA. Com ciclo, cada item ainda leva o `ciclo_id`, para o
    ciclo não perder as sugestões da IA."""
    campos = {}
    if ciclo_id is not None:
        campos = {i: {"ciclo_id": ciclo_id} for ids in itens_por_chave.values() for i in ids}
    return ResultadoGanchoTriagem(itens_por_chave=itens_por_chave, campos_por_item=campos)


# Colunas da SugestaoNormalizacao que um gancho pode preencher na sugestão da
# IA, com o tamanho das de texto curto.
_TAMANHOS_CAMPOS = {"classe_triagem": 12, "motivo_triagem": 500}
_CAMPOS_JSON = ("regras_aplicadas", "mapeamentos_ia")
_CAMPOS_PERMITIDOS = (*_TAMANHOS_CAMPOS, *_CAMPOS_JSON, "canonico_previsto_id", "ciclo_id")


def campos_validos(campos: dict, canonicos: Collection[int]) -> dict:
    """
    Filtra o que os ganchos devolveram antes de entrar no INSERT do lote, que já
    pagou a chamada à IA: um campo extra não pode derrubá-lo. Coluna fora da
    lista sai, texto é cortado, lista vira JSON e a previsão de um canônico que
    não existe mais (transferido durante a execução) é descartada.
    """
    validos = {}
    for nome, valor in campos.items():
        if nome not in _CAMPOS_PERMITIDOS:
            logger.warning("Agente: campo %r ignorado na sugestão", nome)
            continue
        if nome == "canonico_previsto_id" and valor not in canonicos:
            continue
        if nome in _TAMANHOS_CAMPOS and valor is not None:
            valor = str(valor)[: _TAMANHOS_CAMPOS[nome]]
        if nome in _CAMPOS_JSON and valor is not None and not isinstance(valor, str):
            valor = json.dumps(valor, ensure_ascii=False, default=str)
        validos[nome] = valor
    return validos


@_gancho(_nada)
def ao_concluir_upload(cliente_caso_id: int, lote_id: str) -> None:
    """Abre ou renova a janela automática após o último arquivo do lote."""
    if config.disparo() == "manual":
        return None
    marca = janela.nova_marca()
    with SessionLocal() as db:
        estado = replace(carregar_estado(db, cliente_caso_id), marca_janela=marca)
        acoes = AgenteNormalizacao(estado).passo(UploadConcluido(cliente_caso_id, lote_id))
        atuadores_agente.executar(db, acoes)
    # A marca só vale depois do agendamento: se algo falhar antes, a janela
    # anterior continua de pé e ainda fecha o lote.
    janela.gravar(cliente_caso_id, marca)


@_gancho(_nada)
def ao_expirar_janela(cliente_caso_id: int, marca: str) -> None:
    """Revalida a marca e executa as ações da janela na sessão do worker."""
    with SessionLocal() as db:
        estado = carregar_estado(db, cliente_caso_id)
        acoes = AgenteNormalizacao(estado).passo(JanelaExpirou(cliente_caso_id, marca))
        atuadores_agente.executar(db, acoes)


@_gancho(_nada)
def iniciar_ciclo(cliente_caso_id: int, task_id: str | None, disparo: str) -> int | None:
    with SessionLocal() as db:
        ciclo = CicloAgente(
            cliente_caso_id=cliente_caso_id,
            modo=config.modo(),
            disparo=disparo,
            task_id=task_id,
        )
        db.add(ciclo)
        db.commit()
        return ciclo.id


@_gancho(_nada)
def encerrar_ciclo(ciclo_id: int | None, resultado: dict) -> None:
    if ciclo_id is None:
        return
    consumo = resultado.get("consumo") or {}
    status = resultado["status"]
    # Com filtro por nome, o ciclo conta só os itens aprovados (as chaves
    # também são só as aprovadas).
    itens = resultado.get("itens_aprovados_filtro", resultado.get("itens_pendentes", 0))
    if status == "ok" and not itens:
        status = "vazio"
    with SessionLocal() as db:
        ciclo = db.get(CicloAgente, ciclo_id)
        if ciclo is None:  # caso excluído durante a execução
            return
        ciclo.encerrado_em = datetime.utcnow()
        ciclo.status = status
        ciclo.itens_pendentes = itens
        for campo in ("chaves_pendentes", *CONTADORES_TRIAGEM):
            setattr(ciclo, campo, resultado.get(campo, 0))
        ciclo.sugestoes_ia = resultado.get("sugestoes_criadas", 0)
        ciclo.chamadas_ia = consumo.get("tentativas_claude", 0)
        for campo in ("tokens_entrada", "tokens_saida", "tokens_cache_criacao", "tokens_cache_leitura"):
            setattr(ciclo, campo, consumo.get(campo, 0))
        db.commit()


def triar_pendentes(
    db: Session,
    cliente_caso_id: int,
    ciclo_id: int | None,
    itens_por_chave: dict[str, list[int]],
    dados_por_chave: dict[str, dict],
    verificar_trava: Callable[[], None],
) -> ResultadoGanchoTriagem:
    """
    Recebe a sessão do worker sem escrita pendente. Quem grava commita aqui,
    chamando `verificar_trava()` antes do commit (levanta quando a trava do caso
    foi perdida, e essa exceção chega ao worker). Qualquer outra falha faz
    rollback e manda tudo para a IA.

    `dados_por_chave` traz os dados só do PRIMEIRO item de cada chave, e a chave
    não inclui o NCM: a triagem é por item, então relê cada item pelo `db`.
    """
    argumentos = (db, cliente_caso_id, ciclo_id, itens_por_chave)
    if config.modo() == "desligado":
        return _sem_triagem(*argumentos)

    trava_perdida: list[Exception] = []

    def _verificar() -> None:
        from app.workers.tasks import _TravaPerdida

        try:
            verificar_trava()
        except _TravaPerdida as exc:
            # Só a trava perdida para a execução. Um erro do Redis aqui é uma
            # falha da triagem como outra: a IA confere a trava antes de gastar.
            trava_perdida.append(exc)
            raise

    try:
        return _triar(*argumentos, dados_por_chave, _verificar)
    except Exception:  # noqa: BLE001
        # Sem o rollback, um flush que falhou deixa a sessão do worker inútil.
        db.rollback()
        if trava_perdida:
            raise trava_perdida[0]
        logger.exception("Agente: falha na triagem do caso %s", cliente_caso_id)
        return _sem_triagem(*argumentos)


def _pendentes(db, cliente_caso_id: int, ids: set[int], *colunas) -> list:
    """Lê pelo caso e filtra em Python: um `IN` com dezenas de milhares de ids
    faz o MySQL desistir do índice."""
    from app.workers.tasks import filtrar_pendentes

    consulta = filtrar_pendentes(db.query(ItemNota.id, *colunas), cliente_caso_id)
    return [linha for linha in consulta if linha[0] in ids]


def _triar(db, cliente_caso_id, ciclo_id, itens_por_chave, dados_por_chave, verificar_trava) -> ResultadoGanchoTriagem:
    """
    Regra ou IA, item a item. Em `ativo` grava as sugestões da regra, em commit
    próprio, e tira esses itens do envio. Em `sombra` só leva a previsão para a
    sugestão da IA. O commit é o último passo: antes dele, qualquer falha manda
    tudo para a IA sem deixar o ciclo com números errados.
    """
    modo = config.modo()
    ids = {i for ids_da_chave in itens_por_chave.values() for i in ids_da_chave}
    linhas = {
        linha[0]: linha
        for linha in _pendentes(
            db, cliente_caso_id, ids, ItemNota.descricao_original, ItemNota.marca,
            ItemNota.ncm, ItemNota.unidade, Nota.emitente_nome,
        )
    }
    decisoes = desempenho.avaliar(
        [ItemTriagem(*linha[:4]) for linha in linhas.values()],
        triagem.carregar_contexto(db, cliente_caso_id),
        carregar_vocabulario_ativo(db, cliente_caso_id),
    )
    resolvidos = {i: d for i, d in decisoes.items() if d.resolvido_por is not None}

    gravar: dict = {}
    fora_do_envio: dict = {}
    if modo == "ativo" and resolvidos:
        # Nada foi escrito até aqui: o rollback renova o snapshot do MySQL para
        # ver o que uma pessoa vinculou ou transferiu durante a triagem.
        db.rollback()
        pendentes = {linha[0] for linha in _pendentes(db, cliente_caso_id, set(resolvidos))}
        canonicos = {
            i for (i,) in db.query(ProdutoCanonico.id).filter(
                ProdutoCanonico.cliente_caso_id == cliente_caso_id
            )
        }
        gravar = {i: d for i, d in resolvidos.items() if i in pendentes and d.canonico_id in canonicos}
        # O que deixou de estar pendente também não vai à IA.
        fora_do_envio = {i: d for i, d in resolvidos.items() if i in gravar or i not in pendentes}

    para_ia = gerador.selecionar_para_ia(itens_por_chave, fora_do_envio, modo)
    campos_por_item = {}
    for chave, ids_da_chave in para_ia.items():
        # A IA recebe os dados de um item da chave: tem de ser um que vai a ela,
        # não o que a regra resolveu (o NCM pode ser outro). O worker usa este
        # mesmo dicionário nos lotes.
        primeiro = ids_da_chave[0]
        if primeiro != itens_por_chave[chave][0] and primeiro in linhas and chave in dados_por_chave:
            _, descricao, marca, ncm, unidade, emitente = linhas[primeiro]
            dados_por_chave[chave] = {
                "descricao": descricao, "marca": marca, "ncm": ncm,
                "unidade": unidade, "emitente": emitente,
            }
        for item_id in ids_da_chave:
            decisao = decisoes.get(item_id)
            campos = {} if ciclo_id is None else {"ciclo_id": ciclo_id}
            if decisao is not None:
                campos.update(classe_triagem=decisao.classe, motivo_triagem=decisao.motivo)
                if modo == "sombra" and decisao.resolvido_por is not None:
                    campos["canonico_previsto_id"] = decisao.canonico_id
                    if decisao.regras_aplicadas:
                        campos["regras_aplicadas"] = list(decisao.regras_aplicadas)
            campos_por_item[item_id] = campos

    # Chave resolvida = nenhum item dela precisa da IA; se algum precisou do
    # vocabulário, conta como vocabulário. Em `sombra` é o que a regra teria feito.
    cobertos = fora_do_envio if modo == "ativo" else resolvidos
    contadores = {"resolvidas_sim_exato": 0, "resolvidas_vocabulario": 0, "sugestoes_regra": len(gravar)}
    for ids_da_chave in itens_por_chave.values():
        if not all(i in cobertos for i in ids_da_chave):
            continue
        if modo == "ativo" and not any(i in gravar for i in ids_da_chave):
            continue
        usou_vocabulario = any(cobertos[i].resolvido_por == "vocabulario" for i in ids_da_chave)
        contadores["resolvidas_vocabulario" if usou_vocabulario else "resolvidas_sim_exato"] += 1

    if gravar:
        _gravar_sugestoes(db, ciclo_id, gravar)
        verificar_trava()
        db.commit()
    return ResultadoGanchoTriagem(para_ia, campos_por_item, contadores)


def _gravar_sugestoes(db, ciclo_id: int | None, decisoes: dict) -> None:
    grupos: dict[tuple, list[int]] = {}
    for item_id, d in sorted(decisoes.items()):
        chave = (d.canonico_id, d.confianca, d.classe, d.motivo, d.regras_aplicadas)
        grupos.setdefault(chave, []).append(item_id)
    atuadores_agente.executar(db, [
        SugerirPorRegra(tuple(item_ids), *chave, ciclo_id=ciclo_id)
        for chave, item_ids in grupos.items()
    ])


@_gancho(_sem_campos)
def campos_da_resposta(sugestao_ia: object) -> dict:
    """Campos extras de aprendizagem presentes na resposta da IA."""
    mapeamentos = ler_mapeamentos(getattr(sugestao_ia, "mapeamentos", None))
    if not mapeamentos:
        return {}
    return {"mapeamentos_ia": [{"de": m.de, "para": m.para} for m in mapeamentos]}


def ao_primeira_revisao(sugestao: SugestaoNormalizacao, canonico_id: int | None) -> None:
    """Frente 1. Roda dentro da transação da revisão, então NÃO é fail-open.
    Só é chamado quando a sugestão estava PENDENTE (correção posterior não é
    primeira revisão). `canonico_id` é None na rejeição."""
    if config.modo() == "desligado":
        return None
    from app.agente.critico import congelar_primeira_revisao

    congelar_primeira_revisao(sugestao, canonico_id, datetime.utcnow())


def _processar_revisoes(db: Session, sugestao_ids: list[int], usuario_id: int) -> None:
    if not sugestao_ids:
        return
    linhas = (
        db.query(
            Nota.cliente_caso_id,
            SugestaoNormalizacao.id,
            SugestaoNormalizacao.origem,
            SugestaoNormalizacao.mapeamentos_ia,
            ItemNota.id,
            ItemNota.descricao_original,
            ItemNota.produto_canonico_id,
            SugestaoNormalizacao.produto_canonico_sugerido_id,
            ProdutoCanonico.nome_canonico,
        )
        .join(ItemNota, ItemNota.nota_id == Nota.id)
        .join(SugestaoNormalizacao, SugestaoNormalizacao.item_nota_id == ItemNota.id)
        .join(ProdutoCanonico, ProdutoCanonico.id == SugestaoNormalizacao.produto_canonico_sugerido_id)
        .filter(
            SugestaoNormalizacao.id.in_(sugestao_ids),
            SugestaoNormalizacao.origem == "ia",
            SugestaoNormalizacao.status == StatusRevisao.CONFIRMADO,
            SugestaoNormalizacao.mapeamentos_ia.isnot(None),
            SugestaoNormalizacao.mapeamentos_ia != "",
        )
        .order_by(Nota.cliente_caso_id, SugestaoNormalizacao.id)
        .all()
    )
    por_caso: dict[int, list] = {}
    for linha in linhas:
        try:
            bruto = json.loads(linha.mapeamentos_ia)
        except (TypeError, ValueError):
            continue
        mapeamentos = tuple(ler_mapeamentos(bruto))
        if not mapeamentos:
            continue
        caso_id, sugestao_id, origem, _, item_id, descricao, canonico_atual, canonico_sugerido, nome = linha
        decisao = "confirmada" if canonico_atual == canonico_sugerido else "corrigida"
        percepcao = DecisaoSugestao(
            cliente_caso_id=caso_id,
            sugestao_id=sugestao_id,
            origem=origem,
            decisao=decisao,
            canonico_sugerido_id=canonico_sugerido,
            canonico_escolhido_id=canonico_atual,
            descricao_original=descricao,
            nome_canonico_sugerido=nome,
            mapeamentos=mapeamentos,
            usuario_id=usuario_id,
        )
        por_caso.setdefault(caso_id, []).append(percepcao)
    if not por_caso:
        return

    for caso_id, percepcoes in por_caso.items():
        estado = carregar_estado(db, caso_id)
        acoes = []
        conhecidos = set(estado.pares_conhecidos)
        for percepcao in percepcoes:
            agente = AgenteNormalizacao(replace(estado, pares_conhecidos=frozenset(conhecidos)))
            novas = agente.passo(percepcao)
            acoes.extend(novas)
            conhecidos.update((a.termo_origem, a.termo_destino) for a in novas if hasattr(a, "termo_origem"))
        if acoes:
            # Descarta o snapshot lido no lote de revisão antes das travas MySQL.
            db.rollback()
            atuadores_agente.executar(db, acoes)
            db.commit()


@_gancho(_nada)
def ao_revisar(sugestao_ids: list[int], usuario_id: int) -> None:
    """Aprende só com confirmações de sugestões da IA, sem afetar a revisão."""
    with SessionLocal() as db:
        _processar_revisoes(db, sugestao_ids, usuario_id)
