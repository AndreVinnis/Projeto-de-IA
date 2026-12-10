import pytest

from app.core.regras_consulta import RegraConsultaViolada, validar_regras_contagem

BASE = "FROM itens_nota i JOIN notas n ON n.id = i.nota_id WHERE n.cliente_caso_id = :cliente_caso_id"


def test_sum_quantidade_sem_unidade_e_recusado():
    with pytest.raises(RegraConsultaViolada, match="unidade"):
        validar_regras_contagem(f"SELECT SUM(i.quantidade) AS t {BASE}")


def test_sum_quantidade_sem_alias_de_tabela_e_recusado():
    with pytest.raises(RegraConsultaViolada):
        validar_regras_contagem("SELECT SUM(quantidade) FROM itens_nota")


def test_sum_com_group_by_unidade_passa():
    validar_regras_contagem(f"SELECT i.unidade, SUM(i.quantidade) AS t {BASE} GROUP BY i.unidade")


def test_sum_com_filtro_de_igualdade_na_unidade_passa():
    validar_regras_contagem(f"SELECT SUM(i.quantidade) AS t {BASE} AND i.unidade = 'KG'")
    validar_regras_contagem(f"SELECT SUM(i.quantidade) AS t {BASE} AND (i.unidade = 'KG')")


def test_filtro_em_or_nao_fixa_a_unidade():
    with pytest.raises(RegraConsultaViolada):
        validar_regras_contagem(
            f"SELECT SUM(i.quantidade) AS t {BASE} AND (i.unidade = 'KG' OR 1 = 1)"
        )


def test_filtro_diferente_de_igualdade_nao_fixa_a_unidade():
    with pytest.raises(RegraConsultaViolada):
        validar_regras_contagem(f"SELECT SUM(i.quantidade) AS t {BASE} AND i.unidade LIKE '%'")
    with pytest.raises(RegraConsultaViolada):
        validar_regras_contagem(f"SELECT SUM(i.quantidade) AS t {BASE} AND i.unidade <> 'KG'")


def test_quantidade_convertida_exige_unidade_final():
    sql = (
        "SELECT c.unidade_final, SUM(c.quantidade_convertida) AS t FROM contagem_itens c "
        "WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou' "
        "GROUP BY c.unidade_final"
    )
    validar_regras_contagem(sql)
    with pytest.raises(RegraConsultaViolada, match="unidade_final"):
        validar_regras_contagem(
            "SELECT SUM(c.quantidade_convertida) FROM contagem_itens c "
            "WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou'"
        )


def test_situacao_igual_nao_substitui_a_unidade():
    with pytest.raises(RegraConsultaViolada):
        validar_regras_contagem(
            "SELECT SUM(c.quantidade_descontada) FROM contagem_itens c "
            "WHERE c.situacao = 'devolucao_descontada'"
        )


def test_quantidade_trib_exige_unidade_trib_e_unidade_nao_basta():
    with pytest.raises(RegraConsultaViolada, match="unidade_trib"):
        validar_regras_contagem(
            f"SELECT i.unidade, SUM(i.quantidade_trib) AS t {BASE} GROUP BY i.unidade"
        )
    validar_regras_contagem(
        f"SELECT i.unidade_trib, SUM(i.quantidade_trib) AS t {BASE} GROUP BY i.unidade_trib"
    )


def test_group_by_por_posicao_e_por_alias():
    validar_regras_contagem(f"SELECT i.unidade, SUM(i.quantidade) AS t {BASE} GROUP BY 1")
    validar_regras_contagem(f"SELECT i.unidade AS un, SUM(i.quantidade) AS t {BASE} GROUP BY un")
    with pytest.raises(RegraConsultaViolada):
        validar_regras_contagem(f"SELECT i.unidade, SUM(i.quantidade) AS t {BASE} GROUP BY 2")


def test_avg_tambem_e_coberto():
    with pytest.raises(RegraConsultaViolada, match="AVG"):
        validar_regras_contagem(f"SELECT AVG(i.quantidade) {BASE}")


def test_agregado_dentro_de_expressao_e_coberto():
    with pytest.raises(RegraConsultaViolada):
        validar_regras_contagem(f"SELECT COALESCE(SUM(i.quantidade), 0) AS t {BASE}")
    validar_regras_contagem(
        f"SELECT i.unidade, COALESCE(SUM(i.quantidade), 0) AS t {BASE} GROUP BY i.unidade"
    )


def test_alias_de_tabela_diferente_do_nome():
    validar_regras_contagem(
        "SELECT it.unidade, SUM(it.quantidade) FROM itens_nota AS it GROUP BY it.unidade"
    )
    with pytest.raises(RegraConsultaViolada):
        # unidade de outra tabela (qualificador diferente) não vale
        validar_regras_contagem(
            "SELECT SUM(it.quantidade) FROM itens_nota it JOIN contagem_itens c "
            "ON c.item_nota_id = it.id GROUP BY c.unidade"
        )


def test_subconsulta_e_analisada_no_proprio_escopo():
    # o GROUP BY externo não cobre a soma da subconsulta
    with pytest.raises(RegraConsultaViolada):
        validar_regras_contagem(
            "SELECT t.unidade FROM (SELECT i.unidade, SUM(i.quantidade) AS s FROM itens_nota i) t "
            "GROUP BY t.unidade"
        )
    validar_regras_contagem(
        "SELECT t.unidade, t.s FROM "
        "(SELECT i.unidade, SUM(i.quantidade) AS s FROM itens_nota i GROUP BY i.unidade) t"
    )
    # a unidade fixada na subconsulta não cobre a soma externa
    with pytest.raises(RegraConsultaViolada):
        validar_regras_contagem(
            "SELECT SUM(i.quantidade) FROM itens_nota i WHERE i.id IN "
            "(SELECT j.id FROM itens_nota j WHERE j.unidade = 'KG')"
        )


def test_union_analisa_cada_select():
    with pytest.raises(RegraConsultaViolada):
        validar_regras_contagem(
            "SELECT i.unidade, SUM(i.quantidade) FROM itens_nota i GROUP BY i.unidade "
            "UNION ALL SELECT 'x', SUM(j.quantidade) FROM itens_nota j"
        )


def test_consulta_sem_soma_de_quantidade_passa():
    validar_regras_contagem(f"SELECT SUM(i.valor_total) AS t, COUNT(*) {BASE}")
    validar_regras_contagem(f"SELECT i.quantidade, i.unidade {BASE}")
    validar_regras_contagem(f"SELECT MAX(i.quantidade) {BASE}")


def test_sql_ilegivel_levanta_a_regra():
    with pytest.raises(RegraConsultaViolada):
        validar_regras_contagem("SELECT SUM(( FROM")


def test_prompt_do_nl_sql_expoe_contagem_unidades_e_item_id():
    from app.ai.consulta_nl_sql import _SYSTEM_PROMPT as prompt

    for trecho in (
        "contagem_itens (item_nota_id",
        "'devolucao_descontada'",
        "tp_nf",
        "fin_nfe",
        "unidade_trib",
        "marca_origem",
        "itens_nota.id AS item_id",
        "nunca some quantidades de unidades diferentes",
        "UNIDADE NA FRASE",
        "siga essa opção, mesmo que a pergunta",
        "não tente deduzir da pergunta",
        "e em CADA SELECT dela",
        "consulta precisa ter a tabela notas no FROM ou num JOIN do SELECT principal",
        "no WHERE ou no ON de um JOIN interno",
        "nenhuma consulta usa contagem_itens, nem para quilos ou volume",
        "isso vale acima da regra de QUILOS/VOLUME DE COMPRAS",
        "filtrá-la não substitui n.situacao",
        "o backend acrescenta essa observação",
        ":cliente_caso_id",
    ):
        assert trecho in prompt, trecho


@pytest.mark.parametrize(
    "sql, esperado",
    [
        ("SELECT * FROM contagem_itens c WHERE c.produto_canonico_id = 3", {3}),
        ("SELECT * FROM itens_nota i WHERE 3 = i.produto_canonico_id", {3}),
        ("SELECT * FROM produtos_canonicos p WHERE p.id IN (5, 3)", {3, 5}),
        ("SELECT * FROM itens_nota WHERE produto_canonico_id IN (3, 5)", {3, 5}),
        ("SELECT * FROM contagem_itens c WHERE (c.produto_canonico_id IN (3, 5)) AND c.produto_canonico_id = 3", {3}),
        ("SELECT * FROM contagem_itens c WHERE c.produto_canonico_id = 3 AND c.produto_canonico_id = 5", set()),
    ],
)
def test_ids_de_canonico_literais_e_intersecao(sql, esperado):
    from app.core.regras_consulta import ids_de_canonico_filtrados
    assert ids_de_canonico_filtrados(sql) == frozenset(esperado)


@pytest.mark.parametrize("condicao", [
    "c.produto_canonico_id IN (3) OR c.situacao = 'fora'",
    "NOT (c.produto_canonico_id = 3)",
    "c.produto_canonico_id NOT IN (3)",
    "c.produto_canonico_id IN (SELECT p.id FROM produtos_canonicos p WHERE p.id = 3)",
    "EXISTS (SELECT 1 FROM produtos_canonicos p WHERE p.id = 3)",
    "c.produto_canonico_id = '3'",
    "c.produto_canonico_id = -3",
    "c.produto_canonico_id = 1 + 2",
    "c.produto_canonico_id IN (3, '5')",
    "c.produto_canonico_id IN (3, -5)",
    "c.produto_canonico_id IN (3, 5.5)",
    "id = 3",
    "x.produto_canonico_id = 3",
])
def test_ids_de_canonico_ignora_termos_inseguros_para_diagnostico(condicao):
    from app.core.regras_consulta import ids_de_canonico_filtrados
    assert ids_de_canonico_filtrados(f"SELECT * FROM contagem_itens c WHERE {condicao}") is None


@pytest.mark.parametrize("sql", [
    "SELECT * FROM itens_nota i JOIN produtos_canonicos p ON p.id = 3",
    "SELECT * FROM notas n WHERE n.produto_canonico_id = 3",
    "SELECT * FROM contagem_itens WHERE produto_canonico_id = 3 UNION SELECT * FROM contagem_itens",
    "SELECT (( FROM",
    "SELECT * FROM (SELECT * FROM itens_nota i WHERE i.produto_canonico_id = 3) t",
])
def test_ids_de_canonico_exige_where_do_select_externo(sql):
    from app.core.regras_consulta import ids_de_canonico_filtrados
    assert ids_de_canonico_filtrados(sql) is None


@pytest.mark.parametrize("condicao, esperado", [
    ("c.unidade_final = ' KG '", "KG"),
    ("'KG' = c.UNIDADE_FINAL", "KG"),
    ("c.unidade_final = 'KG' AND unidade_final = 'KG'", "KG"),
    ("c.unidade_final = 'KG' OR c.unidade_final = 'UN'", None),
    ("c.unidade_final = 'KG' AND c.unidade_final = 'UN'", None),
    ("c.unidade = 'KG'", None),
    ("c.item_nota_id IN (SELECT i.id FROM itens_nota i WHERE unidade_final = 'KG')", None),
])
def test_unidade_fixada_so_por_igualdade_externa(condicao, esperado):
    from app.core.regras_consulta import unidade_fixada
    assert unidade_fixada(f"SELECT * FROM contagem_itens c WHERE {condicao}", "unidade_final") == esperado


def test_unidade_fixada_sql_invalido():
    from app.core.regras_consulta import unidade_fixada
    assert unidade_fixada("SELECT (( FROM", "unidade_final") is None


@pytest.mark.parametrize("escolha", [None, "excluir", "incluir", "somente"])
def test_mensagem_da_ia_termina_com_opcao_marcada(monkeypatch, escolha):
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from app.ai import consulta_nl_sql
    cliente = MagicMock()
    cliente.messages.create.return_value = SimpleNamespace(content=[SimpleNamespace(
        type="tool_use", input={"consultas": [{"finalidade": "listagem", "sql": "SELECT 1"}]}
    )], stop_reason="tool_use")
    monkeypatch.setattr(consulta_nl_sql, "_get_client", lambda: cliente)
    args = ("Quanto entrou incluindo canceladas?", [])
    if escolha is None:
        consulta_nl_sql.gerar_plano_consulta(*args)
    else:
        consulta_nl_sql.gerar_plano_consulta(*args, escolha)
    cliente.messages.create.assert_called_once()
    mensagem = "".join(b["text"] for b in cliente.messages.create.call_args.kwargs["messages"][0]["content"])
    assert mensagem.endswith("\n\n" + consulta_nl_sql._INSTRUCAO_CANCELADAS[escolha or "excluir"])
    if escolha in ("incluir", "somente"):
        assert "Não use a tabela contagem_itens em nenhuma consulta" in mensagem


def test_opcao_invalida_e_recusada_antes_do_cliente_ia(monkeypatch):
    from unittest.mock import MagicMock
    from app.ai import consulta_nl_sql
    cliente = MagicMock()
    monkeypatch.setattr(consulta_nl_sql, "_get_client", cliente)
    with pytest.raises(ValueError):
        consulta_nl_sql.gerar_plano_consulta("quanto?", [], canceladas="todas")
    cliente.assert_not_called()
