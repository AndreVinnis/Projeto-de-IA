"""Rotas e colunas acrescentadas no retorno do escritório: listas de CFOP e de
itens fora, filtro com_alerta, vários produtos, colunas da exportação e
critério da SEFAZ (entradas brutas, devoluções de compra e vendas)."""

import io
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import openpyxl

from app.contagem.motor import recalcular_contagem
from app.models.models import ContagemItem, TipoNota
from app.relatorios.exportacao_itens import filtrar_itens
from tests.test_contagem_motor import CLIENTE, FORNECEDOR, _canonico, _compra, _devolucao, _nota
from tests.test_routes_contagem import _csv, cenario  # noqa: F401 (fixture)


def _cenario_extra(cenario):
    """Acrescenta ao cenário: duas compras com CFOP 5107 e uma com 5108 (fora
    da tabela), uma venda de 30 kg (2022) e um alerta na compra b."""
    s, caso, can = cenario.s, cenario.caso, cenario.can
    x1 = _compra(s, caso, [dict(quantidade=Decimal("5"), cfop="5107", descricao_original="PRODUTO X KG")],
                 data=datetime(2021, 10, 1), numero="x1")
    _compra(s, caso, [dict(quantidade=Decimal("6"), cfop="5107", descricao_original="PRODUTO X 2 KG")],
            data=datetime(2021, 10, 2), numero="x2")
    _compra(s, caso, [dict(quantidade=Decimal("7"), cfop="5108")], data=datetime(2021, 10, 3), numero="x3")
    _nota(s, caso, [dict(quantidade=Decimal("30"), produto_canonico_id=can.id, cfop="5102")],
          tipo=TipoNota.SAIDA, tp_nf=1, fin_nfe=1, emitente=CLIENTE, destinatario=FORNECEDOR,
          data=datetime(2022, 5, 1), numero="v")
    recalcular_contagem(s, caso.id)
    s.get(ContagemItem, cenario.b.itens_criados[0].id).alertas = '["preço fora da faixa"]'
    s.commit()
    return SimpleNamespace(x1=x1)


# ------------------------------------------------ listas para o escritório


def test_cfops_sem_categoria(client, cenario):
    extra = _cenario_extra(cenario)
    r = client.get("/api/contagem/cfops-sem-categoria", params={"cliente_caso_id": cenario.caso.id})
    assert r.status_code == 200
    lista = r.json()
    assert [(g["cfop"], g["itens"]) for g in lista] == [("5107", 2), ("5108", 1)]
    assert lista[0]["exemplo_chave"] == extra.x1.chave_acesso
    assert lista[0]["exemplo_descricao"] == "PRODUTO X KG"
    assert client.get("/api/contagem/cfops-sem-categoria", params={"cliente_caso_id": 9999}).json() == []


def test_fora_por_motivo(client, cenario):
    item = cenario.f.itens_criados[0]
    item.unidade_trib, item.quantidade_trib = item.unidade, item.quantidade
    cenario.s.commit()
    recalcular_contagem(cenario.s, cenario.caso.id)
    cenario.s.commit()
    _cenario_extra(cenario)
    r = client.get("/api/contagem/fora-por-motivo", params={"cliente_caso_id": cenario.caso.id})
    assert r.status_code == 200
    lista = r.json()
    por_codigo = {g["motivo_codigo"]: g for g in lista}
    assert por_codigo["cfop_sem_categoria"]["itens"] == 3
    assert por_codigo["cfop_sem_categoria"]["rotulo"] == "CFOP sem categoria definida"
    assert por_codigo["quantidade_sem_sugestao"]["itens"] == 1
    assert lista[0]["motivo_codigo"] == "cfop_sem_categoria"  # mais itens primeiro


def test_fora_por_motivo_sem_codigo_em_linha_antiga(client, cenario):
    cenario.s.get(ContagemItem, cenario.f.itens_criados[0].id).motivo_codigo = None
    cenario.s.commit()
    lista = client.get("/api/contagem/fora-por-motivo", params={"cliente_caso_id": cenario.caso.id}).json()
    assert [(g["motivo_codigo"], g["itens"]) for g in lista] == [("sem_codigo", 1)]
    assert "recalcule" in lista[0]["rotulo"]


def test_rotas_novas_exigem_autenticacao(client):
    assert client.get("/api/contagem/cfops-sem-categoria?cliente_caso_id=1").status_code == 401
    assert client.get("/api/contagem/fora-por-motivo?cliente_caso_id=1").status_code == 401


def test_rotas_novas_exigem_cliente_caso_id(client, cenario):
    assert client.get("/api/contagem/cfops-sem-categoria").status_code == 422
    assert client.get("/api/contagem/fora-por-motivo").status_code == 422


def test_filtro_com_alerta_na_listagem_e_na_exportacao(client, cenario):
    _cenario_extra(cenario)
    base = {"cliente_caso_id": cenario.caso.id}
    r = client.get("/api/contagem/itens", params={**base, "com_alerta": True}).json()
    assert r["total"] == 1 and r["itens"][0]["chave_acesso"] == cenario.b.chave_acesso
    assert client.get("/api/contagem/itens", params=base).json()["total"] > 1
    assert client.get("/api/contagem/itens", params={**base, "com_alerta": False}).json()["total"] > 1
    linhas = _csv(client.get("/api/contagem/itens/exportar", params={**base, "com_alerta": True}))
    assert [l["Alertas"] for l in linhas] == ["preço fora da faixa"]


def test_filtro_com_varios_produtos_e_compativel_com_um(client, cenario):
    outro = _canonico(cenario.s, cenario.caso, "Mortadela")
    g = _compra(cenario.s, cenario.caso, [dict(quantidade=Decimal("50"), produto_canonico_id=outro.id)],
                data=datetime(2021, 11, 1), numero="g")
    recalcular_contagem(cenario.s, cenario.caso.id)
    cenario.s.commit()
    base = [("cliente_caso_id", cenario.caso.id)]
    dois = base + [("produto_canonico_id", outro.id), ("produto_canonico_id", cenario.can.id)]

    um = client.get("/api/contagem/itens", params=base + [("produto_canonico_id", outro.id)]).json()
    assert um["total"] == 1 and um["itens"][0]["chave_acesso"] == g.chave_acesso
    assert client.get("/api/contagem/itens", params=dois).json()["total"] == 4  # a, b, devolução e g
    assert len(_csv(client.get("/api/contagem/itens/exportar", params=dois))) == 4
    resumo = client.get("/api/contagem/resumo", params=dois).json()
    assert {p["produto"] for p in resumo["produtos"]} == {"Calabresa", "Mortadela"}


def test_filtrar_itens_aceita_lista_e_inteiro(cenario):
    assert filtrar_itens(cenario.s, produto_canonico_id=cenario.can.id).count() == 3
    assert filtrar_itens(cenario.s, produto_canonico_id=[cenario.can.id]).count() == 3
    assert filtrar_itens(cenario.s, produto_canonico_id=[cenario.can.id, 9999]).count() == 3


# ------------------------------------------------------- colunas da exportação


def test_colunas_da_exportacao_na_ordem(client, cenario):
    item = cenario.f.itens_criados[0]
    item.unidade_trib, item.quantidade_trib = item.unidade, item.quantidade
    cenario.s.commit()
    recalcular_contagem(cenario.s, cenario.caso.id)
    cenario.s.commit()
    r = client.get("/api/contagem/itens/exportar", params={"cliente_caso_id": cenario.caso.id})
    cabecalho = r.content.decode("utf-8-sig").splitlines()[0].split(";")
    assert cabecalho == [
        "Chave de acesso", "Número da nota", "nItem", "Emitente CNPJ", "Emitente nome", "Destinatário CNPJ",
        "Data de emissão", "Tipo", "tpNF", "finNFe", "Natureza da operação", "CFOP", "Chaves refNFe", "xProd",
        "NCM", "cEAN", "cEANTrib", "uCom", "qCom", "uTrib", "qTrib", "Valor (vProd)", "Produto efetivo", "Marca",
        "Origem da marca", "Evidência da marca", "Quantidade convertida", "Unidade final",
        "Fator (unidade final por unidade comercial)", "Fator (descrição)", "Papel", "Situação", "Código do motivo", "Motivo",
        "Quantidade descontada", "Entrada (unidade final)", "Devolução de compra (unidade final)", "Venda (unidade final)",
        "Compra casada (chave)", "Compra casada (nItem)", "Alertas", "Situação da nota",
        "Origem do fator", "Regra de conversão (id)", "Escopo da regra", "Motivo da conversão", "Fator sugerido",
        "Unidade sugerida", "Confiança da sugestão", "Evidência da sugestão", "Unidade de contagem do produto",
    ]
    linhas = _csv(r)
    compra = linhas[0]
    assert compra["Número da nota"] == "a" and compra["Papel"] == "compra"
    assert compra["Fator (unidade final por unidade comercial)"] == "18" and compra["Produto efetivo"] == "Calabresa"
    assert compra["Fator (descrição)"]  # o texto continua
    assert compra["Compra casada (chave)"] == "" and compra["Código do motivo"] == ""
    dev = next(l for l in linhas if l["Situação"] == "devolucao_descontada")
    assert dev["Papel"] == "devolucao_ao_fornecedor"
    assert dev["Compra casada (chave)"] == f'="{cenario.a.chave_acesso}"' and dev["Compra casada (nItem)"] == "1"
    fora = next(l for l in linhas if l["Situação"] == "fora")
    assert fora["Código do motivo"] == "quantidade_sem_sugestao"


def test_json_traz_fator_numerico_e_papel(client, cenario):
    item = client.get("/api/contagem/itens", params={"cliente_caso_id": cenario.caso.id, "limit": 1}).json()["itens"][0]
    assert Decimal(item["fator_kg"]) == Decimal(18) and item["papel"] == "compra"
    assert item["numero_nota"] == "a" and item["compra_chave"] is None


def test_xlsx_fator_numerico(client, cenario):
    r = client.get("/api/contagem/itens/exportar", params={"cliente_caso_id": cenario.caso.id, "formato": "xlsx"})
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    cab = [c.value for c in ws[1]]
    celula = ws[2][cab.index("Fator (unidade final por unidade comercial)")]
    assert celula.data_type == "n" and Decimal(str(celula.value)) == Decimal(18)


def test_linha_antiga_sem_papel_nem_codigo_nao_quebra(client, cenario):
    for c in cenario.s.query(ContagemItem).all():
        c.papel = c.motivo_codigo = c.fator = None
    cenario.s.commit()
    r = client.get("/api/contagem/itens/exportar", params={"cliente_caso_id": cenario.caso.id})
    assert r.status_code == 200 and all(l["Papel"] == "" for l in _csv(r))
    assert client.get("/api/contagem/fora-por-motivo", params={"cliente_caso_id": cenario.caso.id}).status_code == 200


# ----------------------------------------------------- critério da SEFAZ


def _soma(linhas, coluna):
    return sum((Decimal(l[coluna].replace(",", ".")) for l in linhas if l[coluna]), Decimal(0))


def test_resumo_traz_entradas_devolucoes_e_vendas(client, cenario):
    _cenario_extra(cenario)
    r = client.get("/api/contagem/resumo", params={"cliente_caso_id": cenario.caso.id}).json()
    kg = next(p for p in r["produtos"] if p["unidade"] == "KG" and p["produto"] == "Calabresa")
    assert (Decimal(kg["entradas_brutas"]), Decimal(kg["devolucoes_compra"]), Decimal(kg["vendas"]),
            Decimal(kg["liquido"])) == (Decimal(280), Decimal(40), Decimal(30), Decimal(240))
    assert Decimal(kg["bruto"]) == Decimal(kg["entradas_brutas"])
    por_ano = {a["ano"]: a for a in kg["por_ano"]}
    assert Decimal(por_ano[2022]["vendas"]) == Decimal(30) and Decimal(por_ano[2021]["vendas"]) == 0
    assert Decimal(por_ano[2021]["devolucoes_compra"]) == Decimal(40)
    assert Decimal(por_ano[2022]["entradas_brutas"]) == Decimal(100)


def test_soma_das_colunas_da_exportacao_bate_com_o_resumo(client, cenario):
    _cenario_extra(cenario)
    base = {"cliente_caso_id": cenario.caso.id}
    produtos = client.get("/api/contagem/resumo", params=base).json()["produtos"]
    linhas = _csv(client.get("/api/contagem/itens/exportar", params=base))
    assert _soma(linhas, "Entrada (unidade final)") == sum(Decimal(p["entradas_brutas"]) for p in produtos)
    assert _soma(linhas, "Devolução de compra (unidade final)") == sum(Decimal(p["devolucoes_compra"]) for p in produtos)
    assert _soma(linhas, "Venda (unidade final)") == sum(Decimal(p["vendas"]) for p in produtos)
    assert _soma(linhas, "Venda (unidade final)") == Decimal(30)
    colunas = ("Entrada (unidade final)", "Devolução de compra (unidade final)", "Venda (unidade final)")
    esperado = {"entrou": ["Entrada (unidade final)"], "devolucao_descontada": ["Devolução de compra (unidade final)"],
                "saiu": ["Venda (unidade final)"], "fora": []}
    for l in linhas:  # cada coluna só na linha do seu papel
        assert [c for c in colunas if l[c]] == esperado[l["Situação"]]


def test_devolucao_maior_que_a_compra_mostra_descontada_e_convertida(client, cenario):
    # devolve 500 kg de uma compra de 100 kg (b, 2022): só 100 desconta
    _devolucao(cenario.s, cenario.caso, [dict(quantidade=Decimal("500"), produto_canonico_id=cenario.can.id)],
               refs=[cenario.b.chave_acesso], data=datetime(2022, 4, 1), numero="d2")
    recalcular_contagem(cenario.s, cenario.caso.id)
    cenario.s.commit()
    linhas = _csv(client.get("/api/contagem/itens/exportar", params={"cliente_caso_id": cenario.caso.id}))
    linha = next(l for l in linhas if l["Número da nota"] == "d2")
    assert linha["Devolução de compra (unidade final)"] == "100" and linha["Quantidade descontada"] == "100"
    assert linha["Quantidade convertida"] == "500"
    assert "devolução maior que a compra" in linha["Alertas"]


def test_filtrar_itens_com_lista_vazia_nao_devolve_nada(cenario):
    # lista vazia é filtro que não casa com ninguém, nunca "sem filtro"
    assert filtrar_itens(cenario.s, produto_canonico_id=[]).count() == 0
    assert filtrar_itens(cenario.s).count() > 0
