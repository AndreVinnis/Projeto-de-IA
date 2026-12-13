"""Rotas administrativas para revisar o vocabulário aprendido pelo agente."""

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agente import atuadores
from app.agente.agente import AgenteNormalizacao
from app.agente.aprendizagem import TERMOS_DE_MARCA, motivo_de_recusa
from app.agente.estado import carregar_estado
from app.agente.percepcoes import DecisaoRegra
from app.agente.previa import desserializar
from app.contagem import triagem_nucleo as nucleo
from app.core.auth import requer_administrador, usuario_atual_ativo
from app.core.database import SessionLocal
from app.models.models import (
    ItemNota, ProdutoCanonico, RegraVocabulario, SugestaoNormalizacao, Usuario,
)

router = APIRouter()
_STATUS_VALIDOS = {"proposta", "ativa", "rejeitada", "desativada"}


class CriarRegra(BaseModel):
    cliente_caso_id: int = Field(gt=0)
    termo_origem: str = Field(min_length=1, max_length=500)
    termo_destino: str = Field(min_length=1, max_length=500)
    substitui_regra_id: int | None = Field(default=None, gt=0)


class MotivoRejeicao(BaseModel):
    motivo: str = Field(min_length=1, max_length=500)


def _serializar(regra: RegraVocabulario, descricao: str | None, nome: str | None) -> dict:
    return {
        "id": regra.id,
        "termo_origem": regra.termo_origem,
        "termo_destino": regra.termo_destino,
        "status": regra.status,
        "sugestao_origem_id": regra.sugestao_origem_id,
        "descricao_origem": descricao,
        "nome_canonico_origem": nome,
        "previa": desserializar(regra.previa),
        "motivo_rejeicao": regra.motivo_rejeicao,
        "substitui_regra_id": regra.substitui_regra_id,
        "vezes_usada": regra.vezes_usada,
        "revisado_em": regra.revisado_em,
        "criado_em": regra.criado_em,
    }


def _buscar_regra(db: Session, regra_id: int) -> RegraVocabulario:
    regra = db.get(RegraVocabulario, regra_id)
    if regra is None:
        raise HTTPException(status_code=404, detail="Regra de vocabulário não encontrada.")
    return regra


def _consulta_com_origem(db: Session):
    """Regra com a descrição e o canônico da sugestão que a originou."""
    return (
        db.query(RegraVocabulario, ItemNota.descricao_original, ProdutoCanonico.nome_canonico)
        .outerjoin(
            SugestaoNormalizacao,
            RegraVocabulario.sugestao_origem_id == SugestaoNormalizacao.id,
        )
        .outerjoin(ItemNota, ItemNota.id == SugestaoNormalizacao.item_nota_id)
        .outerjoin(
            ProdutoCanonico,
            ProdutoCanonico.id == SugestaoNormalizacao.produto_canonico_sugerido_id,
        )
    )


def _resposta(db: Session, regra_id: int) -> dict:
    return _serializar(*_consulta_com_origem(db).filter(RegraVocabulario.id == regra_id).one())


def _recusa(exc: atuadores.RegraRecusada) -> HTTPException:
    # Texto puro, como no resto da API; objeto só quando há a prévia junto.
    detalhe = {"mensagem": exc.mensagem, **exc.dados} if exc.dados else exc.mensagem
    return HTTPException(status_code=exc.status_code, detail=detalhe)


def _aplicar_decisao(
    db: Session,
    regra: RegraVocabulario,
    decisao: str,
    usuario_id: int,
    motivo: str | None = None,
) -> None:
    # A consulta que descobriu o caso cria um snapshot no MySQL. Renova-o antes
    # de o atuador adquirir as travas em ordem (caso, regra).
    caso_id, regra_id = regra.cliente_caso_id, regra.id
    db.rollback()
    estado = carregar_estado(db, caso_id)
    db.rollback()
    acoes = AgenteNormalizacao(estado).passo(
        DecisaoRegra(caso_id, regra_id, decisao, usuario_id, motivo)
    )
    try:
        # A trava do caso é a primeira leitura da transação: assim a prévia da
        # ativação vê o que outra ativação acabou de gravar.
        atuadores.travar_caso(db, caso_id)
        atuadores.executar(db, acoes)
        db.commit()
    except atuadores.RegraRecusada as exc:
        db.rollback()
        raise _recusa(exc) from exc


@router.get("/vocabulario")
def listar_vocabulario(
    cliente_caso_id: int = Query(..., gt=0),
    status: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    if status is not None and status not in _STATUS_VALIDOS:
        raise HTTPException(status_code=400, detail="Status de regra inválido.")
    db: Session = SessionLocal()
    try:
        consulta = _consulta_com_origem(db).filter(RegraVocabulario.cliente_caso_id == cliente_caso_id)
        if status is not None:
            consulta = consulta.filter(RegraVocabulario.status == status)
        total = consulta.count()
        linhas = (
            consulta.order_by(RegraVocabulario.criado_em.desc(), RegraVocabulario.id.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )
        return {
            "itens": [_serializar(regra, descricao, nome) for regra, descricao, nome in linhas],
            "total": total,
        }
    finally:
        db.close()


@router.post("/vocabulario", status_code=201)
def criar_vocabulario(
    entrada: CriarRegra,
    admin: Usuario = Depends(requer_administrador),
):
    de, para = nucleo.normalizar(entrada.termo_origem), nucleo.normalizar(entrada.termo_destino)
    motivo = motivo_de_recusa(de, para, TERMOS_DE_MARCA)
    if motivo is not None:
        raise HTTPException(status_code=422, detail=motivo)
    db: Session = SessionLocal()
    try:
        regra = atuadores.criar_regra_manual(
            db, entrada.cliente_caso_id, de, para, admin.id, entrada.substitui_regra_id
        )
        db.commit()
        return _resposta(db, regra.id)
    except atuadores.RegraRecusada as exc:
        db.rollback()
        raise _recusa(exc) from exc
    finally:
        db.close()


@router.post("/vocabulario/{regra_id}/previa")
def obter_previa(
    regra_id: int,
    admin: Usuario = Depends(requer_administrador),
):
    db: Session = SessionLocal()
    try:
        caso_id = _buscar_regra(db, regra_id).cliente_caso_id
        db.rollback()
        try:
            atuadores.travar_caso(db, caso_id)
            regra = atuadores.regra_travada(db, regra_id)
            previa = atuadores.gravar_previa(db, regra)
            db.commit()
            return previa
        except atuadores.RegraRecusada as exc:
            db.rollback()
            raise _recusa(exc) from exc
    finally:
        db.close()


@router.post("/vocabulario/{regra_id}/ativar")
def ativar_vocabulario(regra_id: int, admin: Usuario = Depends(requer_administrador)):
    db: Session = SessionLocal()
    try:
        regra = _buscar_regra(db, regra_id)
        _aplicar_decisao(db, regra, "ativar", admin.id)
        return _resposta(db, regra_id)
    finally:
        db.close()


@router.post("/vocabulario/{regra_id}/rejeitar")
def rejeitar_vocabulario(
    regra_id: int,
    entrada: MotivoRejeicao,
    admin: Usuario = Depends(requer_administrador),
):
    db: Session = SessionLocal()
    try:
        regra = _buscar_regra(db, regra_id)
        _aplicar_decisao(db, regra, "rejeitar", admin.id, entrada.motivo)
        return _resposta(db, regra_id)
    finally:
        db.close()


@router.post("/vocabulario/{regra_id}/desativar")
def desativar_vocabulario(regra_id: int, admin: Usuario = Depends(requer_administrador)):
    db: Session = SessionLocal()
    try:
        regra = _buscar_regra(db, regra_id)
        _aplicar_decisao(db, regra, "desativar", admin.id)
        return _resposta(db, regra_id)
    finally:
        db.close()
