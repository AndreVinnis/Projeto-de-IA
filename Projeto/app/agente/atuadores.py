"""Único lugar do agente que escreve."""

from collections.abc import Sequence
from uuid import uuid4

from sqlalchemy.orm import Session

from app.agente import config, janela
from app.agente.acoes import Acao, Esperar, FecharLote
from app.core import trava_normalizacao


def executar(db: Session, acoes: Sequence[Acao]) -> None:
    """Não faz commit. O que vai para o Celery é enfileirado depois do commit
    de quem chama."""
    for acao in acoes:
        if isinstance(acao, Esperar):
            from app.workers.tasks import agente_janela_expirou

            agente_janela_expirou.apply_async(
                args=[acao.cliente_caso_id, acao.marca],
                countdown=acao.segundos,
            )
        elif isinstance(acao, FecharLote):
            from app.workers.tasks import agente_janela_expirou, normalizar_produtos_pendentes

            task_id = uuid4().hex
            if not trava_normalizacao.adquirir(acao.cliente_caso_id, task_id):
                marca = janela.marca_atual(acao.cliente_caso_id)
                if marca is None:
                    raise RuntimeError("Não há janela ativa para reagendar o fechamento do lote.")
                agente_janela_expirou.apply_async(
                    args=[acao.cliente_caso_id, marca],
                    countdown=config.janela_segundos(),
                )
                continue
            try:
                normalizar_produtos_pendentes.apply_async(
                    args=[acao.cliente_caso_id],
                    kwargs={"disparo": "automatico"},
                    task_id=task_id,
                )
            except Exception:
                trava_normalizacao.liberar(acao.cliente_caso_id, task_id)
                raise
        else:
            raise NotImplementedError(f"Atuador não implementado para {type(acao).__name__}.")
