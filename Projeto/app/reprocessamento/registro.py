"""
Registro dos reprocessamentos de dados que o sistema aplica sozinho, uma vez,
depois de um deploy (app/workers/tasks.py::agendar_reprocessamentos_pendentes).

Convenção: um PR que muda o parser ou os campos lidos do XML acrescenta uma
entrada NOVA aqui. O nome é único e nunca reutilizado: é ele que diz se o
reprocessamento já foi feito (execução `concluido` com escopo `todos`).
"""

from dataclasses import dataclass
from typing import Callable

# Quantos problemas por lista entram no resumo gravado (o resto vira contagem).
MAX_PROBLEMAS_NO_RESUMO = 50


@dataclass(frozen=True)
class Reprocessamento:
    descricao: str
    # (cliente_caso_id | None, renovar) -> resumo serializável em JSON.
    # `renovar` é chamado a cada lote e levanta se a trava foi perdida.
    executar: Callable[[int | None, Callable[[], None]], dict]


def _resumir_problemas(problemas: list) -> list:
    return [list(p) for p in problemas[:MAX_PROBLEMAS_NO_RESUMO]]


def _campos_auditoria(cliente_caso_id: int | None, renovar: Callable[[], None]) -> dict:
    # Import tardio: o script puxa SessionLocal e, na execução, o Celery.
    from app.scripts.reprocessar_campos_auditoria import reprocessar_campos_auditoria

    r = reprocessar_campos_auditoria(cliente_caso_id, recalcular=True, ao_progredir=renovar)
    return {
        "notas_processadas": r["processadas"],
        "notas_com_problema": len(r["problemas"]),
        "problemas": _resumir_problemas(r["problemas"]),
        "eventos_atualizados": r["eventos_atualizados"],
        "eventos_duplicados": len(r["eventos_duplicados"]),
        "eventos_documento_atualizados": r["eventos_documento_atualizados"],
        "cancelamentos_retroativos": r["cancelamentos_retroativos"],
        "casos_recalculados": len(r["casos_recalculados"]),
    }


def _recontagem_normalizacao_quantidade(cliente_caso_id: int | None, renovar: Callable[[], None]) -> dict:
    """Só enfileira o recálculo da contagem (todos os casos, ou o caso do
    escopo), sem reler XML: os códigos novos da fila de normalização de
    quantidade (quantidade_com_sugestao etc.) passam a aparecer depois do deploy."""
    # Import tardio: app.workers.tasks importa este módulo.
    from app.workers import tasks
    from app.models.models import ClienteCaso

    db = tasks.SessionLocal()
    try:
        query = db.query(ClienteCaso.id)
        if cliente_caso_id is not None:
            query = query.filter(ClienteCaso.id == cliente_caso_id)
        casos = [caso_id for (caso_id,) in query.order_by(ClienteCaso.id).all()]
    finally:
        db.close()

    enfileirados: list[int] = []
    falhas: list[int] = []
    for caso_id in casos:
        renovar()
        try:
            tasks.recalcular_contagem_caso.delay(caso_id)
            enfileirados.append(caso_id)
        except Exception:  # noqa: BLE001 -- segue com os demais casos e falha no fim
            falhas.append(caso_id)
    if falhas:
        raise RuntimeError(
            f"não foi possível enfileirar o recálculo de {len(falhas)} caso(s): {falhas[:MAX_PROBLEMAS_NO_RESUMO]}"
        )
    return {
        "notas_processadas": 0,
        "notas_com_problema": 0,
        "casos_recalculados": len(enfileirados),
    }


REPROCESSAMENTOS: dict[str, Reprocessamento] = {
    "2026-10-campos-auditoria": Reprocessamento(
        descricao="Relê os XMLs e preenche os campos de auditoria",
        executar=_campos_auditoria,
    ),
    "recontagem_normalizacao_quantidade_2026_11": Reprocessamento(
        descricao="Recalcula a contagem de todos os casos (normalização de quantidade por regras)",
        executar=_recontagem_normalizacao_quantidade,
    ),
}
