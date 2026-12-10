"""
Contagem de produtos (bruto, devolvido e líquido em quilos) e exportação dos
itens que compõem cada número. Tudo lido de `contagem_itens`, calculada por
app/contagem/motor.py: aqui não há regra de negócio, só consulta.

Mesmas dependências de routes_produtos (usuário ativo) e mesma sessão
(SessionLocal aberto na rota). As rotas são `def` síncronas: o FastAPI as roda
em thread, o que importa nas exportações grandes.
"""

from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.auth import usuario_atual_ativo
from app.core import trava_contagem
from app.core.database import SessionLocal
from app.models.models import (
    ClienteCaso,
    ContagemItem,
    ItemNota,
    Nota,
    NotaReferencia,
    ProdutoCanonico,
    Usuario,
)
from app.relatorios.resumo_contagem import calcular_resumo
from app.relatorios.exportacao_itens import (
    filtrar_itens,
    gerar_csv,
    gerar_xlsx,
    linhas_exportacao,
    montar_linha,
    serializar_json,
)
from app.contagem import motivos
from app.workers.tasks import recalcular_contagem_caso

router = APIRouter()

LIMITE_EXPORTACAO_ITENS = 100000
LIMITE_IDS_EXPORTACAO = 5000

Sentido = Literal["entrada", "saida"]
SituacaoContagem = Literal["entrou", "devolucao_descontada", "saiu", "fora"]
Formato = Literal["csv", "xlsx"]


def _exigir_escopo(cliente_caso_id: Optional[int], cnpj: Optional[str]) -> None:
    if cliente_caso_id is None and not cnpj:
        raise HTTPException(status_code=422, detail="Informe cliente_caso_id e/ou cnpj.")


def _escopo_calculado(db: Session, cliente_caso_id: Optional[int], cnpj: Optional[str]):
    """(calculado, calculado_em mais antigo) das linhas de contagem do escopo
    (caso e/ou CNPJ do cliente), sem os filtros de período/produto."""
    query = db.query(func.count(ContagemItem.item_nota_id), func.min(ContagemItem.calculado_em))
    if cliente_caso_id is not None:
        query = query.filter(ContagemItem.cliente_caso_id == cliente_caso_id)
    if cnpj:
        digitos = "".join(ch for ch in cnpj if ch.isdigit())
        query = query.join(ClienteCaso, ClienteCaso.id == ContagemItem.cliente_caso_id).filter(
            ClienteCaso.cnpj_cliente == digitos
        )
    total, mais_antigo = query.one()
    return total > 0, mais_antigo


@router.get("/resumo")
def resumo_contagem(
    cliente_caso_id: Optional[int] = None,
    cnpj: Optional[str] = None,
    data_inicio: Optional[date] = None,
    data_fim: Optional[date] = None,
    produto_canonico_id: Optional[list[int]] = Query(None),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Por produto canônico e unidade final: entradas brutas (itens 'entrou'),
    devoluções de compra (itens 'devolucao_descontada'), vendas (itens 'saiu'),
    líquido (entradas - devoluções), quantidade de itens 'fora' e o mesmo por
    ano. `bruto`/`devolvido` repetem entradas_brutas/devolucoes_compra.
    `produto_canonico_id` pode ser repetido (vários produtos). O ano é o da data de emissão da nota de cada item: a
    devolução conta no ano dela. Itens sem canônico ficam no grupo "Sem
    produto normalizado". Uma devolução descontada conta no produto da COMPRA
    de onde saiu (a devolução costuma vir sem canônico). `calculado: false` =
    o caso ainda não tem contagem (rode POST /recalcular), e a lista vem vazia.
    `itens_sem_calculo` = itens do escopo sem linha de contagem (importados
    depois do último cálculo): não entram nos totais. `ultima_falha` = texto e
    horário da última falha do recálculo ainda não superada, ou null.
    `itens_sem_utrib` conta todo item com uTrib NULL de qualquer unidade,
    inclusive KG: sinal de nota importada antes dos campos tributáveis, não
    de item fora da conta. `itens_aguardando_quantidade` (resposta e linha de
    produto) conta os itens fora da conta aguardando normalização de
    quantidade, no mesmo filtro; `total_parcial` = a linha do produto tem
    itens assim, então o total dela está incompleto. Seu escopo é caso e/ou CNPJ e ignora os filtros de
    período e de produto, como `calculado`/`calculado_em`.
    """
    _exigir_escopo(cliente_caso_id, cnpj)
    db: Session = SessionLocal()
    try:
        calculado, calculado_em = _escopo_calculado(db, cliente_caso_id, cnpj)
        sem_utrib = (
            db.query(func.count(ItemNota.id))
            .join(Nota, Nota.id == ItemNota.nota_id)
            .filter(ItemNota.unidade_trib.is_(None))
        )
        if cliente_caso_id is not None:
            sem_utrib = sem_utrib.filter(Nota.cliente_caso_id == cliente_caso_id)
        if cnpj:
            digitos = "".join(ch for ch in cnpj if ch.isdigit())
            sem_utrib = sem_utrib.join(ClienteCaso, ClienteCaso.id == Nota.cliente_caso_id).filter(
                ClienteCaso.cnpj_cliente == digitos
            )
        base = {
            "itens_sem_utrib": int(sem_utrib.scalar() or 0),
            "cliente_caso_id": cliente_caso_id,
            "calculado": calculado,
            "calculado_em": calculado_em,
            "ultima_falha": trava_contagem.ultima_falha(cliente_caso_id) if cliente_caso_id is not None else None,
        }
        if not calculado:
            sem_calculo = filtrar_itens(
                db,
                cliente_caso_id=cliente_caso_id,
                cnpj=cnpj,
                data_inicio=data_inicio,
                data_fim=data_fim,
                produto_canonico_id=produto_canonico_id,
            ).order_by(None).count()
            return {**base, "itens_sem_calculo": sem_calculo, "itens_aguardando_quantidade": 0, "produtos": []}

        produtos, itens_sem_calculo = calcular_resumo(
            db,
            cliente_caso_id=cliente_caso_id,
            cnpj=cnpj,
            data_inicio=data_inicio,
            data_fim=data_fim,
            produto_canonico_id=produto_canonico_id,
        )
        # O mesmo número está em todas as linhas do canônico: soma uma vez por produto.
        aguardando = {
            p["produto_canonico_id"]: p["itens_aguardando_quantidade"] for p in produtos
        }
        return {
            **base,
            "itens_sem_calculo": itens_sem_calculo,
            "itens_aguardando_quantidade": sum(aguardando.values()),
            "produtos": produtos,
        }
    finally:
        db.close()


SEM_CODIGO = "sem_codigo"
ROTULO_SEM_CODIGO = "Sem código do motivo (recalcule a contagem)"


@router.get("/cfops-sem-categoria")
def cfops_sem_categoria(
    cliente_caso_id: int,
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """CFOPs que a tabela não conhece (itens 'fora' com motivo
    `cfop_sem_categoria`), do que tem mais itens para o que tem menos, com um
    item de exemplo. Só lista: a decisão sobre o CFOP é do escritório."""
    db: Session = SessionLocal()
    try:
        grupos = (
            db.query(ItemNota.cfop, func.count(ItemNota.id), func.min(ItemNota.id))
            .join(ContagemItem, ContagemItem.item_nota_id == ItemNota.id)
            .filter(
                ContagemItem.cliente_caso_id == cliente_caso_id,
                ContagemItem.motivo_codigo == motivos.CFOP_SEM_CATEGORIA,
            )
            .group_by(ItemNota.cfop)
            .all()
        )
        resposta = []
        for cfop, total, exemplo_id in grupos:
            descricao, chave = (
                db.query(ItemNota.descricao_original, Nota.chave_acesso)
                .join(Nota, Nota.id == ItemNota.nota_id)
                .filter(ItemNota.id == exemplo_id)
                .one()
            )
            resposta.append(
                {"cfop": cfop, "itens": total, "exemplo_descricao": descricao, "exemplo_chave": chave}
            )
        resposta.sort(key=lambda g: (-g["itens"], g["cfop"] or ""))
        return resposta
    finally:
        db.close()


@router.get("/fora-por-motivo")
def fora_por_motivo(
    cliente_caso_id: int,
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """Itens 'fora' do caso inteiro agrupados pelo código do motivo, com o
    rótulo de app/contagem/motivos.py. Linhas antigas, sem código, entram em
    `sem_codigo` (recalcule a contagem)."""
    db: Session = SessionLocal()
    try:
        grupos = (
            db.query(ContagemItem.motivo_codigo, func.count(ContagemItem.item_nota_id))
            .filter(ContagemItem.cliente_caso_id == cliente_caso_id, ContagemItem.situacao == "fora")
            .group_by(ContagemItem.motivo_codigo)
            .all()
        )
        agrupado: dict[str, int] = {}
        for codigo, total in grupos:
            chave = codigo or SEM_CODIGO
            agrupado[chave] = agrupado.get(chave, 0) + total
        resposta = [
            {
                "motivo_codigo": codigo,
                "rotulo": ROTULO_SEM_CODIGO if codigo == SEM_CODIGO else motivos.ROTULOS.get(codigo, codigo),
                "itens": total,
            }
            for codigo, total in agrupado.items()
        ]
        resposta.sort(key=lambda g: (-g["itens"], g["motivo_codigo"]))
        return resposta
    finally:
        db.close()


@router.get("/itens")
def listar_itens_contagem(
    cliente_caso_id: Optional[int] = None,
    cnpj: Optional[str] = None,
    data_inicio: Optional[date] = None,
    data_fim: Optional[date] = None,
    produto_canonico_id: Optional[list[int]] = Query(None),
    sentido: Optional[Sentido] = None,
    situacao: Optional[SituacaoContagem] = None,
    com_alerta: bool = False,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """Itens paginados, com as colunas da exportação (mais `item_id` e
    `nota_id`). `calculado: false` quando o escopo ainda não tem contagem."""
    _exigir_escopo(cliente_caso_id, cnpj)
    db: Session = SessionLocal()
    try:
        calculado, calculado_em = _escopo_calculado(db, cliente_caso_id, cnpj)
        query = filtrar_itens(
            db,
            cliente_caso_id=cliente_caso_id,
            cnpj=cnpj,
            data_inicio=data_inicio,
            data_fim=data_fim,
            produto_canonico_id=produto_canonico_id,
            sentido=sentido,
            situacao=situacao,
            com_alerta=com_alerta,
        )
        total = query.order_by(None).count()
        registros = query.offset(offset).limit(limit).all()
        ids = [(r[0].id, r[1].id) for r in registros]
        linhas = []
        for (item_id, nota_id), linha in zip(ids, _linhas_de_registros(db, registros)):
            linhas.append({"item_id": item_id, "nota_id": nota_id, **serializar_json(linha)})
        return {
            "cliente_caso_id": cliente_caso_id,
            "calculado": calculado,
            "calculado_em": calculado_em,
            "itens": linhas,
            "total": total,
        }
    finally:
        db.close()


def _linhas_de_registros(db: Session, registros: list):
    """Reaproveita o gerador de linhas para uma página já carregada."""
    nota_ids = {r[1].id for r in registros}
    referencias: dict[int, list[str]] = {}
    if nota_ids:
        for nota_id, chave in (
            db.query(NotaReferencia.nota_id, NotaReferencia.chave_referenciada)
            .filter(NotaReferencia.nota_id.in_(nota_ids))
            .order_by(NotaReferencia.id)
            .all()
        ):
            referencias.setdefault(nota_id, []).append(chave)
    return [
        montar_linha(item, nota, contagem, canonico, compra_nota, compra_item, referencias.get(nota.id, []))
        for item, nota, contagem, canonico, compra_nota, compra_item in registros
    ]


def _resposta_arquivo(db: Session, query, formato: str, nome_base: str) -> Response:
    total = query.order_by(None).count()
    if total > LIMITE_EXPORTACAO_ITENS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"A exportação teria {total} linhas, acima do limite de {LIMITE_EXPORTACAO_ITENS}. "
                "Restrinja por período, produto, sentido ou situação."
            ),
        )
    linhas = linhas_exportacao(db, query)
    if formato == "csv":
        conteudo = gerar_csv(linhas)
        tipo_midia = "text/csv; charset=utf-8"
    else:
        conteudo = gerar_xlsx(linhas)
        tipo_midia = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    return Response(
        content=conteudo,
        media_type=tipo_midia,
        headers={"Content-Disposition": f'attachment; filename="{nome_base}.{formato}"'},
    )


@router.get("/itens/exportar")
def exportar_itens_contagem(
    formato: Formato = "csv",
    cliente_caso_id: Optional[int] = None,
    cnpj: Optional[str] = None,
    data_inicio: Optional[date] = None,
    data_fim: Optional[date] = None,
    produto_canonico_id: Optional[list[int]] = Query(None),
    sentido: Optional[Sentido] = None,
    situacao: Optional[SituacaoContagem] = None,
    com_alerta: bool = False,
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """Arquivo CSV (UTF-8 com BOM, ';') ou XLSX com um item por linha."""
    _exigir_escopo(cliente_caso_id, cnpj)
    db: Session = SessionLocal()
    try:
        query = filtrar_itens(
            db,
            cliente_caso_id=cliente_caso_id,
            cnpj=cnpj,
            data_inicio=data_inicio,
            data_fim=data_fim,
            produto_canonico_id=produto_canonico_id,
            sentido=sentido,
            situacao=situacao,
            com_alerta=com_alerta,
        )
        alvo = f"caso{cliente_caso_id}" if cliente_caso_id is not None else "cnpj"
        return _resposta_arquivo(db, query, formato, f"itens_contagem_{alvo}")
    finally:
        db.close()


class ExportarIdsEntrada(BaseModel):
    item_ids: list[int] = Field(..., min_length=1, max_length=LIMITE_IDS_EXPORTACAO)
    formato: Formato = "csv"


@router.post("/itens/exportar-ids")
def exportar_itens_por_ids(
    entrada: ExportarIdsEntrada,
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """Mesmo arquivo, só com os itens indicados (as fontes de uma resposta do
    NL->SQL). Até 5000 ids."""
    db: Session = SessionLocal()
    try:
        query = filtrar_itens(db, item_ids=entrada.item_ids)
        return _resposta_arquivo(db, query, entrada.formato, "itens_contagem_selecao")
    finally:
        db.close()


@router.post("/recalcular", status_code=202)
def recalcular(
    cliente_caso_id: int,
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """Dispara o recálculo da contagem do caso (task Celery, uma por caso de
    cada vez) e devolve o task_id."""
    db: Session = SessionLocal()
    try:
        if db.get(ClienteCaso, cliente_caso_id) is None:
            raise HTTPException(status_code=404, detail="caso não encontrado")
    finally:
        db.close()
    resultado = recalcular_contagem_caso.delay(cliente_caso_id)
    return {"status": "processando", "task_id": str(resultado.id)}
