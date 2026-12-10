"""
Resumo da contagem por produto efetivo, unidade final e ano de emissão.

Usado pelo GET /api/contagem/resumo e pelo script pacote_conferencia. Lê só
`contagem_itens` (calculada por app/contagem/motor.py), sem regra de negócio.

Três quantidades por grupo, no critério do levantamento da SEFAZ, que conta a
devolução de compra como saída:
- `entradas_brutas`: itens 'entrou' (quantidade convertida);
- `devolucoes_compra`: itens 'devolucao_descontada' (quantidade descontada);
- `vendas`: itens 'saiu' (quantidade convertida).
O líquido continua sendo entradas brutas menos devoluções de compra. `bruto` e
`devolvido` repetem as duas primeiras (nomes antigos da API).

Itens na fila de normalização de quantidade (motivo em
`motivos.CODIGOS_AGUARDANDO_QUANTIDADE`) ficam fora da conta: cada linha do
produto traz `itens_aguardando_quantidade` (o mesmo número em todas as linhas
do canônico, no mesmo filtro) e `total_parcial` (há item da fila, então o
total do produto está incompleto).
"""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Optional, Sequence

from sqlalchemy.orm import Session

from app.contagem import motivos
from app.models.models import ContagemItem, Nota, ProdutoCanonico
from app.relatorios.exportacao_itens import filtrar_itens

NOME_SEM_PRODUTO = "Sem produto normalizado"

_ZERO = Decimal(0)


def _zerado() -> dict:
    return {"entradas_brutas": _ZERO, "devolucoes_compra": _ZERO, "vendas": _ZERO}


def _texto_quantidades(valores: dict) -> dict:
    entradas, devolucoes = valores["entradas_brutas"], valores["devolucoes_compra"]
    return {
        "entradas_brutas": str(entradas),
        "devolucoes_compra": str(devolucoes),
        "vendas": str(valores["vendas"]),
        "bruto": str(entradas),
        "devolvido": str(devolucoes),
        "liquido": str(entradas - devolucoes),
    }


def calcular_resumo(
    db: Session,
    *,
    cliente_caso_id: Optional[int] = None,
    cnpj: Optional[str] = None,
    data_inicio: Optional[date] = None,
    data_fim: Optional[date] = None,
    produto_canonico_id: Optional[int | Sequence[int]] = None,
) -> tuple[list[dict], int]:
    """(produtos, itens_sem_calculo). Cada produto traz as quantidades em
    `str` (Decimal, nunca float), `itens_fora` e `por_ano`. Itens sem linha de
    contagem (importados depois do último cálculo) só são contados em
    `itens_sem_calculo`. Uma devolução descontada conta no produto da COMPRA
    (o `produto_canonico_id` gravado pelo motor)."""
    query = filtrar_itens(
        db,
        cliente_caso_id=cliente_caso_id,
        cnpj=cnpj,
        data_inicio=data_inicio,
        data_fim=data_fim,
        produto_canonico_id=produto_canonico_id,
    ).with_entities(
        ProdutoCanonico.id,
        ProdutoCanonico.nome_canonico,
        ProdutoCanonico.marca,
        ContagemItem.unidade_final,
        ContagemItem.situacao,
        ContagemItem.quantidade_convertida,
        ContagemItem.quantidade_descontada,
        Nota.data_emissao,
        ContagemItem.motivo_codigo,
    )

    grupos: dict[tuple, dict] = {}
    aguardando: dict[Optional[int], int] = defaultdict(int)
    itens_sem_calculo = 0
    for (
        canonico_id, nome, marca, unidade, situacao, convertida, descontada, emissao, codigo
    ) in query.yield_per(5000):
        if situacao is None:
            itens_sem_calculo += 1
            continue
        chave = (canonico_id, unidade)
        grupo = grupos.get(chave)
        if grupo is None:
            grupo = grupos[chave] = {
                "produto_canonico_id": canonico_id,
                "produto": nome if canonico_id is not None else NOME_SEM_PRODUTO,
                "marca": marca,
                "unidade": unidade,
                "_total": _zerado(),
                "itens_fora": 0,
                "_anos": defaultdict(_zerado),
            }
        ano = emissao.year if emissao is not None else None
        if situacao == "entrou" and convertida is not None:
            campo, valor = "entradas_brutas", convertida
        elif situacao == "devolucao_descontada" and descontada is not None:
            campo, valor = "devolucoes_compra", descontada
        elif situacao == "saiu" and convertida is not None:
            campo, valor = "vendas", convertida
        else:
            campo, valor = None, None
        if campo is not None:
            grupo["_total"][campo] += valor
            grupo["_anos"][ano][campo] += valor
        elif situacao == "fora":
            grupo["itens_fora"] += 1
            if codigo in motivos.CODIGOS_AGUARDANDO_QUANTIDADE:
                aguardando[canonico_id] += 1
            grupo["_anos"][ano]  # garante o ano na lista mesmo só com itens fora

    produtos = []
    for grupo in grupos.values():
        total = grupo.pop("_total")
        anos = grupo.pop("_anos")
        produtos.append(
            {
                **grupo,
                **_texto_quantidades(total),
                "itens_aguardando_quantidade": aguardando.get(grupo["produto_canonico_id"], 0),
                "total_parcial": aguardando.get(grupo["produto_canonico_id"], 0) > 0,
                "por_ano": [
                    {"ano": ano, **_texto_quantidades(valores)}
                    for ano, valores in sorted(anos.items(), key=lambda par: (par[0] is None, par[0]))
                ],
            }
        )
    produtos.sort(key=lambda p: (p["produto_canonico_id"] is None, (p["produto"] or "").lower(), p["unidade"] or ""))
    return produtos, itens_sem_calculo
