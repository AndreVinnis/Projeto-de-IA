"""
Normalização de quantidade da contagem: fila de itens fora da conta
aguardando uma regra de conversão (`quantidade_com_sugestao`,
`quantidade_sem_sugestao`, `regra_nao_aplicavel`), CRUD das regras de
conversão (app/contagem/regras_conversao.py) e a prévia de uma regra.

Aqui não há regra de negócio de conversão: a fila lê `contagem_itens` (calculada
por app/contagem/motor.py), a prévia chama `motor.calcular_linhas` em memória e
as escritas só gravam `regras_conversao` + `logs_auditoria`. A contagem é
derivada: depois do commit o recálculo do caso é enfileirado (best-effort).

Leitura (fila, lista de regras, prévia): usuário ativo. Escrita (criar,
alterar, desativar, confirmar em lote): administrador. Não há controle de
acesso por caso (decisão de 2026-09-05). As rotas são `def` síncronas e abrem
`SessionLocal()` na própria rota, como routes_contagem.
"""

import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Literal, NamedTuple, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.api.routes_produtos import _disparar_recalculo
from app.contagem import motivos
from app.contagem.conversao import (
    _UNIDADES_QUILO,
    Conversao,
    _contador_colado,
    _unidade_base,
)
from app.contagem.motor import calcular_linhas, carregar_regras_ativas, quantizar_quantidade
from app.contagem.regras_conversao import (
    UNIDADES_ALVO,
    RegraAplicavel,
    aplicar_regra,
    validar_regra,
)
from app.core import trava_contagem
from app.core.auth import requer_administrador, usuario_atual_ativo
from app.core.database import SessionLocal
from app.models.models import (
    ClienteCaso,
    ContagemItem,
    ItemNota,
    LogAuditoria,
    Nota,
    ProdutoCanonico,
    RegraConversao,
    Usuario,
)

router = APIRouter()

MAX_GRUPOS_LOTE = 50
MAX_ITENS_LOTE = 500
MAX_EXEMPLOS = 4
MAX_AMOSTRA_PREVIA = 200
ID_REGRA_HIPOTETICA = -1

_ZERO = Decimal(0)
_SEIS_CASAS = Decimal("0.000001")

Confianca = Literal["media", "baixa"]
EscopoRegra = Literal["item", "produto_unidade", "caso_unidade"]
ContadorModo = Literal["qualquer", "sem", "exato"]
OrigemPeso = Literal["descricao", "fixo", "nenhum"]
UnidadeAlvo = Literal["KG", "PCT", "UN", "CX"]


# ------------------------------------------------------------ modelos de entrada


class _CamposRegra(BaseModel):
    """Campos de uma regra (sem o caso). Rejeita campo desconhecido."""

    model_config = ConfigDict(extra="forbid")

    escopo: EscopoRegra
    item_nota_id: Optional[int] = Field(None, gt=0)
    produto_canonico_id: Optional[int] = Field(None, gt=0)
    familia_unidade: Optional[str] = Field(None, max_length=20)
    contador: Optional[int] = Field(None, gt=0, le=1_000_000)
    contador_modo: ContadorModo = "qualquer"
    origem_peso: OrigemPeso = "nenhum"
    peso_kg_fixo: Optional[Decimal] = Field(None, gt=0, max_digits=15, decimal_places=6)
    unidades_por_embalagem: Optional[Decimal] = Field(None, gt=0, max_digits=15, decimal_places=6)
    usar_contador: bool = False
    unidade_alvo: UnidadeAlvo
    observacao: Optional[str] = Field(None, max_length=500)

    @field_validator("familia_unidade")
    @classmethod
    def _normalizar_familia(cls, valor: Optional[str]) -> Optional[str]:
        if valor is None:
            return None
        return _unidade_base(valor) or None

    @field_validator("observacao")
    @classmethod
    def _limpar_observacao(cls, valor: Optional[str]) -> Optional[str]:
        return (valor.strip() or None) if valor is not None else None


class RegraEntrada(_CamposRegra):
    cliente_caso_id: int = Field(..., gt=0)


class RegraAlteracao(_CamposRegra):
    """Corpo de POST /regras/{id}/alterar: o caso é o da regra antiga."""


class PreviaEntrada(RegraEntrada):
    """Corpo de POST /regras/previa. `substitui_regra_id` (opcional) tira essa
    regra das ativas no cálculo: é a prévia de uma ALTERAÇÃO."""

    substitui_regra_id: Optional[int] = Field(None, gt=0)


class AssinaturaGrupo(BaseModel):
    """Assinatura de um grupo da fila: o que `GET /quantidade/pendentes` devolve em
    `assinatura`."""

    model_config = ConfigDict(extra="forbid")

    familia_unidade: Optional[str] = Field(None, max_length=20)
    contador: Optional[int] = Field(None, ge=0)
    peso_lido_kg: Optional[Decimal] = Field(None, max_digits=15, decimal_places=6)
    produto_canonico_id: Optional[int] = Field(None, gt=0)


class ConfirmarLoteEntrada(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cliente_caso_id: int = Field(..., gt=0)
    grupos: list[AssinaturaGrupo] = Field(..., min_length=1, max_length=MAX_GRUPOS_LOTE)


# ------------------------------------------------------------------- utilidades


def _txt(valor) -> Optional[str]:
    """Decimal -> str (nunca float); None continua None."""
    return None if valor is None else str(valor)


def _txt_peso(valor) -> Optional[str]:
    """Peso na forma canônica da assinatura: '1', '0.5' (sem zeros à direita)."""
    if valor is None:
        return None
    return format(Decimal(valor).normalize(), "f")


def _exigir_caso(db: Session, cliente_caso_id: int) -> None:
    if db.get(ClienteCaso, cliente_caso_id) is None:
        raise HTTPException(status_code=404, detail="Caso não encontrado.")


def _travar_caso(db: Session, cliente_caso_id: int) -> None:
    """Caso existente (404) e travado (`SELECT ... FOR UPDATE`) até o commit:
    serializa a criação de regras do caso, para a checagem de duplicidade não
    correr contra outra requisição. Deve ser a PRIMEIRA leitura da transação (em
    REPEATABLE READ o snapshot só nasce na leitura seguinte, já com a trava)."""
    caso = (
        db.query(ClienteCaso).filter(ClienteCaso.id == cliente_caso_id).with_for_update().populate_existing().first()
    )
    if caso is None:
        raise HTTPException(status_code=404, detail="Caso não encontrado.")


def _regra_aplicavel(regra, id_: Optional[int] = None) -> RegraAplicavel:
    """RegraAplicavel a partir de uma linha RegraConversao ou de uma entrada."""
    return RegraAplicavel(
        id=id_ if id_ is not None else regra.id,
        escopo=regra.escopo,
        unidade_alvo=regra.unidade_alvo,
        familia_unidade=regra.familia_unidade,
        contador=regra.contador,
        contador_modo=regra.contador_modo or "qualquer",
        origem_peso=regra.origem_peso or "nenhum",
        peso_kg_fixo=regra.peso_kg_fixo,
        unidades_por_embalagem=regra.unidades_por_embalagem,
        usar_contador=bool(regra.usar_contador),
        item_nota_id=regra.item_nota_id,
        produto_canonico_id=regra.produto_canonico_id,
    )


def _validar_campos(campos: _CamposRegra) -> None:
    """validar_regra (ValueError em português) -> 422."""
    try:
        validar_regra(
            escopo=campos.escopo,
            unidade_alvo=campos.unidade_alvo,
            familia_unidade=campos.familia_unidade,
            contador=campos.contador,
            contador_modo=campos.contador_modo,
            origem_peso=campos.origem_peso,
            peso_kg_fixo=campos.peso_kg_fixo,
            unidades_por_embalagem=campos.unidades_por_embalagem,
            usar_contador=campos.usar_contador,
            item_nota_id=campos.item_nota_id,
            produto_canonico_id=campos.produto_canonico_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _validar_referencias(
    db: Session, cliente_caso_id: int, campos: _CamposRegra, *, travar: bool = False
) -> None:
    """Item e canônico da regra precisam existir (404) e ser do caso (422). A
    regra de produto precisa ter como alvo a unidade de contagem do canônico
    (422). `travar` trava a linha do canônico (escritas), para a unidade não
    mudar entre a checagem e o commit."""
    if campos.escopo == "item":
        linha = (
            db.query(Nota.cliente_caso_id)
            .join(ItemNota, ItemNota.nota_id == Nota.id)
            .filter(ItemNota.id == campos.item_nota_id)
            .first()
        )
        if linha is None:
            raise HTTPException(status_code=404, detail="Item não encontrado.")
        if linha[0] != cliente_caso_id:
            raise HTTPException(status_code=422, detail="O item não pertence ao caso informado.")
    elif campos.escopo == "produto_unidade":
        consulta = db.query(ProdutoCanonico).filter(ProdutoCanonico.id == campos.produto_canonico_id)
        if travar:
            consulta = consulta.with_for_update().populate_existing()
        canonico = consulta.first()
        if canonico is None:
            raise HTTPException(status_code=404, detail="Produto canônico não encontrado.")
        if canonico.cliente_caso_id != cliente_caso_id:
            raise HTTPException(
                status_code=422, detail="O produto canônico não pertence ao caso informado."
            )
        unidade = canonico.unidade_contagem or "KG"
        if campos.unidade_alvo != unidade:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"A regra converte para {campos.unidade_alvo}, mas o produto conta em {unidade}: "
                    "use a unidade de contagem do produto ou altere-a antes."
                ),
            )


def _valores_da_regra(campos: _CamposRegra) -> dict:
    """Colunas de RegraConversao a partir dos campos validados. Ids que o
    escopo não usa são descartados."""
    return {
        "escopo": campos.escopo,
        "item_nota_id": campos.item_nota_id if campos.escopo == "item" else None,
        "produto_canonico_id": campos.produto_canonico_id if campos.escopo == "produto_unidade" else None,
        "familia_unidade": campos.familia_unidade,
        "contador": campos.contador,
        "contador_modo": campos.contador_modo,
        "origem_peso": campos.origem_peso,
        "peso_kg_fixo": campos.peso_kg_fixo,
        "unidades_por_embalagem": campos.unidades_por_embalagem,
        "usar_contador": campos.usar_contador,
        "unidade_alvo": campos.unidade_alvo,
        "observacao": campos.observacao,
    }


_CAMPOS_DUPLICIDADE = (
    "escopo",
    "item_nota_id",
    "produto_canonico_id",
    "familia_unidade",
    "contador",
    "contador_modo",
    "origem_peso",
    "peso_kg_fixo",
    "unidades_por_embalagem",
    "usar_contador",
    "unidade_alvo",
)


def _regra_ativa_igual(db: Session, cliente_caso_id: int, valores, ignorar_id: Optional[int] = None) -> Optional[int]:
    """Id de uma regra ATIVA do caso com os mesmos campos de casamento e de
    cálculo (a observação não conta), ou None. `valores` é um dict ou uma
    RegraConversao."""
    consulta = db.query(RegraConversao.id).filter(
        RegraConversao.cliente_caso_id == cliente_caso_id, RegraConversao.ativa.is_(True)
    )
    if ignorar_id is not None:
        consulta = consulta.filter(RegraConversao.id != ignorar_id)
    for campo in _CAMPOS_DUPLICIDADE:
        valor = valores[campo] if isinstance(valores, dict) else getattr(valores, campo)
        if campo == "usar_contador":
            valor = bool(valor)
        coluna = getattr(RegraConversao, campo)
        consulta = consulta.filter(coluna.is_(None) if valor is None else coluna == valor)
    achada = consulta.order_by(RegraConversao.id).first()
    return achada[0] if achada else None


def _recusar_duplicada(db: Session, cliente_caso_id: int, valores, ignorar_id: Optional[int] = None) -> None:
    existente = _regra_ativa_igual(db, cliente_caso_id, valores, ignorar_id)
    if existente is not None:
        raise HTTPException(
            status_code=409, detail=f"Já existe uma regra ativa idêntica (#{existente}) neste caso."
        )


def _resumo_regra(regra: RegraConversao, usuario: Usuario, **extra) -> str:
    """Resumo JSON da regra para o LogAuditoria (só campos estruturados)."""
    dados = {
        "regra_id": regra.id,
        "cliente_caso_id": regra.cliente_caso_id,
        "escopo": regra.escopo,
        "item_nota_id": regra.item_nota_id,
        "produto_canonico_id": regra.produto_canonico_id,
        "familia_unidade": regra.familia_unidade,
        "contador": regra.contador,
        "contador_modo": regra.contador_modo,
        "origem_peso": regra.origem_peso,
        "peso_kg_fixo": _txt(regra.peso_kg_fixo),
        "unidades_por_embalagem": _txt(regra.unidades_por_embalagem),
        "usar_contador": bool(regra.usar_contador),
        "unidade_alvo": regra.unidade_alvo,
        "observacao": regra.observacao,
        "substitui_regra_id": regra.substitui_regra_id,
        "usuario_id": usuario.id,
        **extra,
    }
    return json.dumps(dados, ensure_ascii=False)


def _log(db: Session, usuario: Usuario, acao: str, regra: RegraConversao, **extra) -> None:
    db.add(LogAuditoria(usuario_id=usuario.id, acao=acao, resultado_resumo=_resumo_regra(regra, usuario, **extra)))


def _serializar_regras(db: Session, regras: list[RegraConversao]) -> list[dict]:
    """Regras prontas para JSON, com o nome do produto e a descrição do item."""
    canonico_ids = {r.produto_canonico_id for r in regras if r.produto_canonico_id is not None}
    item_ids = {r.item_nota_id for r in regras if r.item_nota_id is not None}
    nomes = (
        dict(db.query(ProdutoCanonico.id, ProdutoCanonico.nome_canonico).filter(ProdutoCanonico.id.in_(canonico_ids)).all())
        if canonico_ids
        else {}
    )
    descricoes = (
        dict(db.query(ItemNota.id, ItemNota.descricao_original).filter(ItemNota.id.in_(item_ids)).all())
        if item_ids
        else {}
    )
    usuario_ids = {i for r in regras for i in (r.criado_por_id, r.desativada_por_id) if i is not None}
    autores = (
        dict(db.query(Usuario.id, Usuario.nome).filter(Usuario.id.in_(usuario_ids)).all()) if usuario_ids else {}
    )
    return [
        {
            "id": r.id,
            "cliente_caso_id": r.cliente_caso_id,
            "escopo": r.escopo,
            "item_nota_id": r.item_nota_id,
            "item_descricao": descricoes.get(r.item_nota_id),
            "produto_canonico_id": r.produto_canonico_id,
            "produto": nomes.get(r.produto_canonico_id),
            "familia_unidade": r.familia_unidade,
            "contador": r.contador,
            "contador_modo": r.contador_modo,
            "origem_peso": r.origem_peso,
            "peso_kg_fixo": _txt(r.peso_kg_fixo),
            "unidades_por_embalagem": _txt(r.unidades_por_embalagem),
            "usar_contador": bool(r.usar_contador),
            "unidade_alvo": r.unidade_alvo,
            "ativa": bool(r.ativa),
            "observacao": r.observacao,
            "substitui_regra_id": r.substitui_regra_id,
            "criado_por_id": r.criado_por_id,
            "criado_por_nome": autores.get(r.criado_por_id),
            "criado_em": r.criado_em,
            "desativada_por_id": r.desativada_por_id,
            "desativada_por_nome": autores.get(r.desativada_por_id),
            "desativada_em": r.desativada_em,
        }
        for r in regras
    ]


# -------------------------------------------------------------- fila e grupos


class _ItemFila(NamedTuple):
    item_id: int
    nota_id: int
    unidade: Optional[str]
    quantidade: Optional[Decimal]
    descricao: Optional[str]
    valor_total: Optional[Decimal]
    canonico_id: Optional[int]
    motivo_codigo: Optional[str]
    motivo_conversao: Optional[str]
    fator_sugerido: Optional[Decimal]
    unidade_sugerida: Optional[str]
    confianca: Optional[str]
    evidencia: Optional[str]
    peso_lido_kg: Optional[Decimal]


_Assinatura = tuple  # (familia | None, contador | None, peso str | None, canonico | None)


def _assinatura(item: _ItemFila) -> _Assinatura:
    return (
        _unidade_base(item.unidade) or None,
        _contador_colado(item.unidade),
        _txt_peso(item.peso_lido_kg),
        item.canonico_id,
    )


def _assinatura_de(entrada: AssinaturaGrupo) -> _Assinatura:
    return (
        _unidade_base(entrada.familia_unidade) or None if entrada.familia_unidade else None,
        entrada.contador,
        _txt_peso(entrada.peso_lido_kg),
        entrada.produto_canonico_id,
    )


def _dict_assinatura(chave: _Assinatura) -> dict:
    return {
        "familia_unidade": chave[0],
        "contador": chave[1],
        "peso_lido_kg": chave[2],
        "produto_canonico_id": chave[3],
    }


_COLUNAS_FILA = (
    ItemNota.id,
    ItemNota.nota_id,
    ItemNota.unidade,
    ItemNota.quantidade,
    ItemNota.descricao_original,
    ItemNota.valor_total,
    ContagemItem.produto_canonico_id,
    ContagemItem.motivo_codigo,
    ContagemItem.motivo_conversao,
    ContagemItem.fator_sugerido,
    ContagemItem.unidade_sugerida,
    ContagemItem.confianca_sugestao,
    ContagemItem.evidencia_sugestao,
    ContagemItem.peso_lido_kg,
)


def _query_fila(db: Session, cliente_caso_id: int):
    return (
        db.query(*_COLUNAS_FILA)
        .join(ContagemItem, ContagemItem.item_nota_id == ItemNota.id)
        .filter(
            ContagemItem.cliente_caso_id == cliente_caso_id,
            ContagemItem.situacao == "fora",
            ContagemItem.motivo_codigo.in_(sorted(motivos.CODIGOS_AGUARDANDO_QUANTIDADE)),
        )
    )


def _carregar_fila(
    db: Session,
    cliente_caso_id: int,
    *,
    produto_canonico_id: Optional[int] = None,
    confianca: Optional[str] = None,
) -> list[_ItemFila]:
    query = _query_fila(db, cliente_caso_id)
    if produto_canonico_id is not None:
        query = query.filter(ContagemItem.produto_canonico_id == produto_canonico_id)
    if confianca == "media":
        query = query.filter(ContagemItem.confianca_sugestao == "media")
    elif confianca == "baixa":
        query = query.filter(
            (ContagemItem.confianca_sugestao.is_(None)) | (ContagemItem.confianca_sugestao != "media")
        )
    return [_ItemFila(*linha) for linha in query.order_by(ItemNota.id).all()]


@dataclass
class _Grupo:
    chave: _Assinatura
    itens: list[_ItemFila] = field(default_factory=list)

    @property
    def sugestoes(self) -> set:
        return {
            (i.fator_sugerido, i.unidade_sugerida, i.confianca)
            if i.fator_sugerido is not None and i.unidade_sugerida
            else None
            for i in self.itens
        }

    def sugestao_unica(self) -> Optional[_ItemFila]:
        """Um item representante quando TODOS têm a mesma sugestão (fator,
        unidade e confiança), senão None."""
        sugestoes = self.sugestoes
        if len(sugestoes) != 1 or None in sugestoes:
            return None
        return self.itens[0]

    @property
    def mista(self) -> bool:
        sugestoes = self.sugestoes
        return len(sugestoes) > 1


def _agrupar(itens: list[_ItemFila]) -> dict[_Assinatura, _Grupo]:
    grupos: dict[_Assinatura, _Grupo] = {}
    for item in itens:
        chave = _assinatura(item)
        grupos.setdefault(chave, _Grupo(chave)).itens.append(item)
    return grupos


def _serializar_grupo(grupo: _Grupo, canonicos: dict[int, tuple]) -> dict:
    itens = grupo.itens
    exemplos: list[str] = []
    for i in itens:
        if i.descricao and i.descricao not in exemplos:
            exemplos.append(i.descricao)
            if len(exemplos) == MAX_EXEMPLOS:
                break
    representante = grupo.sugestao_unica()
    impacto_valor = sum((Decimal(i.valor_total) for i in itens if i.valor_total is not None), _ZERO)
    impacto_kg = None
    sugestao = None
    if representante is not None:
        sugestao = {
            "fator": _txt(representante.fator_sugerido),
            "unidade": representante.unidade_sugerida,
            "confianca": representante.confianca,
            "evidencia": representante.evidencia,
        }
        if representante.unidade_sugerida == "KG":
            impacto_kg = sum(
                (Decimal(i.quantidade) * Decimal(i.fator_sugerido) for i in itens if i.quantidade is not None),
                _ZERO,
            )
    nome, unidade_contagem = canonicos.get(grupo.chave[3], (None, "KG"))
    return {
        "assinatura": _dict_assinatura(grupo.chave),
        "produto_canonico_id": grupo.chave[3],
        "produto": nome,
        "unidade_contagem": unidade_contagem,
        "unidades": sorted({i.unidade for i in itens if i.unidade}),
        "itens": len(itens),
        "notas": len({i.nota_id for i in itens}),
        "impacto_valor": str(impacto_valor),
        "impacto_kg": _txt(impacto_kg),
        "exemplos": exemplos,
        "sugestao": sugestao,
        "sugestao_mista": grupo.mista,
        "motivos_conversao": sorted({i.motivo_conversao for i in itens if i.motivo_conversao}),
        "motivos": sorted({i.motivo_codigo for i in itens if i.motivo_codigo}),
    }


def _canonicos_dos_grupos(db: Session, ids) -> dict[int, tuple]:
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    return {
        cid: (nome, unidade or "KG")
        for cid, nome, unidade in db.query(
            ProdutoCanonico.id, ProdutoCanonico.nome_canonico, ProdutoCanonico.unidade_contagem
        )
        .filter(ProdutoCanonico.id.in_(ids))
        .all()
    }


@router.get("/quantidade/pendentes")
def listar_pendentes(
    cliente_caso_id: int,
    confianca: Optional[Confianca] = None,
    produto_canonico_id: Optional[int] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Fila de normalização de quantidade do caso, agrupada pela assinatura
    (família da unidade comercial, contador colado, peso lido da descrição,
    produto canônico), do maior `impacto_valor` (soma de vProd) para o menor.

    Cada grupo traz itens, notas distintas, `impacto_kg` (soma de qCom x fator
    sugerido, só quando a sugestão é única e em KG), até 4 descrições de
    exemplo, `sugestao` ({fator, unidade, confianca, evidencia}, só quando
    todos os itens têm a mesma) e `sugestao_mista` (itens com sugestões
    diferentes). `confianca=media` = só itens com sugestão média;
    `confianca=baixa` = os demais (sem sugestão ou baixa). Quantidades e
    valores vão como string (Decimal).
    """
    db: Session = SessionLocal()
    try:
        _exigir_caso(db, cliente_caso_id)
        itens = _carregar_fila(
            db, cliente_caso_id, produto_canonico_id=produto_canonico_id, confianca=confianca
        )
        grupos = list(_agrupar(itens).values())
        canonicos = _canonicos_dos_grupos(db, (g.chave[3] for g in grupos))
        serializados = [_serializar_grupo(g, canonicos) for g in grupos]
        serializados.sort(
            key=lambda g: (
                -Decimal(g["impacto_valor"]),
                -g["itens"],
                g["produto"] or "",
                str(g["assinatura"]["familia_unidade"]),
                g["assinatura"]["contador"] or 0,
                g["assinatura"]["peso_lido_kg"] or "",
            )
        )
        return {
            "cliente_caso_id": cliente_caso_id,
            "total": len(serializados),
            "total_itens": len(itens),
            "grupos": serializados[offset : offset + limit],
        }
    finally:
        db.close()


@router.get("/quantidade/grupo/itens")
def itens_do_grupo(
    cliente_caso_id: int,
    familia_unidade: Optional[str] = Query(None, max_length=20),
    contador: Optional[int] = Query(None, ge=0),
    peso_lido_kg: Optional[Decimal] = None,
    produto_canonico_id: Optional[int] = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """Itens de um grupo da fila, para inspeção. A assinatura é a de
    `GET /quantidade/pendentes` (`assinatura`): parâmetro omitido = null
    (grupo sem canônico, sem peso lido, sem contador ou sem unidade)."""
    alvo = _assinatura_de(
        AssinaturaGrupo(
            familia_unidade=familia_unidade,
            contador=contador,
            peso_lido_kg=peso_lido_kg,
            produto_canonico_id=produto_canonico_id,
        )
    )
    db: Session = SessionLocal()
    try:
        _exigir_caso(db, cliente_caso_id)
        if produto_canonico_id is None:
            candidatos = _carregar_fila(db, cliente_caso_id)
            candidatos = [i for i in candidatos if i.canonico_id is None]
        else:
            candidatos = _carregar_fila(db, cliente_caso_id, produto_canonico_id=produto_canonico_id)
        do_grupo = [i for i in candidatos if _assinatura(i) == alvo]
        pagina = do_grupo[offset : offset + limit]
        notas = {
            nota_id: (numero, chave, emissao)
            for nota_id, numero, chave, emissao in db.query(
                Nota.id, Nota.numero, Nota.chave_acesso, Nota.data_emissao
            )
            .filter(Nota.id.in_({i.nota_id for i in pagina}))
            .all()
        } if pagina else {}
        resposta = []
        for i in pagina:
            numero, chave, emissao = notas.get(i.nota_id, (None, None, None))
            resposta.append(
                {
                    "item_id": i.item_id,
                    "nota_id": i.nota_id,
                    "numero_nota": numero,
                    "chave_acesso": chave,
                    "data_emissao": emissao.isoformat() if emissao else None,
                    "descricao_original": i.descricao,
                    "unidade": i.unidade,
                    "quantidade": _txt(i.quantidade),
                    "valor_total": _txt(i.valor_total),
                    "motivo_codigo": i.motivo_codigo,
                    "motivo_conversao": i.motivo_conversao,
                    "fator_sugerido": _txt(i.fator_sugerido),
                    "unidade_sugerida": i.unidade_sugerida,
                    "confianca_sugestao": i.confianca,
                    "evidencia_sugestao": i.evidencia,
                    "peso_lido_kg": _txt(i.peso_lido_kg),
                }
            )
        return {
            "cliente_caso_id": cliente_caso_id,
            "assinatura": _dict_assinatura(alvo),
            "total": len(do_grupo),
            "itens": resposta,
        }
    finally:
        db.close()


@router.get("/quantidade/estado-recalculo")
def estado_recalculo(
    cliente_caso_id: int,
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """Estado leve do recálculo do caso, para a tela saber quando recarregar a
    fila depois de gravar uma regra: `recalculando` (trava tomada ou marca
    "sujo") e `calculado_em` (horário do último cálculo gravado, o mesmo em
    todas as linhas do caso). Recálculo só enfileirado ainda não aparece em
    `recalculando`: quem espera compara `calculado_em` com o de antes."""
    db: Session = SessionLocal()
    try:
        _exigir_caso(db, cliente_caso_id)
        calculado_em = (
            db.query(func.max(ContagemItem.calculado_em))
            .filter(ContagemItem.cliente_caso_id == cliente_caso_id)
            .scalar()
        )
        return {
            "cliente_caso_id": cliente_caso_id,
            "recalculando": trava_contagem.recalculo_pendente(cliente_caso_id),
            "calculado_em": calculado_em.isoformat() if calculado_em is not None else None,
            "ultima_falha": trava_contagem.ultima_falha(cliente_caso_id),
        }
    finally:
        db.close()


# ----------------------------------------------------------------------- regras


@router.get("/regras")
def listar_regras(
    cliente_caso_id: int,
    ativas: Optional[bool] = None,
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """Regras de conversão do caso, da mais nova para a mais antiga. `ativas`
    omitido = todas; true/false filtra."""
    db: Session = SessionLocal()
    try:
        _exigir_caso(db, cliente_caso_id)
        query = db.query(RegraConversao).filter(RegraConversao.cliente_caso_id == cliente_caso_id)
        if ativas is not None:
            query = query.filter(RegraConversao.ativa.is_(ativas))
        total = query.count()
        regras = query.order_by(RegraConversao.id.desc()).offset(offset).limit(limit).all()
        return {"cliente_caso_id": cliente_caso_id, "total": total, "itens": _serializar_regras(db, regras)}
    finally:
        db.close()


def _efetiva(situacao: Optional[str], convertida, descontada):
    if situacao in ("entrou", "saiu"):
        return convertida
    if situacao == "devolucao_descontada":
        return descontada
    return None


def _estado(situacao, motivo_codigo, unidade, quantidade, canonico) -> tuple:
    return (situacao, motivo_codigo, unidade, quantidade, canonico)


def _quantidades(registros: dict[tuple, dict]) -> dict:
    """Entradas, devoluções e vendas por (canônico, unidade final)."""
    totais: dict[tuple, dict] = {}
    for (canonico, unidade, situacao), quantidade in registros.items():
        campo = {"entrou": "entradas_brutas", "devolucao_descontada": "devolucoes_compra", "saiu": "vendas"}[situacao]
        totais.setdefault((canonico, unidade), {"entradas_brutas": _ZERO, "devolucoes_compra": _ZERO, "vendas": _ZERO})[
            campo
        ] += quantidade
    return totais


def _texto_totais(valores: Optional[dict]) -> dict:
    valores = valores or {"entradas_brutas": _ZERO, "devolucoes_compra": _ZERO, "vendas": _ZERO}
    return {
        "entradas_brutas": str(valores["entradas_brutas"]),
        "devolucoes_compra": str(valores["devolucoes_compra"]),
        "vendas": str(valores["vendas"]),
        "liquido": str(valores["entradas_brutas"] - valores["devolucoes_compra"]),
    }


def _aviso_da_previa(cliente_caso_id: int) -> Optional[str]:
    """Texto quando a contagem gravada (base da comparação) pode estar
    desatualizada: recálculo em andamento/pendente ou última falha."""
    avisos = []
    if trava_contagem.recalculo_pendente(cliente_caso_id):
        avisos.append(
            "Há um recálculo da contagem em andamento ou pendente neste caso: a comparação usa a "
            "contagem gravada, que pode estar desatualizada."
        )
    falha = trava_contagem.ultima_falha(cliente_caso_id)
    if falha:
        avisos.append(
            f"O último recálculo da contagem falhou ({falha.get('texto')}): a comparação usa a contagem "
            "gravada, que pode estar desatualizada."
        )
    return " ".join(avisos) or None


@router.post("/regras/previa")
def previa_regra(
    entrada: PreviaEntrada,
    limite_amostra: int = Query(50, ge=1, le=MAX_AMOSTRA_PREVIA),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Prévia de uma regra, SEM gravar nada: calcula o caso em memória com as
    regras ativas mais a hipotética e compara com a `contagem_itens` atual. A
    hipotética recebe um id maior que o de qualquer regra existente, para vencer
    o desempate (maior id) como a regra gravada venceria. `substitui_regra_id`
    tira essa regra das ativas (prévia de alteração). Quantidades quantizadas
    em 4 casas (como o motor grava) antes de comparar e somar. Devolve `itens_alterados` (total) e `amostra` (até
    `limite_amostra`, 200 no máximo) com o estado de/para de cada item,
    `itens_com_a_regra` (itens em que a regra seria a aplicada), o resumo
    (`entram_na_conta`, `saem_da_conta`, `mudam_quantidade`) e `totais` por
    produto e unidade final antes e depois, só dos pares tocados por itens que
    mudam. Itens ainda sem linha de contagem ficam de fora
    (`itens_sem_calculo`). `aviso` quando o caso tem recálculo em andamento ou
    pendente, ou a última falha de recálculo (a comparação é com a contagem
    gravada, que pode estar desatualizada). Quantidades como string (Decimal).
    """
    _validar_campos(entrada)
    db: Session = SessionLocal()
    try:
        _exigir_caso(db, entrada.cliente_caso_id)
        _validar_referencias(db, entrada.cliente_caso_id, entrada)
        valores = _valores_da_regra(entrada)
        substituida: Optional[int] = None
        if entrada.substitui_regra_id is not None:
            antiga = db.get(RegraConversao, entrada.substitui_regra_id)
            if antiga is None:
                raise HTTPException(status_code=404, detail="Regra a substituir não encontrada.")
            if antiga.cliente_caso_id != entrada.cliente_caso_id:
                raise HTTPException(status_code=422, detail="A regra a substituir não pertence ao caso informado.")
            substituida = antiga.id
        hipotetica_id = (db.query(func.max(RegraConversao.id)).scalar() or 0) + 1
        hipotetica = RegraAplicavel(
            id=hipotetica_id,
            escopo=valores["escopo"],
            unidade_alvo=valores["unidade_alvo"],
            familia_unidade=valores["familia_unidade"],
            contador=valores["contador"],
            contador_modo=valores["contador_modo"],
            origem_peso=valores["origem_peso"],
            peso_kg_fixo=valores["peso_kg_fixo"],
            unidades_por_embalagem=valores["unidades_por_embalagem"],
            usar_contador=valores["usar_contador"],
            item_nota_id=valores["item_nota_id"],
            produto_canonico_id=valores["produto_canonico_id"],
        )
        ativas = [r for r in carregar_regras_ativas(db, entrada.cliente_caso_id) if r.id != substituida]
        linhas = calcular_linhas(
            db,
            entrada.cliente_caso_id,
            regras=[*ativas, hipotetica],
            atribuir_marcas_antes=False,
        )
        atuais = {
            r.item_nota_id: r
            for r in db.query(ContagemItem).filter(ContagemItem.cliente_caso_id == entrada.cliente_caso_id).all()
        }

        sem_calculo = 0
        alterados: list[tuple] = []
        antes_reg: dict[tuple, Decimal] = defaultdict(lambda: _ZERO)
        depois_reg: dict[tuple, Decimal] = defaultdict(lambda: _ZERO)
        com_a_regra = 0
        resumo = {"entram_na_conta": 0, "saem_da_conta": 0, "mudam_quantidade": 0}
        em_conta = ("entrou", "saiu", "devolucao_descontada")
        pares_tocados: set[tuple] = set()
        for linha in linhas:
            atual = atuais.get(linha.item.id)
            if atual is None:
                sem_calculo += 1
                continue
            if linha.regra_conversao_id == hipotetica_id:
                com_a_regra += 1
            q_antes = quantizar_quantidade(
                _efetiva(atual.situacao, atual.quantidade_convertida, atual.quantidade_descontada)
            )
            q_depois = quantizar_quantidade(
                _efetiva(linha.situacao, linha.quantidade_convertida, linha.quantidade_descontada)
            )
            if atual.situacao in em_conta and q_antes is not None and atual.unidade_final:
                antes_reg[(atual.produto_canonico_id, atual.unidade_final, atual.situacao)] += Decimal(q_antes)
            if linha.situacao in em_conta and q_depois is not None and linha.unidade_final:
                depois_reg[(linha.produto_canonico_efetivo, linha.unidade_final, linha.situacao)] += Decimal(q_depois)
            antes = _estado(atual.situacao, atual.motivo_codigo, atual.unidade_final, q_antes, atual.produto_canonico_id)
            depois = _estado(
                linha.situacao, linha.motivo_codigo, linha.unidade_final, q_depois, linha.produto_canonico_efetivo
            )
            if antes == depois:
                continue
            alterados.append((linha, atual, q_antes, q_depois))
            if atual.situacao not in em_conta and linha.situacao in em_conta:
                resumo["entram_na_conta"] += 1
            elif atual.situacao in em_conta and linha.situacao not in em_conta:
                resumo["saem_da_conta"] += 1
            else:
                resumo["mudam_quantidade"] += 1
            if atual.unidade_final:
                pares_tocados.add((atual.produto_canonico_id, atual.unidade_final))
            if linha.unidade_final:
                pares_tocados.add((linha.produto_canonico_efetivo, linha.unidade_final))

        totais_antes, totais_depois = _quantidades(antes_reg), _quantidades(depois_reg)
        nomes = _canonicos_dos_grupos(db, (par[0] for par in pares_tocados))
        totais = [
            {
                "produto_canonico_id": canonico,
                "produto": nomes[canonico][0] if canonico in nomes else None,
                "unidade": unidade,
                "antes": _texto_totais(totais_antes.get((canonico, unidade))),
                "depois": _texto_totais(totais_depois.get((canonico, unidade))),
            }
            for canonico, unidade in sorted(pares_tocados, key=lambda p: (p[0] is None, p[0] or 0, p[1]))
        ]

        notas = (
            {
                nota_id: numero
                for nota_id, numero in db.query(Nota.id, Nota.numero)
                .filter(Nota.id.in_({l.nota.id for l, *_ in alterados[:limite_amostra]}))
                .all()
            }
            if alterados
            else {}
        )
        amostra = []
        for linha, atual, q_antes, q_depois in alterados[:limite_amostra]:
            amostra.append(
                {
                    "item_id": linha.item.id,
                    "nota_id": linha.nota.id,
                    "numero_nota": notas.get(linha.nota.id),
                    "descricao_original": linha.item.descricao_original,
                    "unidade": linha.item.unidade,
                    "quantidade": _txt(linha.item.quantidade),
                    "de": {
                        "situacao": atual.situacao,
                        "motivo_codigo": atual.motivo_codigo,
                        "quantidade": _txt(q_antes),
                        "unidade_final": atual.unidade_final,
                        "fator": _txt(atual.fator),
                    },
                    "para": {
                        "situacao": linha.situacao,
                        "motivo_codigo": linha.motivo_codigo,
                        "quantidade": _txt(q_depois),
                        "unidade_final": linha.unidade_final,
                        "fator": _txt(linha.conversao.fator if isinstance(linha.conversao, Conversao) else None),
                        "fator_descricao": linha.fator_descricao,
                        "regra_conversao_id": (
                            None if linha.regra_conversao_id == hipotetica_id else linha.regra_conversao_id
                        ),
                        "aplicada_a_regra_da_previa": linha.regra_conversao_id == hipotetica_id,
                    },
                }
            )
        return {
            "cliente_caso_id": entrada.cliente_caso_id,
            "aviso": _aviso_da_previa(entrada.cliente_caso_id),
            "itens_alterados": len(alterados),
            "itens_com_a_regra": com_a_regra,
            "itens_sem_calculo": sem_calculo,
            "resumo": resumo,
            "amostra": amostra,
            "totais": totais,
        }
    finally:
        db.rollback()  # a prévia nunca grava
        db.close()


@router.post("/regras", status_code=201)
def criar_regra(
    entrada: RegraEntrada,
    usuario: Usuario = Depends(requer_administrador),
):
    """Cria uma regra de conversão (administrador). 409 se já há regra ativa
    idêntica no caso. Grava o log `regra_conversao_criada` e enfileira o
    recálculo do caso."""
    _validar_campos(entrada)
    db: Session = SessionLocal()
    try:
        _travar_caso(db, entrada.cliente_caso_id)
        _validar_referencias(db, entrada.cliente_caso_id, entrada, travar=True)
        _recusar_duplicada(db, entrada.cliente_caso_id, _valores_da_regra(entrada))
        regra = RegraConversao(
            cliente_caso_id=entrada.cliente_caso_id,
            ativa=True,
            criado_por_id=usuario.id,
            criado_em=datetime.utcnow(),
            **_valores_da_regra(entrada),
        )
        db.add(regra)
        db.flush()
        _log(db, usuario, "regra_conversao_criada", regra)
        db.commit()
        resposta = _serializar_regras(db, [regra])[0]
    finally:
        db.close()
    _disparar_recalculo([entrada.cliente_caso_id])
    return resposta


def _regra_travada(db: Session, regra_id: int) -> Optional[RegraConversao]:
    """A regra relida do banco com `SELECT ... FOR UPDATE` (e não do cache da
    sessão): quem chegou depois vê o `ativa` já gravado por quem chegou antes.
    Ordem das travas, igual em todas as escritas: PRIMEIRO o caso
    (`_travar_caso`), depois a regra, depois o canônico. Quem só tem o id da
    regra descobre o caso com uma leitura simples e a encerra (`rollback`) antes
    de travar. Ordem única evita ciclo com as travas S de FK do recálculo."""
    return db.query(RegraConversao).filter(RegraConversao.id == regra_id).with_for_update().populate_existing().first()


def _caso_da_regra(db: Session, regra_id: int) -> int:
    """Caso da regra (404 se não existe), lido sem trava e com a transação
    encerrada em seguida, para o caso ser travado antes da regra."""
    linha = db.query(RegraConversao.cliente_caso_id).filter(RegraConversao.id == regra_id).first()
    db.rollback()
    if linha is None:
        raise HTTPException(status_code=404, detail="Regra não encontrada.")
    return linha[0]


@router.post("/regras/{regra_id}/alterar")
def alterar_regra(
    regra_id: int,
    entrada: RegraAlteracao,
    usuario: Usuario = Depends(requer_administrador),
):
    """Altera uma regra (administrador): desativa a antiga e cria a nova com
    `substitui_regra_id`, na mesma transação. O caso é o da regra antiga.
    A regra antiga é travada (`FOR UPDATE`) e relida: duas alterações
    concorrentes não geram duas sucessoras (a segunda recebe 409). 409 também
    se a regra já está inativa ou se já há outra regra ativa idêntica à nova.
    Log `regra_conversao_alterada`."""
    _validar_campos(entrada)
    db: Session = SessionLocal()
    try:
        caso_id = _caso_da_regra(db, regra_id)
        _travar_caso(db, caso_id)
        antiga = _regra_travada(db, regra_id)
        if antiga is None:
            raise HTTPException(status_code=404, detail="Regra não encontrada.")
        if not antiga.ativa:
            raise HTTPException(status_code=409, detail="A regra já está desativada.")
        _validar_referencias(db, caso_id, entrada, travar=True)
        _recusar_duplicada(db, caso_id, _valores_da_regra(entrada), ignorar_id=antiga.id)
        agora = datetime.utcnow()
        antiga.ativa = False
        antiga.desativada_por_id = usuario.id
        antiga.desativada_em = agora
        nova = RegraConversao(
            cliente_caso_id=caso_id,
            ativa=True,
            substitui_regra_id=antiga.id,
            criado_por_id=usuario.id,
            criado_em=agora,
            **_valores_da_regra(entrada),
        )
        db.add(nova)
        db.flush()
        _log(db, usuario, "regra_conversao_alterada", nova, regra_antiga_id=antiga.id)
        db.commit()
        resposta = _serializar_regras(db, [nova])[0]
    finally:
        db.close()
    _disparar_recalculo([caso_id])
    return resposta


@router.post("/regras/{regra_id}/desativar")
def desativar_regra(
    regra_id: int,
    usuario: Usuario = Depends(requer_administrador),
):
    """Desativa uma regra (administrador): é o "desfazer", a regra nunca é
    apagada. 409 se já estava inativa. Log `regra_conversao_desativada`."""
    db: Session = SessionLocal()
    try:
        _travar_caso(db, _caso_da_regra(db, regra_id))
        regra = _regra_travada(db, regra_id)
        if regra is None:
            raise HTTPException(status_code=404, detail="Regra não encontrada.")
        if not regra.ativa:
            raise HTTPException(status_code=409, detail="A regra já está desativada.")
        regra.ativa = False
        regra.desativada_por_id = usuario.id
        regra.desativada_em = datetime.utcnow()
        _log(db, usuario, "regra_conversao_desativada", regra)
        db.commit()
        caso_id = regra.cliente_caso_id
        resposta = _serializar_regras(db, [regra])[0]
    finally:
        db.close()
    _disparar_recalculo([caso_id])
    return resposta


# ---------------------------------------------------------- confirmar em lote


def _candidatos_de_regra(
    familia: Optional[str], contador: Optional[int], fator: Decimal, unidade: str, peso_lido: Optional[Decimal]
) -> list[dict]:
    """Campos de regra (sem escopo/ids) que, em tese, reproduzem o fator
    sugerido, do mais geral para o mais específico. A escolha final é do
    chamador, que confere cada candidato com `aplicar_regra`. `fixo` marca o
    candidato que depende de um número só desta assinatura (peso fixo)."""
    quilo = bool(familia) and familia in _UNIDADES_QUILO
    modo = "exato" if contador else "sem"
    base = {"contador_modo": modo, "contador": contador if contador else None}
    candidatos: list[dict] = []

    def _com(origem: str, peso: Optional[Decimal], n: Optional[Decimal], fixo: bool) -> None:
        campos = {**base, "origem_peso": origem, "peso_kg_fixo": peso, "usar_contador": False,
                  "unidades_por_embalagem": None, "fixo": fixo}
        if n is not None:
            if n < 1 or n != n.to_integral_value():
                return  # n é número de unidades: só inteiro (senão, peso fixo ou ignora)
            if contador and n == contador:
                campos["usar_contador"] = True
            elif n != 1:
                campos["unidades_por_embalagem"] = n
        candidatos.append(campos)

    if unidade == "KG":
        if quilo:
            _com("nenhum", None, None, False)
        else:
            if peso_lido:
                n = (fator / peso_lido).quantize(_SEIS_CASAS)
                if (n * peso_lido).quantize(_SEIS_CASAS) == fator.quantize(_SEIS_CASAS):
                    _com("descricao", None, n, False)
            _com("fixo", fator, None, True)
    elif quilo:
        if peso_lido and (Decimal(1) / peso_lido).quantize(_SEIS_CASAS) == fator.quantize(_SEIS_CASAS):
            _com("descricao", None, None, False)
        if fator > 0:
            _com("fixo", (Decimal(1) / fator).quantize(_SEIS_CASAS), None, True)
    else:
        _com("nenhum", None, fator.quantize(_SEIS_CASAS), False)
    return candidatos


def _confere(regra: RegraAplicavel, itens: list[_ItemFila], fator: Decimal, unidade: str) -> bool:
    for i in itens:
        resultado = aplicar_regra(regra, i.unidade, i.quantidade, i.descricao)
        if not isinstance(resultado, Conversao) or resultado.unidade != unidade:
            return False
        if resultado.fator.quantize(_SEIS_CASAS) != fator.quantize(_SEIS_CASAS):
            return False
    return True


def _compativel(familia: str, modo: str, contador: Optional[int], unidade: Optional[str]) -> bool:
    if _unidade_base(unidade) != familia:
        return False
    colado = _contador_colado(unidade)
    if modo == "exato":
        return colado is not None and colado == contador
    return colado is None or colado == 1


def _itens_atingidos(
    db: Session,
    cliente_caso_id: int,
    canonico_id: int,
    familia: str,
    modo: str,
    contador: Optional[int],
    ids_do_grupo: set[int],
) -> tuple[int, int]:
    """(itens já calculados que a regra de produto passaria a sobrepor, itens
    de OUTROS grupos da fila que ela atingiria) entre os itens do mesmo
    canônico e da mesma família/contador, fora do grupo."""
    linhas = (
        db.query(ItemNota.id, ItemNota.unidade, ContagemItem.origem_fator, ContagemItem.motivo_codigo)
        .join(ContagemItem, ContagemItem.item_nota_id == ItemNota.id)
        .filter(
            ContagemItem.cliente_caso_id == cliente_caso_id,
            # o canônico efetivo também vale: a devolução sem canônico que ficou na fila
            # (ou foi reconvertida) com o canônico da compra seria atingida pela regra
            or_(ItemNota.produto_canonico_id == canonico_id, ContagemItem.produto_canonico_id == canonico_id),
        )
        .all()
    )
    ja_calculados = outros_na_fila = 0
    for item_id, unidade, origem, codigo in linhas:
        if item_id in ids_do_grupo or not _compativel(familia, modo, contador, unidade):
            continue
        if codigo in motivos.CODIGOS_AGUARDANDO_QUANTIDADE:
            outros_na_fila += 1
        elif origem is not None:
            ja_calculados += 1
    return ja_calculados, outros_na_fila


def _ignorada(assinatura: _Assinatura, motivo: str) -> dict:
    return {"assinatura": _dict_assinatura(assinatura), "motivo": motivo}


@router.post("/quantidade/confirmar-lote")
def confirmar_em_lote(
    entrada: ConfirmarLoteEntrada,
    usuario: Usuario = Depends(requer_administrador),
):
    """
    Confirma em lote as sugestões MÉDIAS dos grupos informados (até 50 grupos
    e 500 itens no total, senão 422; administrador). Só entra grupo da fila com
    sugestão média única (todos os itens com o mesmo fator, unidade e
    confiança média): grupo com canônico vira UMA regra `produto_unidade`,
    grupo sem canônico vira uma regra `item` por item. Cada regra criada é
    conferida com o cálculo antes de gravar (tem de reproduzir o fator
    sugerido em todos os itens do grupo). Grupo mista, baixa, ausente da fila,
    sem unidade comercial ou cuja regra de produto sobreporia itens fora do
    grupo vai para `ignoradas` com o motivo (use Criar regra com prévia).
    Um log `regra_conversao_criada` por regra e o recálculo do caso depois do
    commit. Devolve `criadas` (regra, assinatura, itens) e `ignoradas`.
    """
    db: Session = SessionLocal()
    try:
        _travar_caso(db, entrada.cliente_caso_id)
        fila = _agrupar(_carregar_fila(db, entrada.cliente_caso_id))
        unidades_de_contagem = _canonicos_dos_grupos(db, (c[3] for c in fila))
        chaves = []
        for assinatura in entrada.grupos:
            chave = _assinatura_de(assinatura)
            if chave not in chaves:
                chaves.append(chave)
        total_itens = sum(len(fila[c].itens) for c in chaves if c in fila)
        if total_itens > MAX_ITENS_LOTE:
            raise HTTPException(
                status_code=422,
                detail=f"Os grupos somam {total_itens} itens, acima do limite de {MAX_ITENS_LOTE} por lote.",
            )

        criadas: list[dict] = []
        ignoradas: list[dict] = []
        regras_novas: list[tuple[RegraConversao, tuple, int]] = []
        for chave in chaves:
            grupo = fila.get(chave)
            if grupo is None:
                ignoradas.append(_ignorada(chave, "Grupo não está mais na fila (recalcule ou atualize a tela)."))
                continue
            representante = grupo.sugestao_unica()
            if grupo.mista:
                ignoradas.append(_ignorada(chave, "Sugestão mista: os itens do grupo têm sugestões diferentes."))
                continue
            if representante is None:
                ignoradas.append(_ignorada(chave, "Grupo sem sugestão."))
                continue
            if representante.confianca != "media":
                ignoradas.append(_ignorada(chave, "Só sugestões de confiança média são confirmadas em lote."))
                continue
            fator = Decimal(representante.fator_sugerido)
            unidade = representante.unidade_sugerida
            if unidade not in UNIDADES_ALVO or fator <= 0:
                ignoradas.append(_ignorada(chave, "Sugestão com fator ou unidade inválidos."))
                continue
            familia, contador, peso_txt, canonico_id = chave
            peso_lido = Decimal(peso_txt) if peso_txt is not None else None
            # A unidade de contagem ATUAL do canônico (KG sem canônico) manda, não só a
            # unidade sugerida quando a fila foi calculada.
            unidade_atual = unidades_de_contagem.get(canonico_id, (None, "KG"))[1]
            if unidade != unidade_atual:
                ignoradas.append(
                    _ignorada(
                        chave,
                        f"A sugestão é em {unidade}, mas o produto conta em {unidade_atual}: "
                        "recalcule ou atualize a tela.",
                    )
                )
                continue

            if canonico_id is not None:
                regra, motivo = _regra_de_produto(
                    db, entrada.cliente_caso_id, grupo, canonico_id, familia, contador, fator, unidade, peso_lido
                )
                if regra is None:
                    ignoradas.append(_ignorada(chave, motivo))
                    continue
                existente = _regra_ativa_igual(db, entrada.cliente_caso_id, regra)
                if existente is not None:
                    ignoradas.append(_ignorada(chave, f"Já existe uma regra ativa idêntica (#{existente})."))
                    continue
                regras_novas.append((regra, chave, len(grupo.itens)))
            else:
                regras, motivo = _regras_de_itens(entrada.cliente_caso_id, grupo, familia, fator, unidade)
                if regras is None:
                    ignoradas.append(_ignorada(chave, motivo))
                    continue
                for regra in regras:
                    existente = _regra_ativa_igual(db, entrada.cliente_caso_id, regra)
                    if existente is not None:
                        ignoradas.append(_ignorada(chave, f"Já existe uma regra ativa idêntica (#{existente})."))
                        continue
                    regras_novas.append((regra, chave, 1))

        agora = datetime.utcnow()
        for regra, _, _ in regras_novas:
            regra.cliente_caso_id = entrada.cliente_caso_id
            regra.ativa = True
            regra.criado_por_id = usuario.id
            regra.criado_em = agora
            db.add(regra)
        db.flush()
        for regra, chave, _ in regras_novas:
            _log(db, usuario, "regra_conversao_criada", regra, origem="confirmar_lote")
        db.commit()
        serializadas = _serializar_regras(db, [r for r, _, _ in regras_novas])
        for (regra, chave, itens), dados in zip(regras_novas, serializadas):
            criadas.append({"regra": dados, "assinatura": _dict_assinatura(chave), "itens": itens})
        caso_id = entrada.cliente_caso_id
    finally:
        db.close()
    if criadas:
        _disparar_recalculo([caso_id])
    return {
        "cliente_caso_id": caso_id,
        "criadas": criadas,
        "ignoradas": ignoradas,
        "itens_confirmados": sum(c["itens"] for c in criadas),
    }


def _regra_de_produto(
    db: Session,
    cliente_caso_id: int,
    grupo: _Grupo,
    canonico_id: int,
    familia: Optional[str],
    contador: Optional[int],
    fator: Decimal,
    unidade: str,
    peso_lido: Optional[Decimal],
) -> tuple[Optional[RegraConversao], str]:
    """Regra `produto_unidade` que reproduz a sugestão do grupo, ou (None,
    motivo). Não adiciona nada à sessão. Uma regra de produto vale para TODOS os
    itens do canônico com a mesma família e contador: se ela atingiria itens de
    outros grupos da fila ou itens já calculados, o grupo vai para `ignoradas`
    (use Criar regra com prévia), seja qual for a origem do peso."""
    if not familia:
        return None, "Grupo sem unidade comercial: crie a regra manualmente."
    ids_do_grupo = {i.item_id for i in grupo.itens}
    modo = "exato" if contador else "sem"
    ja_calculados, outros_na_fila = _itens_atingidos(
        db, cliente_caso_id, canonico_id, familia, modo, contador, ids_do_grupo
    )
    if ja_calculados or outros_na_fila:
        return None, (
            f"atingiria {ja_calculados + outros_na_fila} itens de outros grupos; use Criar regra com prévia"
        )
    for candidato in _candidatos_de_regra(familia, contador, fator, unidade, peso_lido):
        campos = {k: v for k, v in candidato.items() if k != "fixo"}
        regra = RegraConversao(
            escopo="produto_unidade",
            produto_canonico_id=canonico_id,
            familia_unidade=familia,
            unidade_alvo=unidade,
            observacao="Confirmada em lote a partir da sugestão do sistema",
            **campos,
        )
        try:
            validar_regra(
                escopo=regra.escopo,
                unidade_alvo=regra.unidade_alvo,
                familia_unidade=regra.familia_unidade,
                contador=regra.contador,
                contador_modo=regra.contador_modo,
                origem_peso=regra.origem_peso,
                peso_kg_fixo=regra.peso_kg_fixo,
                unidades_por_embalagem=regra.unidades_por_embalagem,
                usar_contador=regra.usar_contador,
                item_nota_id=None,
                produto_canonico_id=canonico_id,
            )
        except ValueError:
            continue
        if _confere(_regra_aplicavel(regra, id_=ID_REGRA_HIPOTETICA), grupo.itens, fator, unidade):
            return regra, ""
    return None, "Não foi possível derivar uma regra de produto que reproduza a sugestão em todos os itens do grupo."


def _regras_de_itens(
    cliente_caso_id: int, grupo: _Grupo, familia: Optional[str], fator: Decimal, unidade: str
) -> tuple[Optional[list[RegraConversao]], str]:
    """Uma regra `item` por item do grupo (grupo sem canônico), com o fator
    sugerido fixo. Ou (None, motivo) se alguma não reproduzir a sugestão."""
    quilo = bool(familia) and familia in _UNIDADES_QUILO
    regras: list[RegraConversao] = []
    for item in grupo.itens:
        campos: dict = {"origem_peso": "nenhum", "peso_kg_fixo": None, "unidades_por_embalagem": None}
        if unidade == "KG":
            if not quilo:
                campos.update(origem_peso="fixo", peso_kg_fixo=fator)
        elif quilo:
            campos.update(origem_peso="fixo", peso_kg_fixo=(Decimal(1) / fator).quantize(_SEIS_CASAS))
        elif fator != 1:
            if fator < 1 or fator != fator.to_integral_value():
                return None, "Fator não inteiro: o lote só aceita número inteiro de unidades por embalagem."
            campos.update(unidades_por_embalagem=fator)
        regra = RegraConversao(
            escopo="item",
            item_nota_id=item.item_id,
            familia_unidade=familia,
            unidade_alvo=unidade,
            contador_modo="qualquer",
            usar_contador=False,
            observacao="Confirmada em lote a partir da sugestão do sistema",
            **campos,
        )
        try:
            validar_regra(
                escopo="item",
                unidade_alvo=unidade,
                familia_unidade=familia,
                contador_modo="qualquer",
                origem_peso=regra.origem_peso,
                peso_kg_fixo=regra.peso_kg_fixo,
                unidades_por_embalagem=regra.unidades_por_embalagem,
                item_nota_id=item.item_id,
            )
        except ValueError as exc:
            return None, str(exc)
        if not _confere(_regra_aplicavel(regra, id_=ID_REGRA_HIPOTETICA), [item], fator, unidade):
            return None, "Não foi possível derivar uma regra de item que reproduza a sugestão."
        regras.append(regra)
    return regras, ""
