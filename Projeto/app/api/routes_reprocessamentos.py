import json
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core import limite_taxa, trava_reprocessamento
from app.core.auth import requer_administrador, requer_superadministrador
from app.core.database import SessionLocal
from app.models.models import ClienteCaso, ExecucaoReprocessamento, Usuario
from app.reprocessamento.registro import REPROCESSAMENTOS
from app.workers.tasks import (
    STATUS_REPROCESSAMENTO_ATIVOS,
    executar_reprocessamento,
    recuperar_orfas_reprocessamento,
)

router = APIRouter()


def _ha_execucao_ativa(db: Session) -> bool:
    """Trava ocupada OU execução na fila/em andamento (a automática do boot
    fica `na_fila` até um worker pegá-la)."""
    if trava_reprocessamento.em_andamento():
        return True
    return (
        db.query(ExecucaoReprocessamento.id)
        .filter(ExecucaoReprocessamento.status.in_(STATUS_REPROCESSAMENTO_ATIVOS))
        .first()
        is not None
    )


def _resultado_como_dict(texto: str | None) -> dict | None:
    if not texto:
        return None
    try:
        return json.loads(texto)
    except ValueError:
        return None


@router.get("/{execucao_id}")
def obter_execucao(execucao_id: int, admin: Usuario = Depends(requer_administrador)):
    db: Session = SessionLocal()
    try:
        # Execução presa (worker morto, mensagem perdida) vira `falhou` aqui,
        # com a trava livre, antes de responder `em_andamento`.
        recuperar_orfas_reprocessamento(db)
        execucao = db.get(ExecucaoReprocessamento, execucao_id)
        if execucao is None:
            raise HTTPException(status_code=404, detail="Execução de reprocessamento não encontrada.")
        disparador = db.get(Usuario, execucao.disparado_por_id) if execucao.disparado_por_id else None
        caso = db.get(ClienteCaso, execucao.cliente_caso_id) if execucao.cliente_caso_id else None
        definicao = REPROCESSAMENTOS.get(execucao.nome)
        duracao = None
        if execucao.terminado_em is not None and execucao.iniciado_em is not None:
            duracao = round((execucao.terminado_em - execucao.iniciado_em).total_seconds(), 1)
        return {
            "id": execucao.id,
            "nome": execucao.nome,
            "descricao": definicao.descricao if definicao else None,
            "escopo": execucao.escopo,
            "cliente_caso_id": execucao.cliente_caso_id,
            "cliente_caso_nome": caso.nome_cliente if caso else None,
            "disparado_por": disparador.nome if disparador else "Sistema (deploy)",
            "status": execucao.status,
            "iniciado_em": execucao.iniciado_em,
            "terminado_em": execucao.terminado_em,
            "duracao_segundos": duracao,
            "resultado": _resultado_como_dict(execucao.resultado),
            "erro": execucao.erro,
            "origem_id": execucao.origem_id,
            "em_andamento": _ha_execucao_ativa(db),
        }
    finally:
        db.close()


@router.post("/{execucao_id}/repetir", status_code=202, dependencies=[Depends(limite_taxa.reprocessamento_por_hora)])
def repetir_execucao(execucao_id: int, superadmin: Usuario = Depends(requer_superadministrador)):
    """
    Repete uma execução com o MESMO nome e escopo. 404 se não existe, 422 se
    o nome saiu do registro ou se era de um caso que foi excluído (o escopo
    "caso" com cliente_caso_id NULL nunca vira "todos"), 409 se já há
    reprocessamento rodando.
    """
    db: Session = SessionLocal()
    try:
        recuperar_orfas_reprocessamento(db)  # senão uma órfã dá 409 para sempre
        origem = db.get(ExecucaoReprocessamento, execucao_id)
        if origem is None:
            raise HTTPException(status_code=404, detail="Execução de reprocessamento não encontrada.")
        if origem.nome not in REPROCESSAMENTOS:
            raise HTTPException(status_code=422, detail="Este reprocessamento não existe mais no sistema.")
        if origem.escopo == "caso" and (
            origem.cliente_caso_id is None or db.get(ClienteCaso, origem.cliente_caso_id) is None
        ):
            raise HTTPException(status_code=422, detail="O caso desta execução foi excluído.")
        if _ha_execucao_ativa(db):
            raise HTTPException(status_code=409, detail="Já existe um reprocessamento em andamento.")
        nova = ExecucaoReprocessamento(
            nome=origem.nome,
            escopo=origem.escopo,
            cliente_caso_id=origem.cliente_caso_id,
            disparado_por_id=superadmin.id,
            origem_id=origem.id,
            status="na_fila",
            iniciado_em=datetime.utcnow(),
        )
        db.add(nova)
        db.commit()
        nova_id = nova.id
        try:
            executar_reprocessamento.delay(nova_id)
        except Exception:
            nova.status = "falhou"
            nova.terminado_em = datetime.utcnow()
            nova.erro = "não foi possível enfileirar o reprocessamento"
            db.commit()
            raise
        return {"execucao_id": nova_id}
    finally:
        db.close()
