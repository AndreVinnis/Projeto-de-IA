"""Aplicação do vocabulário ativo a uma descrição. Puro, sem I/O."""

from collections.abc import Sequence

from app.agente.estado import RegraVocab


def aplicar_vocabulario(descricao: str, regras: Sequence[RegraVocab]) -> tuple[str, tuple[int, ...]]:
    """Devolve a descrição reescrita (preservando o texto não substituído) e os
    ids das regras usadas."""
    raise NotImplementedError("Frente 2")
