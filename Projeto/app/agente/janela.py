"""Marca da janela de espera de cada caso, no Redis."""


def registrar(cliente_caso_id: int) -> str:
    """Grava uma marca nova para o caso e a devolve."""
    raise NotImplementedError("Frente 1")


def marca_atual(cliente_caso_id: int) -> str | None:
    raise NotImplementedError("Frente 1")
