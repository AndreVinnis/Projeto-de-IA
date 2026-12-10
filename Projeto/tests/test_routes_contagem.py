import csv
import io
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import openpyxl
import pytest

from app.contagem.motor import recalcular_contagem
from app.models.models import ClienteCaso, RoleUsuario, StatusCadastro, Usuario
from tests.test_contagem_motor import (
    CLIENTE,
    _canonico,
    _caso,
    _compra,
    _devolucao,
)


def _usuario(session):
    u = Usuario(nome="U", email="u@x.com", hashed_password="x", role=RoleUsuario.COMUM,
                status_cadastro=StatusCadastro.APROVADO, is_active=True)
    session.add(u)
    session.commit()
    return u


@pytest.fixture
def cenario(db_session_factory, logar_usuario):
    """Caso com uma compra de 10 CX x 18 kg (2021), uma de 100 kg (2022), uma
    devolução de 40 kg da primeira (2021) e uma compra sem peso (fora)."""
    s = db_session_factory()
    usuario = _usuario(s)
    caso = _caso(s)
    can = _canonico(s, caso, "Calabresa")
    can.marca = "Perdigão"
    s.commit()
    a = _compra(s, caso, [dict(quantidade=Decimal("10"), unidade="CX", produto_canonico_id=can.id,
                               valor_total=Decimal("1800.00"), cean="7891000100103", ncm="02101900")],
                data=datetime(2021, 8, 31), numero="a")
    b = _compra(s, caso, [dict(quantidade=Decimal("100"), produto_canonico_id=can.id)],
                data=datetime(2022, 3, 1), numero="b")
    d = _devolucao(s, caso, [dict(quantidade=Decimal("40"), produto_canonico_id=can.id)],
                   refs=[a.chave_acesso], data=datetime(2021, 9, 10), numero="d")
    f = _compra(s, caso, [dict(quantidade=Decimal("3"), unidade="UN", descricao_original="ALGO SEM PESO")],
                data=datetime(2021, 9, 11), numero="f")
    recalcular_contagem(s, caso.id)
    s.commit()
    logar_usuario(usuario)
    return SimpleNamespace(s=s, caso=caso, can=can, a=a, b=b, d=d, f=f)


def _csv(resposta):
    return list(csv.DictReader(io.StringIO(resposta.content.decode("utf-8-sig")), delimiter=";"))


def test_exige_autenticacao(client):
    for metodo, url in [("get", "/api/contagem/resumo?cliente_caso_id=1"),
                        ("get", "/api/contagem/itens?cliente_caso_id=1"),
                        ("get", "/api/contagem/itens/exportar?cliente_caso_id=1"),
                        ("post", "/api/contagem/recalcular?cliente_caso_id=1")]:
        assert getattr(client, metodo)(url).status_code == 401


def test_exige_caso_ou_cnpj(client, cenario):
    assert client.get("/api/contagem/resumo").status_code == 422
    assert client.get("/api/contagem/itens/exportar").status_code == 422


def test_resumo_total_e_por_ano(client, cenario):
    r = client.get("/api/contagem/resumo", params={"cliente_caso_id": cenario.caso.id}).json()
    assert r["calculado"] is True and r["calculado_em"]
    kg = next(p for p in r["produtos"] if p["unidade"] == "KG")
    assert (kg["produto"], kg["marca"]) == ("Calabresa", "Perdigão")
    assert (Decimal(kg["bruto"]), Decimal(kg["devolvido"]), Decimal(kg["liquido"])) == (
        Decimal(280), Decimal(40), Decimal(240))
    anos = {a["ano"]: Decimal(a["liquido"]) for a in kg["por_ano"]}
    assert anos == {2021: Decimal(140), 2022: Decimal(100)}
    sem_unidade = next(p for p in r["produtos"] if p["unidade"] is None)
    assert sem_unidade["produto"] == "Sem produto normalizado" and sem_unidade["itens_fora"] == 1


def test_resumo_periodo_fim_inclusivo_e_produto(client, cenario):
    base = {"cliente_caso_id": cenario.caso.id}
    r = client.get("/api/contagem/resumo", params={**base, "data_inicio": "2021-08-31", "data_fim": "2021-08-31"}).json()
    (kg,) = r["produtos"]
    assert Decimal(kg["bruto"]) == Decimal(180)  # nota do próprio dia 31 (com hora) entra

    r = client.get("/api/contagem/resumo", params={**base, "produto_canonico_id": cenario.can.id}).json()
    assert all(p["produto_canonico_id"] == cenario.can.id for p in r["produtos"])


def test_resumo_por_cnpj(client, cenario):
    r = client.get("/api/contagem/resumo", params={"cnpj": "11.222.333/0001-81"}).json()
    assert r["calculado"] is True and r["produtos"]
    vazio = client.get("/api/contagem/resumo", params={"cnpj": "00000000000191"}).json()
    assert vazio["calculado"] is False and vazio["produtos"] == []


def test_caso_sem_contagem_diz_calculado_false(client, db_session_factory, cenario):
    outro = ClienteCaso(nome_cliente="Outro", cnpj_cliente="99888777000166")
    cenario.s.add(outro)
    cenario.s.commit()
    r = client.get("/api/contagem/resumo", params={"cliente_caso_id": outro.id}).json()
    assert r["calculado"] is False and r["produtos"] == [] and r["calculado_em"] is None
    i = client.get("/api/contagem/itens", params={"cliente_caso_id": outro.id}).json()
    assert i["calculado"] is False and i["itens"] == [] and i["total"] == 0


def test_itens_paginados_e_filtros(client, cenario):
    base = {"cliente_caso_id": cenario.caso.id}
    r = client.get("/api/contagem/itens", params={**base, "limit": 2}).json()
    assert r["total"] == 4 and len(r["itens"]) == 2 and r["calculado"] is True
    primeiro = r["itens"][0]
    assert primeiro["chave_acesso"] == cenario.a.chave_acesso
    assert primeiro["data_emissao"] == "31/08/2021" and primeiro["tipo"] == "entrada"
    assert primeiro["quantidade_convertida"] == "180.0000" and primeiro["item_id"]

    pagina2 = client.get("/api/contagem/itens", params={**base, "limit": 2, "offset": 2}).json()
    assert len(pagina2["itens"]) == 2

    fora = client.get("/api/contagem/itens", params={**base, "situacao": "fora"}).json()
    assert fora["total"] == 1 and fora["itens"][0]["motivo"].startswith("unidade UN sem conversão")
    desc = client.get("/api/contagem/itens", params={**base, "situacao": "devolucao_descontada"}).json()
    assert (desc["itens"][0]["compra_chave"], desc["itens"][0]["compra_numero_item"]) == (
        cenario.a.chave_acesso, 1)
    assert client.get("/api/contagem/itens", params={**base, "sentido": "saida"}).json()["total"] == 0
    assert client.get("/api/contagem/itens", params={**base, "sentido": "entrada"}).json()["total"] == 4
    assert client.get("/api/contagem/itens", params={**base, "sentido": "lateral"}).status_code == 422
    assert client.get("/api/contagem/itens", params={**base, "situacao": "xis"}).status_code == 422
    ano22 = client.get("/api/contagem/itens", params={**base, "data_inicio": "2022-01-01"}).json()
    assert ano22["total"] == 1


def test_csv_bom_separador_virgula_e_chave_protegida(client, cenario):
    r = client.get("/api/contagem/itens/exportar", params={"cliente_caso_id": cenario.caso.id, "formato": "csv"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    assert 'attachment; filename="itens_contagem_caso' in r.headers["content-disposition"]
    assert r.content.startswith(b"\xef\xbb\xbf")
    bruto = r.content.decode("utf-8-sig")
    cabecalho = bruto.splitlines()[0].split(";")
    assert cabecalho[0] == "Chave de acesso" and cabecalho[2] == "nItem" and cabecalho[-1] == "Unidade de contagem do produto"
    assert len(cabecalho) == 51

    linhas = _csv(r)
    primeira = linhas[0]
    # ="..." mantém os 44 dígitos no Excel; o csv.reader entrega o texto da fórmula
    assert primeira["Chave de acesso"] == f'="{cenario.a.chave_acesso}"'
    assert primeira["cEAN"] == '="7891000100103"' and primeira["NCM"] == '="02101900"'
    assert primeira["Data de emissão"] == "31/08/2021" and primeira["Tipo"] == "entrada"
    assert primeira["Quantidade convertida"] == "180"  # sem ponto decimal
    assert primeira["Valor (vProd)"] == "1800,00"
    assert primeira["Unidade final"] == "KG"
    fracionado = [l for l in linhas if l["Situação"] == "devolucao_descontada"][0]
    assert fracionado["Quantidade descontada"] == "40"
    assert fracionado["Chaves refNFe"] == f'="{cenario.a.chave_acesso}"'
    assert "." not in primeira["Valor (vProd)"]


def test_csv_neutraliza_injecao_de_formula(client, db_session_factory, cenario):
    from app.models.models import ItemNota

    item = cenario.s.get(ItemNota, cenario.f.itens_criados[0].id)
    item.descricao_original = '=HYPERLINK("http://x","clique")'
    cenario.s.commit()
    r = client.get("/api/contagem/itens/exportar", params={"cliente_caso_id": cenario.caso.id, "formato": "csv"})
    achada = [l for l in _csv(r) if "HYPERLINK" in l["xProd"]]
    assert achada and achada[0]["xProd"].startswith("'=")


def test_xlsx_lido_de_volta(client, cenario):
    r = client.get("/api/contagem/itens/exportar", params={"cliente_caso_id": cenario.caso.id, "formato": "xlsx"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert r.headers["content-disposition"].endswith('.xlsx"')
    ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
    cabecalho = [c.value for c in ws[1]]
    assert cabecalho[0] == "Chave de acesso" and len(cabecalho) == 51
    assert ws[1][0].font.bold
    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref == f"A1:AY{ws.max_row}"

    linha = {cabecalho[i]: c for i, c in enumerate(ws[2])}
    assert linha["Chave de acesso"].value == cenario.a.chave_acesso
    assert linha["Chave de acesso"].data_type == "s"
    assert linha["cEAN"].value == "7891000100103" and linha["cEAN"].data_type == "s"
    assert linha["NCM"].value == "02101900"  # zero à esquerda preservado
    assert linha["Quantidade convertida"].data_type == "n"
    assert Decimal(str(linha["Quantidade convertida"].value)) == Decimal(180)
    assert Decimal(str(linha["Valor (vProd)"].value)) == Decimal("1800.00")
    assert linha["Situação"].value == "entrou"


def test_exportacao_acima_do_limite_da_422(client, cenario, monkeypatch):
    monkeypatch.setattr("app.api.routes_contagem.LIMITE_EXPORTACAO_ITENS", 3)
    r = client.get("/api/contagem/itens/exportar", params={"cliente_caso_id": cenario.caso.id})
    assert r.status_code == 422
    assert "limite de 3" in r.json()["detail"]
    ok = client.get("/api/contagem/itens/exportar",
                    params={"cliente_caso_id": cenario.caso.id, "situacao": "fora"})
    assert ok.status_code == 200


def test_formato_invalido(client, cenario):
    r = client.get("/api/contagem/itens/exportar", params={"cliente_caso_id": cenario.caso.id, "formato": "pdf"})
    assert r.status_code == 422


def test_exportar_por_ids(client, cenario):
    ids = [cenario.b.itens_criados[0].id, cenario.f.itens_criados[0].id]
    r = client.post("/api/contagem/itens/exportar-ids", json={"item_ids": ids, "formato": "csv"})
    assert r.status_code == 200
    linhas = _csv(r)
    assert len(linhas) == 2
    assert {l["Situação"] for l in linhas} == {"entrou", "fora"}

    x = client.post("/api/contagem/itens/exportar-ids", json={"item_ids": ids, "formato": "xlsx"})
    assert x.status_code == 200 and openpyxl.load_workbook(io.BytesIO(x.content)).active.max_row == 3


def test_exportar_por_ids_valida_tamanho(client, cenario):
    assert client.post("/api/contagem/itens/exportar-ids", json={"item_ids": list(range(1, 5002))}).status_code == 422
    assert client.post("/api/contagem/itens/exportar-ids", json={"item_ids": []}).status_code == 422
    maximo = client.post("/api/contagem/itens/exportar-ids", json={"item_ids": list(range(1, 5001))})
    assert maximo.status_code == 200


def test_recalcular_dispara_task_e_devolve_202(client, cenario, monkeypatch):
    from unittest.mock import MagicMock

    delay = MagicMock(return_value=SimpleNamespace(id="task-123"))
    monkeypatch.setattr("app.workers.tasks.recalcular_contagem_caso.delay", delay)
    r = client.post("/api/contagem/recalcular", params={"cliente_caso_id": cenario.caso.id})
    assert r.status_code == 202
    assert r.json() == {"status": "processando", "task_id": "task-123"}
    delay.assert_called_once_with(cenario.caso.id)


def test_recalcular_caso_inexistente(client, cenario):
    assert client.post("/api/contagem/recalcular", params={"cliente_caso_id": 9999}).status_code == 404


@pytest.mark.parametrize("calculado", [False, True])
def test_resumo_itens_sem_utrib_conta_qualquer_unidade_no_escopo(client, db_session_factory, logar_usuario, calculado):
    from app.models.models import ContagemItem, ItemNota, Nota, TipoNota
    with db_session_factory() as s:
        logar_usuario(_usuario(s))
        a = ClienteCaso(nome_cliente="A", cnpj_cliente="12345678000199")
        b = ClienteCaso(nome_cliente="B", cnpj_cliente="12345678000280")
        s.add_all([a, b])
        s.flush()
        for indice, caso in enumerate((a, b), 1):
            nota = Nota(chave_acesso=str(indice) * 44, cliente_caso_id=caso.id, tipo=TipoNota.ENTRADA,
                        data_emissao=datetime(2021, 1, 1))
            s.add(nota)
            s.flush()
            for unidade, trib in (("KG", None), ("CX", None), ("UN", "UN"), ("PCT", "")):
                item = ItemNota(nota_id=nota.id, descricao_original="PRODUTO X", unidade=unidade, unidade_trib=trib)
                s.add(item)
                s.flush()
                if calculado:
                    s.add(ContagemItem(item_nota_id=item.id, cliente_caso_id=caso.id, situacao="fora"))
        s.commit()
    for escopo in ({"cliente_caso_id": a.id}, {"cnpj": "12.345.678/0001-99"}):
        r = client.get("/api/contagem/resumo", params={**escopo, "data_inicio": "2030-01-01", "produto_canonico_id": 999})
        assert r.status_code == 200
        assert r.json()["itens_sem_utrib"] == 2
        assert r.json()["calculado"] is calculado
    vazio = client.get("/api/contagem/resumo", params={"cliente_caso_id": b.id, "cnpj": a.cnpj_cliente})
    assert vazio.json()["itens_sem_utrib"] == 0
