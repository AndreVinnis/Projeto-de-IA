"""Normalização de quantidade nas bordas existentes: resumo da contagem,
exportação, NL->SQL (`aviso_quantidade`), PATCH de `unidade_contagem` e o
reprocessamento que só enfileira o recálculo."""

import json
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from app.ai.consulta_nl_sql import ConsultaPlanejada, PlanoConsulta
from app.models.models import ClienteCaso, LogAuditoria, ProdutoCanonico
from app.reprocessamento.registro import REPROCESSAMENTOS
from app.workers import tasks
from tests.test_contagem_motor import _rodar
from tests.test_routes_contagem import _csv
from tests.test_routes_quantidade import BASE, _acoes, _regra_frango, cenario  # noqa: F401 (fixture)

D = Decimal


# ---------------------------------------------------------------- resumo


def _resumo(client, cenario, **params):
    r = client.get(f"{BASE}/resumo", params={"cliente_caso_id": cenario.caso.id, **params})
    assert r.status_code == 200, r.text
    return r.json()


def test_resumo_traz_itens_aguardando_quantidade_e_total_parcial(client, cenario):
    corpo = _resumo(client, cenario)
    assert corpo["itens_aguardando_quantidade"] == 5
    por_produto = {}
    for p in corpo["produtos"]:
        por_produto.setdefault(p["produto"], []).append(p)
    # todas as linhas do canônico recebem o número (KG das referências e a linha sem unidade da fila)
    assert len(por_produto["Frango"]) == 2
    assert {p["itens_aguardando_quantidade"] for p in por_produto["Frango"]} == {2}
    assert {p["total_parcial"] for p in por_produto["Frango"]} == {True}
    assert {p["itens_aguardando_quantidade"] for p in por_produto["Peito"]} == {2}
    (sem_produto,) = por_produto["Sem produto normalizado"]
    assert sem_produto["itens_aguardando_quantidade"] == 1 and sem_produto["total_parcial"] is True


def test_resumo_filtrado_por_produto_conta_so_o_produto(client, cenario):
    corpo = _resumo(client, cenario, produto_canonico_id=cenario.frango.id)
    assert corpo["itens_aguardando_quantidade"] == 2
    assert {p["produto"] for p in corpo["produtos"]} == {"Frango"}


def test_resumo_zera_o_aviso_quando_a_regra_resolve_o_grupo(client, cenario):
    cenario.logar(cenario.admin)
    assert client.post(f"{BASE}/regras", json=_regra_frango(cenario)).status_code == 201
    _rodar(cenario.s, cenario.caso)
    corpo = _resumo(client, cenario)
    assert corpo["itens_aguardando_quantidade"] == 3
    frango = [p for p in corpo["produtos"] if p["produto"] == "Frango"]
    assert {p["itens_aguardando_quantidade"] for p in frango} == {0}
    assert {p["total_parcial"] for p in frango} == {False}
    assert D(frango[0]["entradas_brutas"]) == D("210")


def test_resumo_sem_calculo_devolve_total_zero(client, db_session_factory, logar_usuario):
    from tests.test_contagem_motor import _caso
    from tests.test_routes_contagem import _usuario
    s = db_session_factory()
    logar_usuario(_usuario(s))
    caso = _caso(s)
    corpo = client.get(f"{BASE}/resumo", params={"cliente_caso_id": caso.id}).json()
    assert corpo["calculado"] is False and corpo["itens_aguardando_quantidade"] == 0


# ------------------------------------------------------------ exportação


def test_exportacao_traz_as_colunas_novas_da_fila_e_da_regra(client, cenario):
    r = client.get(f"{BASE}/itens/exportar", params={"cliente_caso_id": cenario.caso.id, "situacao": "fora"})
    linhas = {l["xProd"]: l for l in _csv(r)}
    fila = next(l for l in _csv(r) if l["Produto efetivo"] == "Frango")
    assert fila["Motivo da conversão"] == "embalagem_com_contador" and fila["Código do motivo"] == "quantidade_com_sugestao"
    assert fila["Fator sugerido"] == "10" and fila["Unidade sugerida"] == "KG"
    assert fila["Confiança da sugestão"] == "media" and "preço" in fila["Evidência da sugestão"]
    assert fila["Unidade de contagem do produto"] == "KG" and fila["Origem do fator"] == ""
    assert fila["Fator (unidade final por unidade comercial)"] == ""
    assert linhas["ALGO SEM PESO"]["Unidade de contagem do produto"] == "KG"

    cenario.logar(cenario.admin)
    regra = client.post(f"{BASE}/regras", json=_regra_frango(cenario)).json()
    _rodar(cenario.s, cenario.caso)
    r = client.get(f"{BASE}/itens/exportar", params={"cliente_caso_id": cenario.caso.id, "situacao": "entrou"})
    por_regra = [l for l in _csv(r) if l["Origem do fator"] == "regra"]
    assert len(por_regra) == 2
    assert {l["Regra de conversão (id)"] for l in por_regra} == {str(regra["id"])}
    assert {l["Escopo da regra"] for l in por_regra} == {"produto_unidade"}
    assert {l["Fator (unidade final por unidade comercial)"] for l in por_regra} == {"10"}
    assert {l["Entrada (unidade final)"] for l in por_regra} == {"30"}


def test_exportacao_mostra_a_unidade_de_contagem_do_produto(client, cenario):
    cenario.frango.unidade_contagem = "PCT"
    cenario.s.commit()
    r = client.get(f"{BASE}/itens/exportar", params={"cliente_caso_id": cenario.caso.id})
    unidades = {l["Produto efetivo"]: l["Unidade de contagem do produto"] for l in _csv(r)}
    assert unidades["Frango"] == "PCT" and unidades["Peito"] == "KG"


def test_listagem_json_traz_as_chaves_novas(client, cenario):
    r = client.get(f"{BASE}/itens", params={"cliente_caso_id": cenario.caso.id, "situacao": "fora", "limit": 50})
    item = next(i for i in r.json()["itens"] if i["descricao_original"] == "FRANGO 1KG")
    assert item["fator_sugerido"] == "10.000000" or D(item["fator_sugerido"]) == 10
    assert item["unidade_sugerida"] == "KG" and item["motivo_conversao"] == "embalagem_com_contador"
    assert item["unidade_contagem"] == "KG"
    # as chaves do dict antigas continuam
    assert {"fator_kg", "entrada_kg", "devolucao_compra_kg", "venda_kg"} <= set(item)


# ------------------------------------------------------------ NL -> SQL


_SQL_CONTAGEM = (
    "SELECT i.id AS item_id, c.situacao FROM itens_nota i JOIN contagem_itens c ON c.item_nota_id = i.id "
    "WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou'"
)
_SQL_NOTAS = (
    "SELECT n.id AS nota_id FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id "
    "AND n.situacao = 'autorizada'"
)
_SQL_ITENS_INCLUIR = (
    "SELECT n.id AS nota_id, i.id AS item_id FROM notas n JOIN itens_nota i ON i.nota_id = n.id "
    "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao IN ('autorizada', 'cancelada')"
)


def _perguntar(client, caso_id, monkeypatch, sql, canceladas="excluir"):
    plano = PlanoConsulta(consultas=[ConsultaPlanejada(finalidade="listagem", sql=sql)], resposta_modelo=None)
    monkeypatch.setattr(
        "app.api.routes_consulta.gerar_plano_consulta",
        lambda pergunta, canonicos_existentes, canceladas="excluir": plano,
    )
    r = client.post("/api/consulta", json={"pergunta": "liste", "cliente_caso_id": caso_id, "canceladas": canceladas})
    assert r.status_code == 200, r.text
    return r.json()


def test_aviso_quantidade_do_caso_inteiro_sem_filtro_de_produto(client, cenario, monkeypatch):
    corpo = _perguntar(client, cenario.caso.id, monkeypatch, _SQL_CONTAGEM)
    aviso = corpo["aviso_quantidade"]
    assert aviso["itens_aguardando_quantidade"] == 5 and aviso["produto_canonico_ids"] == []
    assert aviso["texto"] == "5 itens fora da conta aguardando normalização de quantidade no caso."
    assert "WHERE" in corpo["sql_gerado"] and "contagem_itens" in corpo["sql_gerado"]  # o SQL não muda


def test_aviso_quantidade_conta_so_os_canonicos_filtrados(client, cenario, monkeypatch):
    sql = _SQL_CONTAGEM + f" AND c.produto_canonico_id = {cenario.frango.id}"
    aviso = _perguntar(client, cenario.caso.id, monkeypatch, sql)["aviso_quantidade"]
    assert aviso["itens_aguardando_quantidade"] == 2 and aviso["produto_canonico_ids"] == [cenario.frango.id]
    assert "produtos consultados" in aviso["texto"]


def test_aviso_quantidade_expande_o_grupo_de_canonicos_equivalentes(client, cenario, monkeypatch):
    gemeo = ProdutoCanonico(cliente_caso_id=cenario.caso.id, nome_canonico="FRANGO ")
    cenario.s.add(gemeo)
    cenario.s.commit()
    monkeypatch.setattr("app.api.routes_consulta.agrupar_canonicos",
                        lambda canonicos: [[cenario.frango.id, gemeo.id]])
    sql = _SQL_CONTAGEM + f" AND c.produto_canonico_id = {cenario.frango.id}"
    aviso = _perguntar(client, cenario.caso.id, monkeypatch, sql)["aviso_quantidade"]
    assert aviso["produto_canonico_ids"] == sorted([cenario.frango.id, gemeo.id])
    assert aviso["itens_aguardando_quantidade"] == 2


def test_aviso_quantidade_continua_com_notas_canceladas_incluidas(client, cenario, monkeypatch):
    corpo = _perguntar(client, cenario.caso.id, monkeypatch, _SQL_ITENS_INCLUIR, canceladas="incluir")
    assert corpo["aviso_quantidade"]["itens_aguardando_quantidade"] == 5


def test_aviso_quantidade_nulo_sem_itens_ou_sem_ler_itens(client, cenario, monkeypatch):
    assert _perguntar(client, cenario.caso.id, monkeypatch, _SQL_NOTAS)["aviso_quantidade"] is None
    sql = _SQL_CONTAGEM + " AND c.produto_canonico_id = 987654"
    assert _perguntar(client, cenario.caso.id, monkeypatch, sql)["aviso_quantidade"] is None


# ------------------------------------------------- unidade de contagem (PATCH)


def test_patch_unidade_contagem_admin_grava_log_e_enfileira_recalculo(client, cenario):
    cenario.logar(cenario.admin)
    r = client.patch(f"/api/produtos/canonicos/{cenario.frango.id}", json={"unidade_contagem": "PCT"})
    assert r.status_code == 200, r.text
    assert r.json()["unidade_contagem"] == "PCT"
    cenario.s.expire_all()
    assert cenario.s.get(ProdutoCanonico, cenario.frango.id).unidade_contagem == "PCT"
    assert _acoes(cenario.s) == ["unidade_contagem_alterada"]
    resumo = json.loads(cenario.s.query(LogAuditoria).one().resultado_resumo)
    assert resumo == {"produto_canonico_id": cenario.frango.id, "cliente_caso_id": cenario.caso.id,
                      "unidade_antiga": "KG", "unidade_nova": "PCT", "usuario_id": cenario.admin.id}
    tasks.recalcular_contagem_caso.delay.assert_called_once_with(cenario.caso.id)
    # o mesmo valor de novo não gera log nem recálculo
    tasks.recalcular_contagem_caso.delay.reset_mock()
    assert client.patch(f"/api/produtos/canonicos/{cenario.frango.id}", json={"unidade_contagem": "PCT"}).status_code == 200
    assert _acoes(cenario.s) == ["unidade_contagem_alterada"]
    tasks.recalcular_contagem_caso.delay.assert_not_called()


def test_patch_unidade_contagem_comum_recebe_403_e_nada_muda(client, cenario):
    r = client.patch(f"/api/produtos/canonicos/{cenario.frango.id}",
                     json={"unidade_contagem": "PCT", "categoria": "Aves"})
    assert r.status_code == 403
    cenario.s.expire_all()
    frango = cenario.s.get(ProdutoCanonico, cenario.frango.id)
    assert frango.unidade_contagem == "KG" and frango.categoria is None
    assert _acoes(cenario.s) == []
    tasks.recalcular_contagem_caso.delay.assert_not_called()


def test_patch_sem_unidade_contagem_continua_valendo_para_comum(client, cenario):
    r = client.patch(f"/api/produtos/canonicos/{cenario.frango.id}", json={"categoria": "Aves"})
    assert r.status_code == 200 and r.json()["unidade_contagem"] == "KG"
    tasks.recalcular_contagem_caso.delay.assert_not_called()


def test_patch_unidade_contagem_invalida_e_422_e_vazio_continua_400(client, cenario):
    cenario.logar(cenario.admin)
    assert client.patch(f"/api/produtos/canonicos/{cenario.frango.id}", json={"unidade_contagem": "LT"}).status_code == 422
    assert client.patch(f"/api/produtos/canonicos/{cenario.frango.id}", json={}).status_code == 400


def test_listar_canonicos_traz_a_unidade_de_contagem(client, cenario):
    cenario.peito.unidade_contagem = "CX"
    cenario.s.commit()
    r = client.get("/api/produtos/canonicos", params={"cliente_caso_id": cenario.caso.id})
    unidades = {c["nome_canonico"]: c["unidade_contagem"] for c in r.json()["itens"]}
    assert unidades == {"Frango": "KG", "Peito": "CX"}


# ------------------------------------------------------- reprocessamento

NOME_RECONTAGEM = "recontagem_normalizacao_quantidade_2026_11"


def test_registro_tem_a_recontagem_com_nome_unico():
    assert NOME_RECONTAGEM in REPROCESSAMENTOS and "2026-10-campos-auditoria" in REPROCESSAMENTOS
    assert REPROCESSAMENTOS[NOME_RECONTAGEM].descricao


def test_recontagem_enfileira_todos_os_casos_sem_reler_xml(db_session_factory, monkeypatch):
    s = db_session_factory()
    casos = [ClienteCaso(nome_cliente=n) for n in ("A", "B", "C")]
    s.add_all(casos)
    s.commit()
    renovar = MagicMock()
    ler_xml = MagicMock()
    monkeypatch.setattr("app.scripts.reprocessar_campos_auditoria.reprocessar_campos_auditoria", ler_xml)
    resumo = REPROCESSAMENTOS[NOME_RECONTAGEM].executar(None, renovar)
    chamados = [c.args for c in tasks.recalcular_contagem_caso.delay.call_args_list]
    assert chamados == [(c.id,) for c in casos]
    assert resumo["casos_recalculados"] == 3 and renovar.call_count == 3
    ler_xml.assert_not_called()
    json.dumps(resumo)  # serializável


def test_recontagem_no_escopo_caso_enfileira_so_aquele_caso(db_session_factory):
    s = db_session_factory()
    casos = [ClienteCaso(nome_cliente=n) for n in ("A", "B")]
    s.add_all(casos)
    s.commit()
    resumo = REPROCESSAMENTOS[NOME_RECONTAGEM].executar(casos[1].id, lambda: None)
    tasks.recalcular_contagem_caso.delay.assert_called_once_with(casos[1].id)
    assert resumo["casos_recalculados"] == 1


def test_recontagem_falha_no_fim_se_algum_caso_nao_foi_enfileirado(db_session_factory):
    s = db_session_factory()
    s.add_all([ClienteCaso(nome_cliente="A"), ClienteCaso(nome_cliente="B")])
    s.commit()
    tasks.recalcular_contagem_caso.delay.side_effect = [RuntimeError("broker"), MagicMock()]
    try:
        with pytest.raises(RuntimeError, match="1 caso"):
            REPROCESSAMENTOS[NOME_RECONTAGEM].executar(None, lambda: None)
    finally:
        tasks.recalcular_contagem_caso.delay.side_effect = None
    assert tasks.recalcular_contagem_caso.delay.call_count == 2  # o segundo foi tentado


# ------------------------------------------------------------ prompt do NL->SQL


def test_prompt_do_nl_sql_descreve_a_unidade_de_contagem_e_a_fila():
    from app.ai.consulta_nl_sql import _SYSTEM_PROMPT as prompt
    assert "unidade comum (KG)" not in prompt
    assert "unidade de contagem do produto (KG, PCT, UN ou CX" in prompt
    assert "produtos_canonicos.unidade_contagem" in prompt and "unidade_contagem ['KG'|'PCT'|'UN'|'CX']" in prompt
    assert "quantidade em unidade_final por unidade comercial" in prompt
    for codigo in ("quantidade_com_sugestao", "quantidade_sem_sugestao", "regra_nao_aplicavel"):
        assert f"'{codigo}'" in prompt
    assert "está em motivo_conversao" in prompt
    for coluna in ("motivo_conversao", "origem_fator", "fator_sugerido", "confianca_sugestao"):
        assert coluna in prompt
