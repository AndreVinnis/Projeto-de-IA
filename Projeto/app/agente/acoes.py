"""O que o agente decide fazer. Quem executa é `atuadores`."""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Esperar:
    cliente_caso_id: int
    segundos: int
    marca: str


@dataclass(frozen=True)
class FecharLote:
    cliente_caso_id: int
    marca: str  # a que expirou: é com ela que se reagenda se a trava estiver ocupada


@dataclass(frozen=True)
class SugerirPorRegra:
    item_ids: tuple[int, ...]
    canonico_id: int
    confianca: Decimal
    classe: str
    motivo: str
    regras_aplicadas: tuple[int, ...] = ()
    ciclo_id: int | None = None  # o atuador não recebe estado: vai na ação


@dataclass(frozen=True)
class EnviarIA:
    itens_por_chave: Mapping[str, tuple[int, ...]]


@dataclass(frozen=True)
class ProporRegra:
    cliente_caso_id: int
    termo_origem: str
    termo_destino: str
    sugestao_origem_id: int


@dataclass(frozen=True)
class AtivarRegra:
    regra_id: int
    usuario_id: int


@dataclass(frozen=True)
class RejeitarRegra:
    regra_id: int
    usuario_id: int
    motivo: str


@dataclass(frozen=True)
class DesativarRegra:
    regra_id: int
    usuario_id: int


@dataclass(frozen=True)
class Registrar:
    cliente_caso_id: int
    evento: str
    dados: Mapping[str, object]


Acao = (
    Esperar
    | FecharLote
    | SugerirPorRegra
    | EnviarIA
    | ProporRegra
    | AtivarRegra
    | RejeitarRegra
    | DesativarRegra
    | Registrar
)
