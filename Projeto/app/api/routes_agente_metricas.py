from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.agente.critico import metricas
from app.core.auth import usuario_atual_ativo
from app.core.database import SessionLocal
from app.models.models import Usuario

router = APIRouter()


@router.get("/metricas")
async def obter_metricas_agente(
    cliente_caso_id: int = Query(..., gt=0),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    db: Session = SessionLocal()
    try:
        return metricas(db, cliente_caso_id)
    finally:
        db.close()
