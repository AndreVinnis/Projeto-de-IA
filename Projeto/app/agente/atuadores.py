"""Único lugar do agente que escreve."""

from collections.abc import Sequence

from sqlalchemy.orm import Session

from app.agente.acoes import Acao


def executar(db: Session, acoes: Sequence[Acao]) -> None:
    """Não faz commit. O que vai para o Celery é enfileirado depois do commit
    de quem chama."""
    raise NotImplementedError("Frente 1")
