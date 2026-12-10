"""Crítico: congela a primeira revisão humana e mede o agente."""

import logging
from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.agente.config import disparo, modo
from app.core import trava_normalizacao
from app.models.models import (
    CicloAgente,
    ItemNota,
    Nota,
    RegraVocabulario,
    SugestaoNormalizacao,
)

logger = logging.getLogger(__name__)


def congelar_primeira_revisao(
    sugestao: SugestaoNormalizacao, canonico_id: int | None, quando: datetime
) -> None:
    if sugestao.primeira_revisao_em is not None:
        return
    sugestao.primeira_revisao_canonico_id = canonico_id
    sugestao.primeira_revisao_em = quando
    if canonico_id is None:
        sugestao.primeira_revisao_status = "rejeitada"
    elif canonico_id == sugestao.produto_canonico_sugerido_id:
        sugestao.primeira_revisao_status = "confirmada"
    else:
        sugestao.primeira_revisao_status = "corrigida"


def acertou(sugerido_id: int, primeira_canonico_id: int | None) -> bool:
    return sugerido_id == primeira_canonico_id


def status_dos_ciclos(cliente_caso_id: int, ciclos: list[CicloAgente]) -> list[str]:
    """Status de leitura de cada ciclo, sem gravar: `em_andamento` que não é
    dono da trava é um worker que morreu (`interrompida`)."""
    status = [ciclo.status for ciclo in ciclos]
    if "em_andamento" not in status:
        return status
    try:
        dono = trava_normalizacao.task_em_andamento(cliente_caso_id)
    except Exception:  # noqa: BLE001
        # Fail-open: sem Redis as métricas saem com o status gravado.
        logger.warning("Agente: trava indisponível nas métricas do caso %s", cliente_caso_id, exc_info=True)
        return status
    return [
        "interrompida" if ciclo.status == "em_andamento" and (dono is None or ciclo.task_id != dono)
        else ciclo.status
        for ciclo in ciclos
    ]


def metricas(db: Session, cliente_caso_id: int) -> dict:
    """Formato de `MetricasAgente` (web/src/api/tipos.ts)."""
    ciclos_recentes = (
        db.query(CicloAgente)
        .filter(CicloAgente.cliente_caso_id == cliente_caso_id)
        .order_by(CicloAgente.iniciado_em.desc(), CicloAgente.id.desc())
        .limit(100)
        .all()
    )
    ciclos_recentes.reverse()
    ciclos = []
    for ciclo, status in zip(ciclos_recentes, status_dos_ciclos(cliente_caso_id, ciclos_recentes)):
        ciclos.append(
            {
                "id": ciclo.id,
                "modo": ciclo.modo,
                "disparo": ciclo.disparo,
                "status": status,
                "iniciado_em": ciclo.iniciado_em,
                "encerrado_em": ciclo.encerrado_em,
                "chaves_pendentes": ciclo.chaves_pendentes,
                "itens_pendentes": ciclo.itens_pendentes,
                "resolvidas_sim_exato": ciclo.resolvidas_sim_exato,
                "resolvidas_vocabulario": ciclo.resolvidas_vocabulario,
                "sugestoes_regra": ciclo.sugestoes_regra,
                "enviadas_ia": ciclo.enviadas_ia,
                "sugestoes_ia": ciclo.sugestoes_ia,
                "chamadas_ia": ciclo.chamadas_ia,
                "tokens_entrada": ciclo.tokens_entrada,
                "tokens_saida": ciclo.tokens_saida,
                "tokens_cache_criacao": ciclo.tokens_cache_criacao,
                "tokens_cache_leitura": ciclo.tokens_cache_leitura,
            }
        )

    acerto = {
        origem: {"revisadas": 0, "acertos": 0}
        for origem in ("ia", "regra")
    }
    revisadas = (
        db.query(
            SugestaoNormalizacao.origem,
            SugestaoNormalizacao.produto_canonico_sugerido_id,
            SugestaoNormalizacao.primeira_revisao_canonico_id,
        )
        .join(ItemNota, ItemNota.id == SugestaoNormalizacao.item_nota_id)
        .join(Nota, Nota.id == ItemNota.nota_id)
        .filter(
            Nota.cliente_caso_id == cliente_caso_id,
            SugestaoNormalizacao.primeira_revisao_em.isnot(None),
        )
        .all()
    )
    for origem, sugerido_id, primeira_id in revisadas:
        if origem not in acerto:
            continue
        acerto[origem]["revisadas"] += 1
        acerto[origem]["acertos"] += acertou(sugerido_id, primeira_id)

    regras = {status: 0 for status in ("proposta", "ativa", "rejeitada", "desativada")}
    # A consulta agregada abaixo inclui estados com zero regras sem expor
    # termos ou outros dados do vocabulário.
    for status, total in (
        db.query(RegraVocabulario.status, func.count(RegraVocabulario.id))
        .filter(RegraVocabulario.cliente_caso_id == cliente_caso_id)
        .group_by(RegraVocabulario.status)
        .all()
    ):
        if status in regras:
            regras[status] = total

    return {
        "modo": modo(),
        "disparo": disparo(),
        "ciclos": ciclos,
        "acerto": acerto,
        "regras": regras,
    }
