import logging
import re
from typing import NoReturn, Optional

import sqlglot
from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy import case, func, or_, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.ai.consulta_nl_sql import (
    FINALIDADES_VALIDAS,
    LIMIAR_FILTRO_CONSULTA,
    MAX_CONSULTAS,
    TOP_K_CONSULTA,
    gerar_plano_consulta,
)
from app.ai.embeddings import gerar_embedding_pergunta, selecionar_candidatos_similares
from app.api.routes_contagem import ROTULO_SEM_CODIGO
from app.contagem import motivos
from app.contagem.nome_canonico import agrupar_canonicos
from app.core import limite_taxa, trava_contagem
from app.core.config import settings
from app.core.auth import usuario_atual_ativo
from app.core.database import SessionConsulta, SessionLocal
from app.core.regras_consulta import (
    RegraConsultaViolada,
    ids_de_canonico_filtrados,
    validar_regras_contagem,
)
from app.core.resposta_consulta import (
    ResultadoSql,
    acrescentar_observacao_de_canceladas,
    avisos_de_canceladas,
    complemento_de_bloqueio_por_canceladas,
    montar_resposta,
    resposta_zerada,
    unidades_do_resultado,
    verificar_texto_sobre_canceladas,
)
from app.core.sql_seguranca import (
    EscolhaCanceladas,
    SqlInseguro,
    contagem_sem_notas,
    le_so_catalogo,
    motivo_sem_prova_da_situacao,
    validar_e_finalizar_sql,
)
from app.models.models import (
    ContagemItem,
    ItemNota,
    LogAuditoria,
    Nota,
    ProdutoCanonico,
    Usuario,
)

logger = logging.getLogger(__name__)
MAX_IDS_DIAGNOSTICO = 100
_ROTULO_SITUACAO_NO_DIAGNOSTICO = {"saiu": "Saída", "devolucao_descontada": "Devolução descontada"}

router = APIRouter()

# Teto da pergunta: cada chamada vai inteira para o Claude, então o tamanho
# é custo direto (e superfície de prompt injection).
TAMANHO_MAXIMO_PERGUNTA = 1000

_REGEX_LIMIT_FINAL = re.compile(r"LIMIT\s+(\d+)\s*;?\s*$", re.IGNORECASE)


def _juntar_sqls(
    sqls: list[tuple[str, str]],
    resposta_modelo: Optional[str] = None,
    escolha_canceladas: Optional[str] = None,
) -> str:
    """Formata todos os SQLs (finalidade, sql) juntos, legíveis, para o único
    campo de auditoria existente (logs_auditoria.sql_gerado, TEXT). O modelo
    de frase-resposta entra como comentário -- é o único registro de qual
    trecho da frase final veio de marcador (valor do banco) e qual foi texto
    livre escrito pela IA (RNF-004: rastreabilidade jurídica)."""
    partes = [f"-- Notas canceladas: {escolha_canceladas}"] if escolha_canceladas else []
    partes.extend(
        f"-- Consulta {indice} ({finalidade})\n{sql};"
        for indice, (finalidade, sql) in enumerate(sqls, start=1)
    )
    if resposta_modelo:
        partes.append(f"-- Modelo de resposta: {resposta_modelo}")
    return "\n\n".join(partes)


def _limite_da_consulta(sql: str) -> Optional[int]:
    """Extrai o valor do LIMIT final (sempre presente após
    validar_e_finalizar_sql) para detectar se a consulta pode ter sido
    truncada -- o número de linhas devolvidas bateu exatamente no teto."""
    match = _REGEX_LIMIT_FINAL.search(sql)
    return int(match.group(1)) if match else None


def _usa_contagem_itens(sqls: list[tuple[str, str]]) -> bool:
    for _, sql in sqls:
        try:
            arvore = sqlglot.parse_one(sql, read="mysql")
        except sqlglot.errors.SqlglotError:
            continue
        if any(t.name.lower() == "contagem_itens" for t in arvore.find_all(sqlglot.exp.Table)):
            return True
    return False


def _le_tabelas(sqls: list[tuple[str, str]], nomes: set[str]) -> bool:
    for _, sql in sqls:
        try:
            arvore = sqlglot.parse_one(sql, read="mysql")
        except sqlglot.errors.SqlglotError:
            continue
        if any(t.name.lower() in nomes for t in arvore.find_all(sqlglot.exp.Table)):
            return True
    return False


def _aviso_quantidade(
    db: Session,
    cliente_caso_id: int,
    sqls_finais: list[tuple[str, str]],
    canonicos: list[dict],
) -> Optional[dict]:
    """Aviso de itens fora da conta aguardando normalização de quantidade
    (motivos em `motivos.CODIGOS_AGUARDANDO_QUANTIDADE`) quando a consulta lê
    contagem_itens ou itens_nota. Conta os itens da fila dos canônicos
    filtrados (ids do WHERE de cada consulta, expandidos pelos grupos de
    canônicos equivalentes) ou, se alguma consulta não filtra produto, do caso
    inteiro (`produto_canonico_ids` vazio). Itens da fila são de notas
    autorizadas, então o aviso vale com qualquer opção de canceladas. Só
    informa: nunca muda o SQL. None = nada a avisar (ou falha ao contar)."""
    lidas = [par for par in sqls_finais if _le_tabelas([par], {"contagem_itens", "itens_nota"})]
    if not lidas:
        return None
    filtros = [ids_de_canonico_filtrados(sql) for _, sql in lidas]
    ids: set[int] = set()
    if all(f is not None for f in filtros):
        ids = set().union(*filtros)
        if not ids:
            return None  # filtros contraditórios: a consulta não lê nenhum produto
        for grupo in agrupar_canonicos(canonicos):
            if ids & set(grupo):
                ids |= set(grupo)
    try:
        query = db.query(func.count(ContagemItem.item_nota_id)).filter(
            ContagemItem.cliente_caso_id == cliente_caso_id,
            ContagemItem.situacao == "fora",
            ContagemItem.motivo_codigo.in_(sorted(motivos.CODIGOS_AGUARDANDO_QUANTIDADE)),
        )
        if ids:
            query = query.filter(ContagemItem.produto_canonico_id.in_(sorted(ids)))
        total = int(query.scalar() or 0)
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Consulta: falha ao contar itens aguardando quantidade do caso %s: %r", cliente_caso_id, exc)
        return None
    if not total:
        return None
    return {
        "texto": f"{total} itens fora da conta aguardando normalização de quantidade"
        + (" nos produtos consultados." if ids else " no caso."),
        "itens_aguardando_quantidade": total,
        "produto_canonico_ids": sorted(ids),
    }


def _aviso_contagem(db: Session, cliente_caso_id: int) -> Optional[str]:
    """Aviso para consulta que leu contagem_itens: itens do caso sem linha de
    contagem (importados depois do último cálculo) não entram nos totais, e
    uma falha do último recálculo deixa a contagem defasada. Sinaliza também
    uTrib NULL de qualquer unidade, sem afirmar que ficou fora. None = nada a
    avisar."""
    sem_linha = (
        db.query(func.count(ItemNota.id))
        .join(Nota, Nota.id == ItemNota.nota_id)
        .outerjoin(ContagemItem, ContagemItem.item_nota_id == ItemNota.id)
        .filter(Nota.cliente_caso_id == cliente_caso_id, ContagemItem.item_nota_id.is_(None))
        .scalar()
    ) or 0
    mais_antigo = (
        db.query(func.min(ContagemItem.calculado_em))
        .filter(ContagemItem.cliente_caso_id == cliente_caso_id)
        .scalar()
    )
    sem_utrib = (
        db.query(func.count(ItemNota.id))
        .join(Nota, Nota.id == ItemNota.nota_id)
        .filter(Nota.cliente_caso_id == cliente_caso_id, ItemNota.unidade_trib.is_(None))
        .scalar()
    ) or 0
    falha = trava_contagem.ultima_falha(cliente_caso_id)
    partes: list[str] = []
    if sem_linha:
        partes.append(
            f"{sem_linha} item(ns) do caso ainda não entraram na contagem e ficam de fora dos totais "
            "que usam a contagem (importados depois do último cálculo, ou o caso ainda não foi calculado)"
            + (
                f"; cálculo mais antigo em {mais_antigo.strftime('%d/%m/%Y %H:%M')} UTC."
                if mais_antigo is not None
                else "."
            )
        )
    if sem_utrib:
        partes.append(
            f"{sem_utrib} item(ns) do caso, de qualquer unidade, estão com uTrib/qTrib vazios "
            "(notas importadas antes desses campos). Isso não quer dizer que estejam fora da conta: "
            "só os itens em caixa, pacote ou unidade sem peso na descrição ficam fora por isso, "
            "até os campos de auditoria serem reprocessados."
        )
    if falha:
        partes.append(
            f"O último recálculo da contagem falhou ({falha.get('texto')}, em {falha.get('em')}); "
            "os totais podem estar defasados."
        )
    return " ".join(partes) or None


def _avisos_de_grupo_parcial(
    sqls_finais: list[tuple[str, str]], grupos: list[list[int]], canonicos: list[dict]
) -> list[str]:
    """Um aviso por grupo parcialmente filtrado; o SQL permanece intacto."""
    nomes = {c["id"]: c["nome_canonico"] for c in canonicos}
    faltantes_por_grupo: dict[int, set[int]] = {}
    for _, sql in sqls_finais:
        ids = ids_de_canonico_filtrados(sql)
        if ids is None:
            continue
        for grupo in grupos:
            conjunto = set(grupo)
            if ids & conjunto and not conjunto <= ids:
                faltantes_por_grupo.setdefault(min(grupo), set()).update(conjunto - ids)
    return [
        f'O produto "{nomes[menor]}" pertence a um grupo de canônicos equivalentes; '
        f"os ids {', '.join(str(i) for i in sorted(faltantes))} do grupo não foram incluídos na consulta."
        for menor, faltantes in sorted(faltantes_por_grupo.items())
    ]


def _diagnostico_do_zero(db: Session, cliente_caso_id: int, ids: set[int]) -> Optional[str]:
    """Situações e defasagem dos produtos no caso, com duas consultas ORM."""
    ordenados = sorted(ids)
    try:
        linhas = (
            db.query(ContagemItem.situacao, ContagemItem.motivo_codigo, func.count(ContagemItem.item_nota_id))
            .filter(ContagemItem.cliente_caso_id == cliente_caso_id, ContagemItem.produto_canonico_id.in_(ordenados))
            .group_by(ContagemItem.situacao, ContagemItem.motivo_codigo)
            .all()
        )
        ligados, defasados = (
            db.query(
                func.count(ItemNota.id),
                func.sum(case((or_(
                    ContagemItem.item_nota_id.is_(None),
                    ContagemItem.produto_canonico_id.is_(None),
                    ContagemItem.produto_canonico_id.not_in(ordenados),
                ), 1), else_=0)),
            )
            .join(Nota, Nota.id == ItemNota.nota_id)
            .outerjoin(ContagemItem, ContagemItem.item_nota_id == ItemNota.id)
            .filter(Nota.cliente_caso_id == cliente_caso_id, ItemNota.produto_canonico_id.in_(ordenados))
            .one()
        )
    except SQLAlchemyError as exc:
        db.rollback()
        logger.warning("Consulta: falha no diagnóstico do zero do caso %s: %r", cliente_caso_id, exc)
        return None
    ligados, defasados = int(ligados or 0), int(defasados or 0)
    ids_texto = ", ".join(str(i) for i in ordenados)
    defasagem = (
        f"{defasados} item(ns) do caso estão ligados a esses produtos, mas não estão na contagem "
        "com esse produto: a contagem pode estar desatualizada; recalcule."
    ) if defasados else ""
    if not linhas:
        texto = defasagem if ligados else f"nenhum item do caso está ligado aos produtos (ids {ids_texto})."
        if not texto:
            return None
        return "Diagnóstico do zero: " + texto
    totais: dict[str, int] = {}
    fora = []
    for situacao, codigo, total in linhas:
        totais[situacao] = totais.get(situacao, 0) + int(total)
        if situacao == "fora":
            fora.append((codigo, int(total)))
    entrou = totais.get("entrou", 0)
    partes = [
        f"Diagnóstico do zero: os produtos (ids {ids_texto}) têm {entrou} item(ns) na conta do caso "
        f"(entrou {entrou}), então o zero vem dos demais filtros da pergunta."
        if entrou else f"Diagnóstico do zero: nenhum item dos produtos (ids {ids_texto}) entrou na conta;"
    ]
    if fora:
        rotulos = [
            f"{ROTULO_SEM_CODIGO if codigo is None else motivos.ROTULOS.get(codigo, codigo)} ({total})"
            for codigo, total in sorted(fora, key=lambda par: (-par[1], par[0] is None, par[0] or ""))
        ]
        partes.append(f"{totais['fora']} item(ns) desses produtos ficaram fora: {', '.join(rotulos)}.")
    for situacao in ("saiu", "devolucao_descontada"):
        if totais.get(situacao):
            partes.append(f"{_ROTULO_SITUACAO_NO_DIAGNOSTICO[situacao]}: {totais[situacao]} item(ns).")
    if defasagem:
        partes.append(defasagem)
    return " ".join(partes)


def _montar_avisos(
    db: Session,
    cliente_caso_id: int,
    sqls_finais: list[tuple[str, str]],
    resultados: list[ResultadoSql],
    canonicos: list[dict],
    diagnosticar_zero: bool = True,
) -> Optional[str]:
    partes = _avisos_de_grupo_parcial(sqls_finais, agrupar_canonicos(canonicos), canonicos)
    if diagnosticar_zero and resposta_zerada(resultados):
        ids = set().union(*(ids_de_canonico_filtrados(sql) or frozenset() for _, sql in sqls_finais))
        if 0 < len(ids) <= MAX_IDS_DIAGNOSTICO:
            diagnostico = _diagnostico_do_zero(db, cliente_caso_id, ids)
            if diagnostico:
                partes.append(diagnostico)
    if _usa_contagem_itens(sqls_finais):
        aviso = _aviso_contagem(db, cliente_caso_id)
        if aviso:
            partes.append(aviso)
    return " ".join(partes) or None


def _canonicos_para_o_modelo(
    pergunta: str, canonicos: list[ProdutoCanonico], canonicos_existentes: list[dict]
) -> tuple[list[dict], bool]:
    """
    Catálogo que vai ao modelo e se ele foi filtrado. Até LIMIAR_FILTRO_CONSULTA
    canônicos, vai tudo. Acima, vão os TOP_K_CONSULTA mais próximos da pergunta
    por embedding, o GRUPO inteiro de cada selecionado (para o modelo poder
    filtrar todos os ids do grupo) e TODO canônico sem embedding do modelo
    atual (não dá para medir a semelhança dele, então nunca é descartado). Só o
    que vai ao modelo é filtrado: `canonicos_existentes` continua inteiro para
    os avisos e validações do backend. Sem embedding utilizável, ou com falha
    ou timeout do embedding da pergunta, vai o catálogo completo (fail-open,
    com aviso no log).
    """
    if len(canonicos_existentes) <= LIMIAR_FILTRO_CONSULTA:
        return canonicos_existentes, False
    embeddings = {
        c.id: c.embedding
        for c in canonicos
        if c.embedding and c.embedding_modelo == settings.gemini_embedding_model
    }
    if not embeddings:
        logger.warning(
            "Consulta: %d canônicos mas nenhum com embedding do modelo atual "
            "(rodar backfill_embeddings); catálogo completo enviado ao modelo.",
            len(canonicos_existentes),
        )
        return canonicos_existentes, False
    try:
        vetor = gerar_embedding_pergunta(pergunta)
        ids = selecionar_candidatos_similares(
            ["pergunta"], {"pergunta": vetor}, embeddings, top_k=TOP_K_CONSULTA, max_total=TOP_K_CONSULTA
        )
    except Exception as exc:  # noqa: BLE001 -- o pré-filtro nunca pode derrubar a consulta
        logger.warning("Consulta: falha no embedding da pergunta (%r); catálogo completo enviado.", exc)
        return canonicos_existentes, False
    if not ids:
        return canonicos_existentes, False
    selecionados = set(ids)
    for grupo in agrupar_canonicos(canonicos_existentes):
        if selecionados.intersection(grupo):
            selecionados.update(grupo)
    sem_embedding = {c["id"] for c in canonicos_existentes if c["id"] not in embeddings}
    logger.info(
        "Consulta: catálogo filtrado; %d canônicos sem embedding do modelo atual entram sempre.",
        len(sem_embedding),
    )
    selecionados |= sem_embedding
    return [c for c in canonicos_existentes if c["id"] in selecionados], True


@router.post(
    "",
    dependencies=[
        Depends(limite_taxa.consulta_por_minuto),
        Depends(limite_taxa.consulta_por_dia),
    ],
)
def consultar(
    pergunta: str = Body(..., embed=True, min_length=1, max_length=TAMANHO_MAXIMO_PERGUNTA),
    cliente_caso_id: int = Body(..., embed=True),
    canceladas: EscolhaCanceladas = Body("excluir", embed=True),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Traduz `pergunta` (linguagem natural) em um plano de até MAX_CONSULTAS
    SQLs somente leitura via IA (RF-005/RF-006), valida cada um contra a
    whitelist de tabelas/colunas (RNF-003) e executa escopado por
    cliente_caso_id. `canceladas` é a opção marcada na tela (padrão: excluir).
    Quando a pergunta é objetiva, a IA também devolve um
    modelo de frase-resposta com marcadores; quem decide o valor que
    preenche cada marcador -- a partir do resultado já validado e executado
    -- é app/core/resposta_consulta.py, nunca a IA diretamente. Toda
    consulta -- bloqueada, com erro de execução, ou bem-sucedida -- fica
    registrada em log_auditoria (RF-010), com todos os SQLs (e o modelo de
    resposta, quando houver) juntos no mesmo campo `sql_gerado` já existente.
    """
    db: Session = SessionLocal()
    try:
        canonicos = (
            db.query(ProdutoCanonico)
            .filter(ProdutoCanonico.cliente_caso_id == cliente_caso_id)
            .order_by(ProdutoCanonico.id)  # ordem estável: o bloco do prompt é cacheável
            .all()
        )
        canonicos_existentes = [
            {"id": c.id, "nome_canonico": c.nome_canonico, "categoria": c.categoria, "marca": c.marca}
            for c in canonicos
        ]

        canonicos_do_modelo, filtrado = _canonicos_para_o_modelo(
            pergunta, canonicos, canonicos_existentes
        )
        if filtrado:
            # Catálogo filtrado muda a cada pergunta: cachear só escreveria.
            plano = gerar_plano_consulta(
                pergunta,
                canonicos_do_modelo,
                canceladas,
                cachear_catalogo=False,
                total_catalogo=len(canonicos_existentes),
            )
        else:
            plano = gerar_plano_consulta(pergunta, canonicos_do_modelo, canceladas)

        def _bloquear(
            motivo: str, sqls: list[tuple[str, str]], complemento: Optional[str] = None
        ) -> NoReturn:
            texto = f"Consulta bloqueada: {motivo}" + (f" {complemento}" if complemento else "")
            db.add(
                LogAuditoria(
                    usuario_id=usuario.id,
                    acao="consulta_ia",
                    pergunta_usuario=pergunta,
                    sql_gerado=_juntar_sqls(sqls, plano.resposta_modelo, escolha_canceladas=canceladas),
                    resultado_resumo=texto,
                )
            )
            db.commit()
            raise HTTPException(status_code=422, detail=texto)

        sqls_brutos = [(c.finalidade, c.sql) for c in plano.consultas]

        if not (1 <= len(plano.consultas) <= MAX_CONSULTAS):
            _bloquear(
                f"plano com {len(plano.consultas)} consulta(s), esperado entre 1 e {MAX_CONSULTAS}.",
                sqls_brutos,
            )

        finalidades = [c.finalidade for c in plano.consultas]
        if any(f not in FINALIDADES_VALIDAS for f in finalidades):
            _bloquear(f"finalidade de consulta desconhecida em {finalidades}.", sqls_brutos)
        if finalidades.count("fontes") > 1 or finalidades.count("listagem") > 1:
            _bloquear("plano com mais de uma consulta de fontes/listagem.", sqls_brutos)
        if "listagem" in finalidades and any(f in ("resposta", "fontes") for f in finalidades):
            _bloquear("plano mistura finalidade 'listagem' com 'resposta'/'fontes'.", sqls_brutos)

        tem_resposta = "resposta" in finalidades
        if tem_resposta and finalidades.count("fontes") != 1:
            _bloquear(
                "consulta de finalidade 'resposta' precisa vir acompanhada de "
                "exatamente uma consulta 'fontes'.",
                sqls_brutos,
            )
        if tem_resposta and not plano.resposta_modelo:
            _bloquear(
                "plano tem consulta de finalidade 'resposta' mas nenhum modelo de frase-resposta.",
                sqls_brutos,
            )
        if plano.resposta_modelo and not tem_resposta:
            _bloquear(
                "plano tem modelo de frase-resposta mas nenhuma consulta de finalidade 'resposta'.",
                sqls_brutos,
            )

        sqls_finais: list[tuple[str, str]] = []
        try:
            for consulta in plano.consultas:
                sql_final = validar_e_finalizar_sql(consulta.sql, canceladas)
                validar_regras_contagem(sql_final)
                sqls_finais.append((consulta.finalidade, sql_final))
        except (SqlInseguro, RegraConsultaViolada) as erro:
            _bloquear(
                str(erro), sqls_brutos,
                complemento_de_bloqueio_por_canceladas(pergunta, canceladas, canonicos_existentes),
            )

        # O SQL gerado roda numa conexão própria (usuário só-SELECT em
        # produção -- ver app/core/database.py::SessionConsulta); canônicos e
        # LogAuditoria continuam na conexão principal.
        db_consulta: Session = SessionConsulta()
        try:
            resultados_por_indice: list[ResultadoSql] = []
            consultas_executadas = []
            for finalidade, sql_final in sqls_finais:
                resultado = db_consulta.execute(
                    text(sql_final), {"cliente_caso_id": cliente_caso_id}
                )
                colunas = list(resultado.keys())
                linhas = [list(linha) for linha in resultado.fetchall()]
                resultados_por_indice.append(
                    ResultadoSql(finalidade=finalidade, colunas=colunas, linhas=linhas, sql=sql_final)
                )
                limite = _limite_da_consulta(sql_final)
                truncado = limite is not None and len(linhas) >= limite
                consultas_executadas.append(
                    {
                        "finalidade": finalidade,
                        "sql": sql_final,
                        "colunas": colunas,
                        "linhas": linhas,
                        "total_linhas": len(linhas),
                        "truncado": truncado,
                    }
                )
        except SQLAlchemyError as erro:
            db_consulta.rollback()
            db.add(
                LogAuditoria(
                    usuario_id=usuario.id,
                    acao="consulta_ia",
                    pergunta_usuario=pergunta,
                    sql_gerado=_juntar_sqls(sqls_finais, plano.resposta_modelo, escolha_canceladas=canceladas),
                    resultado_resumo=f"Erro ao executar consulta gerada: {type(erro).__name__}.",
                )
            )
            db.commit()
            raise HTTPException(
                status_code=502,
                detail="Não foi possível executar a consulta gerada. Tente reformular a pergunta.",
            ) from erro
        finally:
            db_consulta.close()

        usa_contagem = _usa_contagem_itens(sqls_finais)
        motivos_sem_prova = list(dict.fromkeys(
            motivo for motivo in (motivo_sem_prova_da_situacao(sql) for _, sql in sqls_finais) if motivo is not None
        ))
        contagem_fora_da_opcao = canceladas != "excluir" and usa_contagem
        canceladas_conferida = bool(sqls_finais) and not motivos_sem_prova and not contagem_fora_da_opcao
        ha_contagem_sem_notas = any(contagem_sem_notas(sql) for _, sql in sqls_finais)
        so_catalogo = bool(sqls_finais) and all(le_so_catalogo(sql) for _, sql in sqls_finais)

        resposta_texto = None
        motivo_resposta_nula = None
        if plano.resposta_modelo:
            try:
                texto = montar_resposta(
                    plano.resposta_modelo,
                    resultados_por_indice,
                    pergunta,
                    canonicos_existentes,
                    truncado=[c["truncado"] for c in consultas_executadas],
                )
                verificar_texto_sobre_canceladas(texto, canonicos_existentes)
                if canceladas_conferida:
                    texto = acrescentar_observacao_de_canceladas(texto, canceladas)
                resposta_texto = texto
            except Exception as erro:
                # RespostaInvalida é o caminho esperado; qualquer outro bug de
                # formatação também degrada para "sem resposta" -- nunca
                # derruba a consulta inteira por causa da frase.
                motivo_resposta_nula = str(erro)

        aviso_canceladas = avisos_de_canceladas(
            pergunta,
            canceladas,
            canonicos_existentes,
            conferida=canceladas_conferida,
            usa_contagem=usa_contagem,
            contagem_sem_notas=ha_contagem_sem_notas,
            motivos=motivos_sem_prova,
            so_catalogo=so_catalogo,
        )

        # A tabela principal exibida é a de fontes/listagem; se só houver
        # consulta "resposta" (sem fontes/listagem), cai na primeira -- não
        # deveria acontecer, a validação estrutural acima já exige o par.
        indice_principal = next(
            (i for i, f in enumerate(finalidades) if f in ("fontes", "listagem")), 0
        )
        principal = consultas_executadas[indice_principal]

        resumo = (
            f'Resposta: "{resposta_texto}"'
            if resposta_texto
            else f"Resposta não montada: {motivo_resposta_nula}"
            if motivo_resposta_nula
            else "Sem modelo de resposta (consulta de listagem)"
        )
        resumo += f" | {len(sqls_finais)} consulta(s), {principal['total_linhas']} linha(s) nas fontes"
        if principal["truncado"]:
            resumo += " (fontes truncadas pelo LIMIT -- pode haver mais linhas)"
        resumo += f" | canceladas: {canceladas}, " + (
            "conferida" if canceladas_conferida else "não conferida: " + ", ".join(
                motivos_sem_prova + (["contagem_fora_da_opcao"] if contagem_fora_da_opcao else [])
            )
        )
        if aviso_canceladas:
            resumo += f" | aviso de canceladas: {aviso_canceladas}"

        db.add(
            LogAuditoria(
                usuario_id=usuario.id,
                acao="consulta_ia",
                pergunta_usuario=pergunta,
                sql_gerado=_juntar_sqls(sqls_finais, plano.resposta_modelo, escolha_canceladas=canceladas),
                resultado_resumo=resumo,
            )
        )
        db.commit()

        # Unidades da consulta de resposta (ou da principal, quando o plano é
        # só listagem): o front mostra junto do número.
        resultado_unidades = next(
            (r for r in resultados_por_indice if r.finalidade == "resposta"),
            resultados_por_indice[indice_principal],
        )

        aviso_contagem = _montar_avisos(
            db, cliente_caso_id, sqls_finais, resultados_por_indice, canonicos_existentes,
            diagnosticar_zero=canceladas != "somente",
        )

        aviso_quantidade = _aviso_quantidade(db, cliente_caso_id, sqls_finais, canonicos_existentes)

        return {
            "pergunta": pergunta,
            "resposta": resposta_texto,
            "resposta_pretendida": bool(plano.resposta_modelo),
            "sql_gerado": _juntar_sqls(sqls_finais, plano.resposta_modelo, escolha_canceladas=canceladas),
            "consultas": consultas_executadas,
            "colunas": principal["colunas"],
            "linhas": principal["linhas"],
            "total_linhas": principal["total_linhas"],
            "fontes_truncadas": principal["truncado"],
            "unidades": unidades_do_resultado(resultado_unidades),
            "aviso_contagem": aviso_contagem,
            "aviso_quantidade": aviso_quantidade,
            "canceladas": canceladas,
            "canceladas_conferida": canceladas_conferida,
            "aviso_canceladas": aviso_canceladas,
            "aviso_catalogo": (
                f"Catálogo reduzido a {len(canonicos_do_modelo)} de {len(canonicos_existentes)} "
                "produtos por semelhança com a pergunta; em totais amplos, confira o resultado."
                if filtrado
                else None
            ),
        }
    finally:
        db.close()
