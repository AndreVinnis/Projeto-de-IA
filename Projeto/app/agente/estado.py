"""Estado do agente, reconstruído do banco e do Redis a cada evento."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.agente.config import Disparo, Modo


@dataclass(frozen=True)
class RegraVocab:
    id: int
    termo_origem: str
    termo_destino: str


@dataclass(frozen=True)
class CicloAtual:
    id: int
    task_id: str | None
    iniciado_em: datetime


@dataclass(frozen=True)
class EstadoAgente:
    cliente_caso_id: int
    modo: Modo
    disparo: Disparo
    janela_segundos: int
    marca_janela: str | None = None
    uploads_em_andamento: bool = False
    normalizacao_em_andamento: bool = False
    ciclo_atual: CicloAtual | None = None
    vocabulario_ativo: tuple[RegraVocab, ...] = ()
    # Pares (origem, destino) já ativos, propostos ou rejeitados no caso.
    pares_conhecidos: frozenset[tuple[str, str]] = frozenset()


def carregar_estado(db: Session, cliente_caso_id: int) -> EstadoAgente:
    raise NotImplementedError("Frente 1")
