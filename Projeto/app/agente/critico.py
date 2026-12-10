"""Crítico: congela a primeira revisão humana e mede o agente."""

from datetime import datetime

from sqlalchemy.orm import Session

from app.models.models import SugestaoNormalizacao


def congelar_primeira_revisao(
    sugestao: SugestaoNormalizacao, canonico_id: int | None, quando: datetime
) -> None:
    raise NotImplementedError("Frente 1")


def acertou(sugerido_id: int, primeira_canonico_id: int | None) -> bool:
    raise NotImplementedError("Frente 1")


def metricas(db: Session, cliente_caso_id: int) -> dict:
    """Formato de `MetricasAgente` (web/src/api/tipos.ts)."""
    raise NotImplementedError("Frente 1")
