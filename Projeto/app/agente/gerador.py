"""Gerador de problemas: o que a regra não cobriu vai para a IA."""

from collections.abc import Mapping, Sequence

from app.agente.config import Modo
from app.agente.desempenho import DecisaoItem


def selecionar_para_ia(
    itens_por_chave: Mapping[str, Sequence[int]], decisoes: Mapping[int, DecisaoItem], modo: Modo
) -> dict[str, list[int]]:
    """Em `sombra` devolve tudo."""
    raise NotImplementedError("Frente 2")
