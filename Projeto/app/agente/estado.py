"""Estado do agente, reconstruído do banco e do Redis a cada evento."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from app.agente import config, janela
from app.agente.config import Disparo, Modo
from app.core import trava_normalizacao
from app.models.models import (
    ArquivoLote,
    CicloAgente,
    Lote,
    RegraVocabulario,
    StatusProcessamento,
)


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


def carregar_vocabulario_ativo(db: Session, cliente_caso_id: int) -> tuple[RegraVocab, ...]:
    """Só o vocabulário, sem o Redis que `carregar_estado` consulta."""
    linhas = (
        db.query(RegraVocabulario.id, RegraVocabulario.termo_origem, RegraVocabulario.termo_destino)
        .filter(
            RegraVocabulario.cliente_caso_id == cliente_caso_id,
            RegraVocabulario.status == "ativa",
        )
        .order_by(RegraVocabulario.id)
        .all()
    )
    return tuple(RegraVocab(*linha) for linha in linhas)


def carregar_estado(db: Session, cliente_caso_id: int) -> EstadoAgente:
    marca = janela.marca_atual(cliente_caso_id)
    task_id = trava_normalizacao.task_em_andamento(cliente_caso_id)
    limite = datetime.utcnow() - timedelta(hours=24)
    uploads_em_andamento = (
        db.query(ArquivoLote.id)
        .join(Lote, Lote.id == ArquivoLote.lote_id)
        .filter(
            Lote.cliente_caso_id == cliente_caso_id,
            Lote.criado_em >= limite,
            ArquivoLote.status.in_(
                (StatusProcessamento.PENDENTE, StatusProcessamento.PROCESSANDO)
            ),
        )
        .first()
        is not None
    )
    ciclo = None
    if task_id is not None:
        ciclo = (
            db.query(CicloAgente)
            .filter(
                CicloAgente.cliente_caso_id == cliente_caso_id,
                CicloAgente.status == "em_andamento",
                CicloAgente.task_id == task_id,
            )
            .order_by(CicloAgente.iniciado_em.desc(), CicloAgente.id.desc())
            .first()
        )
    regras = (
        db.query(RegraVocabulario)
        .filter(
            RegraVocabulario.cliente_caso_id == cliente_caso_id,
            RegraVocabulario.status.in_(("ativa", "proposta", "rejeitada")),
        )
        .all()
    )
    return EstadoAgente(
        cliente_caso_id=cliente_caso_id,
        modo=config.modo(),
        disparo=config.disparo(),
        janela_segundos=config.janela_segundos(),
        marca_janela=marca,
        uploads_em_andamento=uploads_em_andamento,
        normalizacao_em_andamento=task_id is not None,
        ciclo_atual=(
            CicloAtual(id=ciclo.id, task_id=ciclo.task_id, iniciado_em=ciclo.iniciado_em)
            if ciclo is not None
            else None
        ),
        vocabulario_ativo=tuple(
            RegraVocab(regra.id, regra.termo_origem, regra.termo_destino)
            for regra in regras
            if regra.status == "ativa"
        ),
        pares_conhecidos=frozenset(
            (regra.termo_origem, regra.termo_destino) for regra in regras
        ),
    )
