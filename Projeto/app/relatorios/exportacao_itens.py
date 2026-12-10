"""
Exportação item a item da contagem (CSV e XLSX), para conferir onde a
contagem do sistema diverge de uma contagem externa.

Um gerador de linhas comum (`linhas_exportacao`) alimenta os dois formatos e
o GET /api/contagem/itens. Cada linha é um dict com as chaves de `COLUNAS`,
na ordem do cabeçalho.

CSV: UTF-8 com BOM (o Excel abre com acentos certos), separador ';', números
com vírgula decimal e fim de linha CRLF. Chave de acesso (44 dígitos), CNPJ,
GTIN e NCM são escritos como `="3521..."`: o Excel lê isso como fórmula que
devolve texto, então nem vira notação científica (a chave de 44 dígitos
perderia dígitos) nem perde zero à esquerda. O csv.writer coloca o campo entre
aspas e dobra as aspas internas, o que o Excel desfaz ao abrir. Quem lê o CSV
por programa deve tirar o `="..."` (o script conferir_contagem faz isso).
Texto livre que começa com `=`, `+`, `-` ou `@` ganha um apóstrofo na frente
(proteção contra injeção de fórmula: xProd vem de XML de terceiros).

XLSX (openpyxl, modo write-only para aguentar 100 mil linhas): os mesmos
campos de código como texto, quantidades e valores como número (Decimal),
cabeçalho em negrito, primeira linha congelada e autofiltro.
"""

import csv
import io
import json
import re
from datetime import date, timedelta
from decimal import Decimal
from typing import Iterable, Iterator, Optional, Sequence

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from sqlalchemy import case, false
from sqlalchemy.orm import Session, aliased

from app.models.models import (
    ClienteCaso,
    ContagemItem,
    ItemNota,
    Nota,
    NotaReferencia,
    ProdutoCanonico,
    TipoNota,
)

# (chave do dict, título do cabeçalho, tipo). Tipos: texto, codigo (texto que
# o Excel converteria em número), int, qtd, fator (6 casas), valor.
COLUNAS: list[tuple[str, str, str]] = [
    ("chave_acesso", "Chave de acesso", "codigo"),
    ("numero_nota", "Número da nota", "texto"),
    ("numero_item", "nItem", "int"),
    ("emitente_cnpj", "Emitente CNPJ", "codigo"),
    ("emitente_nome", "Emitente nome", "texto"),
    ("destinatario_cnpj", "Destinatário CNPJ", "codigo"),
    ("data_emissao", "Data de emissão", "texto"),
    ("tipo", "Tipo", "texto"),
    ("tp_nf", "tpNF", "int"),
    ("fin_nfe", "finNFe", "int"),
    ("natureza_operacao", "Natureza da operação", "texto"),
    ("cfop", "CFOP", "texto"),
    ("chaves_referenciadas", "Chaves refNFe", "codigo"),
    ("descricao_original", "xProd", "texto"),
    ("ncm", "NCM", "codigo"),
    ("cean", "cEAN", "codigo"),
    ("cean_trib", "cEANTrib", "codigo"),
    ("unidade", "uCom", "texto"),
    ("quantidade", "qCom", "qtd"),
    ("unidade_trib", "uTrib", "texto"),
    ("quantidade_trib", "qTrib", "qtd"),
    ("valor_total", "Valor (vProd)", "valor"),
    ("produto_normalizado", "Produto efetivo", "texto"),
    ("marca", "Marca", "texto"),
    ("marca_origem", "Origem da marca", "texto"),
    ("marca_evidencia", "Evidência da marca", "texto"),
    ("quantidade_convertida", "Quantidade convertida", "qtd"),
    ("unidade_final", "Unidade final", "texto"),
    ("fator_kg", "Fator (unidade final por unidade comercial)", "fator"),
    ("fator", "Fator (descrição)", "texto"),
    ("papel", "Papel", "texto"),
    ("situacao", "Situação", "texto"),
    ("motivo_codigo", "Código do motivo", "texto"),
    ("motivo", "Motivo", "texto"),
    ("quantidade_descontada", "Quantidade descontada", "qtd"),
    ("entrada_kg", "Entrada (unidade final)", "qtd"),
    ("devolucao_compra_kg", "Devolução de compra (unidade final)", "qtd"),
    ("venda_kg", "Venda (unidade final)", "qtd"),
    ("compra_chave", "Compra casada (chave)", "codigo"),
    ("compra_numero_item", "Compra casada (nItem)", "int"),
    ("alertas", "Alertas", "texto"),
    ("situacao_nota", "Situação da nota", "texto"),
    ("origem_fator", "Origem do fator", "texto"),
    ("regra_conversao_id", "Regra de conversão (id)", "int"),
    ("regra_escopo", "Escopo da regra", "texto"),
    ("motivo_conversao", "Motivo da conversão", "texto"),
    ("fator_sugerido", "Fator sugerido", "fator"),
    ("unidade_sugerida", "Unidade sugerida", "texto"),
    ("confianca_sugestao", "Confiança da sugestão", "texto"),
    ("evidencia_sugestao", "Evidência da sugestão", "texto"),
    ("unidade_contagem", "Unidade de contagem do produto", "texto"),
]

CABECALHO = [titulo for _, titulo, _ in COLUNAS]

_FORMULA = ("=", "+", "-", "@")
_CHUNK = 2000
_ROTULO_TIPO = {"entrada": "entrada", "saida": "saída"}


def _digitos(valor: Optional[str]) -> str:
    return "".join(ch for ch in (valor or "") if ch.isdigit())


def filtrar_itens(
    db: Session,
    *,
    cliente_caso_id: Optional[int] = None,
    cnpj: Optional[str] = None,
    data_inicio: Optional[date] = None,
    data_fim: Optional[date] = None,
    produto_canonico_id: Optional[int | Sequence[int]] = None,
    sentido: Optional[str] = None,
    situacao: Optional[str] = None,
    com_alerta: bool = False,
    item_ids: Optional[list[int]] = None,
):
    """Query base (ItemNota, Nota, ContagemItem|None, ProdutoCanonico|None,
    Nota da compra devolvida|None, ItemNota da compra devolvida|None) com os
    filtros da contagem. O ProdutoCanonico (e o filtro `produto_canonico_id`)
    de uma devolução descontada é o da compra devolvida. Período pela data de emissão, fim inclusivo (mesmo
    padrão de routes_notas._filtrar_notas); `cnpj` filtra pelo CNPJ do cliente
    do caso. `produto_canonico_id` aceita um id ou uma lista (vários produtos).
    `com_alerta` = só itens com alertas não vazios."""
    compra_item = aliased(ItemNota)
    compra_nota = aliased(Nota)
    # Produto efetivo = o gravado pelo motor em contagem_itens (o da COMPRA de
    # onde a devolução saiu, coalesce com o do próprio item; nas demais linhas,
    # o do próprio item). Item ainda sem linha de contagem usa o do item.
    canonico_efetivo = case(
        (ContagemItem.item_nota_id.is_(None), ItemNota.produto_canonico_id),
        else_=ContagemItem.produto_canonico_id,
    )
    query = (
        db.query(ItemNota, Nota, ContagemItem, ProdutoCanonico, compra_nota, compra_item)
        .join(Nota, Nota.id == ItemNota.nota_id)
        .outerjoin(ContagemItem, ContagemItem.item_nota_id == ItemNota.id)
        .outerjoin(compra_item, compra_item.id == ContagemItem.item_compra_id)
        .outerjoin(compra_nota, compra_nota.id == compra_item.nota_id)
        .outerjoin(ProdutoCanonico, ProdutoCanonico.id == canonico_efetivo)
    )
    if cliente_caso_id is not None:
        query = query.filter(Nota.cliente_caso_id == cliente_caso_id)
    if cnpj:
        query = query.join(ClienteCaso, ClienteCaso.id == Nota.cliente_caso_id).filter(
            ClienteCaso.cnpj_cliente == _digitos(cnpj)
        )
    if data_inicio is not None:
        query = query.filter(Nota.data_emissao >= data_inicio)
    if data_fim is not None:
        query = query.filter(Nota.data_emissao < data_fim + timedelta(days=1))
    if produto_canonico_id is not None:
        if isinstance(produto_canonico_id, int):
            query = query.filter(canonico_efetivo == produto_canonico_id)
        else:
            # Lista vazia = filtro que não devolve nada (nunca "sem filtro"):
            # quem pediu produtos e não informou nenhum não recebe tudo.
            ids = list(produto_canonico_id)
            query = query.filter(canonico_efetivo.in_(ids)) if ids else query.filter(false())
    if sentido is not None:
        query = query.filter(Nota.tipo == TipoNota(sentido))
    if situacao is not None:
        query = query.filter(ContagemItem.situacao == situacao)
    if com_alerta:
        # alertas é um JSON de lista: vazio = NULL, "" ou "[]"
        query = query.filter(
            ContagemItem.alertas.isnot(None), ContagemItem.alertas != "", ContagemItem.alertas != "[]"
        )
    if item_ids is not None:
        query = query.filter(ItemNota.id.in_(item_ids))
    return query.order_by(Nota.data_emissao, Nota.id, ItemNota.numero_item, ItemNota.id)


def _alertas_texto(alertas_json: Optional[str]) -> str:
    if not alertas_json:
        return ""
    try:
        lista = json.loads(alertas_json)
    except ValueError:
        return alertas_json
    return " | ".join(str(a) for a in lista)


def montar_linha(
    item: ItemNota,
    nota: Nota,
    contagem: Optional[ContagemItem],
    canonico: Optional[ProdutoCanonico],
    compra_nota: Optional[Nota],
    compra_item: Optional[ItemNota],
    referencias: Iterable[str],
) -> dict:
    tipo = getattr(nota.tipo, "value", nota.tipo)
    situacao_nota = getattr(nota.situacao, "value", nota.situacao)
    alertas = _alertas_texto(contagem.alertas) if contagem else ""
    if (
        contagem is not None
        and contagem.situacao == "devolucao_descontada"
        and compra_item is not None
        and item.produto_canonico_id is not None
        and compra_item.produto_canonico_id is not None
        and item.produto_canonico_id != compra_item.produto_canonico_id
    ):
        aviso = "produto normalizado da devolução difere do da compra devolvida (mostrado o da compra)"
        alertas = f"{alertas} | {aviso}" if alertas else aviso
    situacao = contagem.situacao if contagem else None
    convertida = contagem.quantidade_convertida if contagem else None
    descontada = contagem.quantidade_descontada if contagem else None
    casada = compra_nota is not None and compra_item is not None
    return {
        "chave_acesso": nota.chave_acesso,
        "numero_nota": nota.numero,
        "numero_item": item.numero_item,
        "emitente_cnpj": nota.emitente_cnpj,
        "emitente_nome": nota.emitente_nome,
        "destinatario_cnpj": nota.destinatario_cnpj,
        "data_emissao": nota.data_emissao.strftime("%d/%m/%Y") if nota.data_emissao else None,
        "tipo": _ROTULO_TIPO.get(tipo, tipo),
        "tp_nf": nota.tp_nf,
        "fin_nfe": nota.fin_nfe,
        "natureza_operacao": nota.natureza_operacao,
        "cfop": item.cfop,
        "chaves_referenciadas": " ".join(referencias),
        "descricao_original": item.descricao_original,
        "ncm": item.ncm,
        "cean": item.cean,
        "cean_trib": item.cean_trib,
        "unidade": item.unidade,
        "quantidade": item.quantidade,
        "unidade_trib": item.unidade_trib,
        "quantidade_trib": item.quantidade_trib,
        "valor_total": item.valor_total,
        "produto_normalizado": canonico.nome_canonico if canonico is not None else None,
        "marca": item.marca or (canonico.marca if canonico is not None else None),
        "marca_origem": item.marca_origem,
        "marca_evidencia": item.marca_evidencia,
        "quantidade_convertida": convertida,
        "unidade_final": contagem.unidade_final if contagem else None,
        "fator_kg": contagem.fator if contagem else None,
        "fator": contagem.fator_descricao if contagem else None,
        "papel": contagem.papel if contagem else None,
        "situacao": situacao,
        "motivo_codigo": contagem.motivo_codigo if contagem else None,
        "motivo": contagem.motivo if contagem else None,
        "quantidade_descontada": descontada,
        # Critério da SEFAZ: cada quantidade só na linha do seu papel, de modo
        # que a soma da coluna bate com o resumo (resumo_contagem.py).
        "entrada_kg": convertida if situacao == "entrou" else None,
        "devolucao_compra_kg": descontada if situacao == "devolucao_descontada" else None,
        "venda_kg": convertida if situacao == "saiu" else None,
        "compra_chave": compra_nota.chave_acesso if casada else None,
        "compra_numero_item": compra_item.numero_item if casada else None,
        "alertas": alertas,
        "situacao_nota": situacao_nota,
        "origem_fator": contagem.origem_fator if contagem else None,
        "regra_conversao_id": contagem.regra_conversao_id if contagem else None,
        "regra_escopo": contagem.regra_escopo if contagem else None,
        "motivo_conversao": contagem.motivo_conversao if contagem else None,
        "fator_sugerido": contagem.fator_sugerido if contagem else None,
        "unidade_sugerida": contagem.unidade_sugerida if contagem else None,
        "confianca_sugestao": contagem.confianca_sugestao if contagem else None,
        "evidencia_sugestao": contagem.evidencia_sugestao if contagem else None,
        "unidade_contagem": (canonico.unidade_contagem or "KG") if canonico is not None else "KG",
    }


def linhas_exportacao(db: Session, query) -> Iterator[dict]:
    """Percorre a query de `filtrar_itens` em blocos de `_CHUNK` itens e
    devolve uma linha-dict por item, na ordem da query.

    Sem `yield_per`/stream_results: no MySQL (pymysql) um cursor em streaming
    não aceita outra query na mesma conexão, e o bloco precisa carregar as
    referências (NotaReferencia) enquanto percorre os itens -- o driver
    descartava o resto do resultado e o arquivo saía cortado, sem aviso. Por
    isso primeiro lê só os ids na ordem da query (lista de inteiros, barata),
    depois materializa cada página por chave (`ItemNota.id IN (...)`), reordena
    pela posição original e só então busca as referências do bloco."""
    ids = [linha[0] for linha in query.with_entities(ItemNota.id).all()]
    tamanho = max(1, _CHUNK)
    base = query.order_by(None)
    for inicio in range(0, len(ids), tamanho):
        pagina_ids = ids[inicio : inicio + tamanho]
        posicao = {item_id: n for n, item_id in enumerate(pagina_ids)}
        registros = [tuple(r) for r in base.filter(ItemNota.id.in_(pagina_ids)).all()]
        registros.sort(key=lambda r: posicao[r[0].id])
        yield from _bloco(db, registros)


def _bloco(db: Session, registros: list) -> Iterator[dict]:
    nota_ids = {nota.id for _, nota, *_ in registros}
    referencias: dict[int, list[str]] = {}
    if nota_ids:
        for nota_id, chave in (
            db.query(NotaReferencia.nota_id, NotaReferencia.chave_referenciada)
            .filter(NotaReferencia.nota_id.in_(nota_ids))
            .order_by(NotaReferencia.id)
            .all()
        ):
            referencias.setdefault(nota_id, []).append(chave)
    for item, nota, contagem, canonico, compra_nota, compra_item in registros:
        yield montar_linha(
            item, nota, contagem, canonico, compra_nota, compra_item, referencias.get(nota.id, [])
        )


# --------------------------------------------------------------------- CSV


def _decimal_pt(valor: Decimal, tipo: str) -> str:
    if tipo == "valor":
        texto = format(valor.quantize(Decimal("0.01")), "f")
    else:
        texto = format(valor, "f")
        if "." in texto:
            texto = texto.rstrip("0").rstrip(".")
    return texto.replace(".", ",")


def _celula_csv(valor, tipo: str) -> str:
    if valor is None:
        return ""
    if isinstance(valor, Decimal):
        return _decimal_pt(valor, tipo)
    texto = str(valor)
    if texto == "":
        return ""
    if tipo == "codigo" and texto.isdigit():
        return f'="{texto}"'
    if tipo == "codigo" and re.fullmatch(r"\d+( \d+)+", texto):
        return f'="{texto}"'
    if texto[0] in _FORMULA:
        return "'" + texto
    return texto


def gerar_csv(linhas: Iterable[dict]) -> bytes:
    saida = io.StringIO()
    escritor = csv.writer(saida, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    escritor.writerow(CABECALHO)
    for linha in linhas:
        escritor.writerow([_celula_csv(linha.get(chave), tipo) for chave, _, tipo in COLUNAS])
    return saida.getvalue().encode("utf-8-sig")


# -------------------------------------------------------------------- XLSX


def gerar_xlsx(linhas: Iterable[dict]) -> bytes:
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Itens")
    ws.freeze_panes = "A2"
    for indice, (_, titulo, _) in enumerate(COLUNAS, start=1):
        ws.column_dimensions[get_column_letter(indice)].width = max(12, min(len(titulo) + 2, 40))

    negrito = Font(bold=True)
    cabecalho = []
    for titulo in CABECALHO:
        celula = WriteOnlyCell(ws, value=titulo)
        celula.font = negrito
        cabecalho.append(celula)
    ws.append(cabecalho)

    total = 0
    for linha in linhas:
        total += 1
        celulas = []
        for chave, _, tipo in COLUNAS:
            valor = linha.get(chave)
            if valor is None or valor == "":
                celulas.append(None)
                continue
            celula = WriteOnlyCell(ws, value=valor)
            if isinstance(valor, str):
                celula.data_type = "s"  # nunca fórmula, mesmo começando com "="
            elif tipo == "qtd":
                celula.number_format = "0.0000"
            elif tipo == "fator":
                celula.number_format = "0.000000"
            elif tipo == "valor":
                celula.number_format = "0.00"
            celulas.append(celula)
        ws.append(celulas)

    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLUNAS))}{total + 1}"
    saida = io.BytesIO()
    wb.save(saida)
    return saida.getvalue()


def serializar_json(linha: dict) -> dict:
    """Linha pronta para JSON: Decimal vira string (nunca float)."""
    return {chave: (str(valor) if isinstance(valor, Decimal) else valor) for chave, valor in linha.items()}
