"""Único lugar do agente que escreve."""

import json
from collections.abc import Sequence
from uuid import uuid4

from sqlalchemy.orm import Session

from app.agente import config
from app.agente.acoes import Acao, Esperar, FecharLote, SugerirPorRegra
from app.core import trava_normalizacao
from app.models.models import RegraVocabulario, StatusRevisao, SugestaoNormalizacao


def _sugerir_por_regra(db: Session, acao: SugerirPorRegra) -> None:
    """Sugestão PENDENTE: o vínculo do item é sempre da pessoa que revisa."""
    for item_id in acao.item_ids:
        db.add(
            SugestaoNormalizacao(
                item_nota_id=item_id,
                produto_canonico_sugerido_id=acao.canonico_id,
                confianca=acao.confianca,
                status=StatusRevisao.PENDENTE,
                origem="regra",
                classe_triagem=acao.classe,
                motivo_triagem=acao.motivo[:500],
                regras_aplicadas=json.dumps(list(acao.regras_aplicadas)) if acao.regras_aplicadas else None,
                ciclo_id=acao.ciclo_id,
            )
        )
    if acao.regras_aplicadas:
        db.query(RegraVocabulario).filter(RegraVocabulario.id.in_(acao.regras_aplicadas)).update(
            {RegraVocabulario.vezes_usada: RegraVocabulario.vezes_usada + len(acao.item_ids)},
            synchronize_session=False,
        )


def executar(db: Session, acoes: Sequence[Acao]) -> None:
    """Não faz commit. O que vai para o Celery é enfileirado depois do commit
    de quem chama."""
    for acao in acoes:
        if isinstance(acao, SugerirPorRegra):
            _sugerir_por_regra(db, acao)
        elif isinstance(acao, Esperar):
            from app.workers.tasks import agente_janela_expirou

            agente_janela_expirou.apply_async(
                args=[acao.cliente_caso_id, acao.marca],
                countdown=acao.segundos,
            )
        elif isinstance(acao, FecharLote):
            from app.workers.tasks import agente_janela_expirou, normalizar_produtos_pendentes

            task_id = uuid4().hex
            if not trava_normalizacao.adquirir(acao.cliente_caso_id, task_id):
                # Com a marca que expirou, e não a atual: se um envio novo já
                # abriu outra janela, esta task sai sem fazer nada.
                agente_janela_expirou.apply_async(
                    args=[acao.cliente_caso_id, acao.marca],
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
