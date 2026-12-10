from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.auth import requer_administrador
from app.core.database import SessionLocal
from app.models.models import AprovacaoFiltroNormalizacao, LogAuditoria, Usuario

router = APIRouter()


def _serializar(log: LogAuditoria, usuario_nome: str | None) -> dict:
    if log.usuario_id is None:
        usuario_nome = "Normalização automática" if log.acao == "normalizacao_execucao" else "Sistema (deploy)"
    return {
        "id": log.id,
        "criado_em": log.criado_em,
        "usuario_nome": usuario_nome,
        "acao": log.acao,
        "resumo": log.resultado_resumo,
        "pergunta_usuario": log.pergunta_usuario,
        "sql_gerado": log.sql_gerado,
        "reprocessamento_id": log.reprocessamento_id,
    }


@router.get("")
async def listar_logs_auditoria(
    data_inicio: date | None = None,
    data_fim: date | None = None,
    limit: int = 50,
    offset: int = 0,
    admin: Usuario = Depends(requer_administrador),
):
    """
    Lista os logs de auditoria (não escopado por caso -- logs_auditoria não
    tem cliente_caso_id, mesma lógica de RBAC global de routes_usuarios.py).
    Somente leitura: a tabela é populada por outras rotas, nunca por esta.
    """
    db: Session = SessionLocal()
    try:
        query = db.query(LogAuditoria, Usuario.nome).outerjoin(Usuario, Usuario.id == LogAuditoria.usuario_id)

        if data_inicio is not None:
            query = query.filter(LogAuditoria.criado_em >= data_inicio)
        if data_fim is not None:
            # criado_em é DateTime; soma 1 dia e usa "<" para incluir o dia inteiro
            query = query.filter(LogAuditoria.criado_em < data_fim + timedelta(days=1))

        total = query.count()
        resultados = query.order_by(LogAuditoria.criado_em.desc()).offset(offset).limit(limit).all()
        return {"itens": [_serializar(log, nome) for log, nome in resultados], "total": total}
    finally:
        db.close()


@router.get("/{log_id}/aprovacoes-filtro")
async def listar_aprovacoes_filtro(
    log_id: int,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    admin: Usuario = Depends(requer_administrador),
):
    """Itens aprovados pelo filtro por nome de uma execução de normalização
    (log "normalizacao_filtro"), com o nome digitado que gerou a
    correspondência e a similaridade. Somente leitura."""
    db: Session = SessionLocal()
    try:
        log = db.get(LogAuditoria, log_id)
        if log is None or log.acao != "normalizacao_filtro":
            raise HTTPException(status_code=404, detail="Log de filtro por nome não encontrado.")
        query = db.query(AprovacaoFiltroNormalizacao).filter(
            AprovacaoFiltroNormalizacao.log_auditoria_id == log_id
        )
        total = query.count()
        linhas = query.order_by(AprovacaoFiltroNormalizacao.id).offset(offset).limit(limit).all()
        return {
            "itens": [
                {
                    "id": linha.id,
                    "item_nota_id": linha.item_nota_id,
                    "descricao_original": linha.descricao_original,
                    "termo_correspondente": linha.termo_correspondente,
                    "similaridade": str(linha.similaridade),
                    "criado_em": linha.criado_em,
                }
                for linha in linhas
            ],
            "total": total,
        }
    finally:
        db.close()
