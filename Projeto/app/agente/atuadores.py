"""Único lugar do agente que escreve."""

import json
from collections.abc import Sequence
from datetime import datetime
from uuid import uuid4

from sqlalchemy.orm import Session

from app.agente import config
from app.agente.acoes import (
    Acao, AtivarRegra, DesativarRegra, Esperar, FecharLote, ProporRegra,
    RejeitarRegra, SugerirPorRegra,
)
from app.agente.aprendizagem import TERMOS_DE_MARCA, RegraCandidata, motivo_de_recusa
from app.agente.previa import calcular_previa_regra, serializar
from app.core import trava_normalizacao
from app.models.models import (
    ClienteCaso, LogAuditoria, RegraVocabulario, StatusRevisao, SugestaoNormalizacao,
)


class RegraRecusada(Exception):
    """Falha de estado/regra que uma rota pode devolver sem quebrar o lote."""

    def __init__(self, mensagem: str, dados: dict | None = None, status_code: int = 409):
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.dados = dados or {}
        self.status_code = status_code


def travar_caso(db: Session, cliente_caso_id: int) -> ClienteCaso:
    caso = db.query(ClienteCaso).filter(ClienteCaso.id == cliente_caso_id).with_for_update().one_or_none()
    if caso is None:
        raise RegraRecusada("Caso não encontrado.", status_code=404)
    return caso


def regra_travada(db: Session, regra_id: int) -> RegraVocabulario:
    referencia = db.query(RegraVocabulario.id, RegraVocabulario.cliente_caso_id).filter(
        RegraVocabulario.id == regra_id
    ).one_or_none()
    if referencia is None:
        raise RegraRecusada("Regra de vocabulário não encontrada.", status_code=404)
    travar_caso(db, referencia.cliente_caso_id)
    regra = db.query(RegraVocabulario).filter(
        RegraVocabulario.id == regra_id,
        RegraVocabulario.cliente_caso_id == referencia.cliente_caso_id,
    ).with_for_update().one_or_none()
    if regra is None:
        raise RegraRecusada("Regra de vocabulário não encontrada.", status_code=404)
    return regra


def _logar(db: Session, regra: RegraVocabulario, usuario_id: int, acao: str, dados: dict | None = None) -> None:
    db.add(LogAuditoria(
        usuario_id=usuario_id,
        acao=acao,
        resultado_resumo=json.dumps(
            {"regra_id": regra.id, "cliente_caso_id": regra.cliente_caso_id, **(dados or {})},
            ensure_ascii=False,
            default=str,
        ),
    ))


def _propor_regra(db: Session, acao: ProporRegra) -> None:
    travar_caso(db, acao.cliente_caso_id)
    de, para = acao.termo_origem, acao.termo_destino
    if motivo := motivo_de_recusa(de, para, TERMOS_DE_MARCA):
        raise RegraRecusada(motivo)
    existe = db.query(RegraVocabulario.id).filter(
        RegraVocabulario.cliente_caso_id == acao.cliente_caso_id,
        RegraVocabulario.termo_origem == de,
        RegraVocabulario.termo_destino == para,
        RegraVocabulario.status.in_(("proposta", "ativa", "rejeitada")),
    ).with_for_update().first()
    if existe:
        return
    db.add(RegraVocabulario(
        cliente_caso_id=acao.cliente_caso_id,
        termo_origem=de,
        termo_destino=para,
        status="proposta",
        sugestao_origem_id=acao.sugestao_origem_id,
        criado_por_usuario_id=None,
    ))
    db.flush()


def criar_regra_manual(
    db: Session,
    cliente_caso_id: int,
    termo_origem: str,
    termo_destino: str,
    usuario_id: int,
    substitui_regra_id: int | None = None,
) -> RegraVocabulario:
    travar_caso(db, cliente_caso_id)
    de, para = termo_origem, termo_destino
    if motivo := motivo_de_recusa(de, para, TERMOS_DE_MARCA):
        raise RegraRecusada(motivo, status_code=422)
    if db.query(RegraVocabulario.id).filter(
        RegraVocabulario.cliente_caso_id == cliente_caso_id,
        RegraVocabulario.termo_origem == de,
        RegraVocabulario.termo_destino == para,
        RegraVocabulario.status.in_(("proposta", "ativa")),
    ).with_for_update().first():
        raise RegraRecusada("Este par já está proposto ou ativo.")
    # A ativação só troca regra ativa do mesmo caso e da mesma origem: fora
    # disso a proposta nunca poderia ser ativada.
    if substitui_regra_id is not None and db.query(RegraVocabulario.id).filter(
        RegraVocabulario.id == substitui_regra_id,
        RegraVocabulario.cliente_caso_id == cliente_caso_id,
        RegraVocabulario.termo_origem == de,
        RegraVocabulario.status == "ativa",
    ).with_for_update().first() is None:
        raise RegraRecusada(
            "A regra a substituir precisa estar ativa neste caso, com o mesmo termo de origem.",
            status_code=422,
        )
    regra = RegraVocabulario(
        cliente_caso_id=cliente_caso_id,
        termo_origem=de,
        termo_destino=para,
        status="proposta",
        criado_por_usuario_id=usuario_id,
        substitui_regra_id=substitui_regra_id,
    )
    db.add(regra)
    db.flush()
    return regra


def gravar_previa(db: Session, regra: RegraVocabulario) -> dict:
    if regra.status != "proposta":
        raise RegraRecusada("A prévia só pode ser calculada para uma regra proposta.")
    previa = serializar(calcular_previa_regra(
        db, regra.cliente_caso_id, RegraCandidata(regra.termo_origem, regra.termo_destino),
    ))
    regra.previa = json.dumps(previa, ensure_ascii=False)
    db.flush()
    return previa


def _ativar_regra(db: Session, acao: AtivarRegra) -> None:
    regra = regra_travada(db, acao.regra_id)
    if regra.status != "proposta":
        raise RegraRecusada("Somente uma regra proposta pode ser ativada.")
    previa = serializar(calcular_previa_regra(
        db, regra.cliente_caso_id, RegraCandidata(regra.termo_origem, regra.termo_destino),
    ))
    if previa["conflitos"]:
        raise RegraRecusada("A prévia encontrou conflito com itens já vinculados.", {"previa": previa})
    ativas = db.query(RegraVocabulario).filter(
        RegraVocabulario.cliente_caso_id == regra.cliente_caso_id,
        RegraVocabulario.termo_origem == regra.termo_origem,
        RegraVocabulario.status == "ativa",
    ).with_for_update().all()
    substituida = None
    if regra.substitui_regra_id is not None:
        substituida = next((r for r in ativas if r.id == regra.substitui_regra_id), None)
        if substituida is None:
            raise RegraRecusada("A regra indicada para substituição não está ativa.")
    if any(r.id != (substituida.id if substituida else None) for r in ativas):
        raise RegraRecusada("Já existe outra regra ativa com este termo de origem.")
    agora = datetime.utcnow()
    regra.status = "ativa"
    regra.previa = json.dumps(previa, ensure_ascii=False)
    regra.revisado_por_usuario_id = acao.usuario_id
    regra.revisado_em = agora
    if substituida is not None:
        substituida.status = "desativada"
        substituida.revisado_por_usuario_id = acao.usuario_id
        substituida.revisado_em = agora
        _logar(db, substituida, acao.usuario_id, "regra_vocabulario_desativada", {"substituida_por": regra.id})
    _logar(db, regra, acao.usuario_id, "regra_vocabulario_ativada", {"previa": previa})
    db.flush()


def _rejeitar_regra(db: Session, acao: RejeitarRegra) -> None:
    regra = regra_travada(db, acao.regra_id)
    if regra.status != "proposta":
        raise RegraRecusada("Somente uma regra proposta pode ser rejeitada.")
    motivo = (acao.motivo or "").strip()
    if not 1 <= len(motivo) <= 500:
        raise RegraRecusada("O motivo deve ter de 1 a 500 caracteres.", status_code=422)
    regra.status = "rejeitada"
    regra.motivo_rejeicao = motivo
    regra.revisado_por_usuario_id = acao.usuario_id
    regra.revisado_em = datetime.utcnow()
    _logar(db, regra, acao.usuario_id, "regra_vocabulario_rejeitada", {"motivo": motivo})
    db.flush()


def _desativar_regra(db: Session, acao: DesativarRegra) -> None:
    regra = regra_travada(db, acao.regra_id)
    if regra.status != "ativa":
        raise RegraRecusada("Somente uma regra ativa pode ser desativada.")
    regra.status = "desativada"
    regra.revisado_por_usuario_id = acao.usuario_id
    regra.revisado_em = datetime.utcnow()
    _logar(db, regra, acao.usuario_id, "regra_vocabulario_desativada")
    db.flush()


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
        if isinstance(acao, ProporRegra):
            _propor_regra(db, acao)
        elif isinstance(acao, AtivarRegra):
            _ativar_regra(db, acao)
        elif isinstance(acao, RejeitarRegra):
            _rejeitar_regra(db, acao)
        elif isinstance(acao, DesativarRegra):
            _desativar_regra(db, acao)
        elif isinstance(acao, SugerirPorRegra):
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
