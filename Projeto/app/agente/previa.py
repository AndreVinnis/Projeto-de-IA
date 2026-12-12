"""Carga dos dados persistidos para calcular prévias do vocabulário."""

import json

from sqlalchemy.orm import Session

from app.agente.aprendizagem import ItemPrevia, RegraCandidata, ResultadoPrevia, calcular_previa
from app.agente.estado import carregar_vocabulario_ativo
from app.contagem import triagem
from app.contagem.triagem_nucleo import ItemTriagem
from app.models.models import ItemNota, Nota, SituacaoNota


def calcular_previa_regra(db: Session, cliente_caso_id: int, candidata: RegraCandidata) -> ResultadoPrevia:
    """Inclui todos os itens de notas não canceladas, inclusive os pendentes."""
    linhas = (
        db.query(
            ItemNota.id,
            ItemNota.descricao_original,
            ItemNota.marca,
            ItemNota.ncm,
            ItemNota.produto_canonico_id,
        )
        .join(Nota, Nota.id == ItemNota.nota_id)
        .filter(
            Nota.cliente_caso_id == cliente_caso_id,
            Nota.situacao != SituacaoNota.CANCELADA,
        )
        .order_by(ItemNota.id)
        .all()
    )
    itens = [
        ItemPrevia(ItemTriagem(item_id, descricao or "", marca, ncm), canonico_id)
        for item_id, descricao, marca, ncm, canonico_id in linhas
    ]
    contexto = triagem.carregar_contexto(db, cliente_caso_id)
    regras = carregar_vocabulario_ativo(db, cliente_caso_id)
    return calcular_previa(candidata, regras, itens, contexto)


def serializar(resultado: ResultadoPrevia) -> dict:
    return {
        "itens_tocados": resultado.itens_tocados,
        "conflitos": resultado.conflitos,
        "pendentes_resolvidos": resultado.pendentes_resolvidos,
        "itens_em_conflito": list(resultado.itens_em_conflito[:200]),
    }


def desserializar(bruto: str | None) -> dict | None:
    if not bruto:
        return None
    try:
        valor = json.loads(bruto)
    except (TypeError, ValueError):
        return None
    return valor if isinstance(valor, dict) else None
