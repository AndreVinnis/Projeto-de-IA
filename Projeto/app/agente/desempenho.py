"""Elemento de desempenho: regra ou IA, item a item. Puro, sem I/O."""

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.agente.estado import RegraVocab
from app.contagem.triagem_nucleo import ContextoTriagem, ItemTriagem


@dataclass(frozen=True)
class DecisaoItem:
    item_id: int
    classe: str
    canonico_id: int | None
    motivo: str
    confianca: Decimal | None
    resolvido_por: Literal["sim_exato", "vocabulario"] | None
    regras_aplicadas: tuple[int, ...]


def avaliar(
    itens: Sequence[ItemTriagem], contexto: ContextoTriagem, regras: Sequence[RegraVocab]
) -> dict[int, DecisaoItem]:
    raise NotImplementedError("Frente 2")
