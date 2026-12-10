import pytest

from app.core.sql_seguranca import LIMIT_PADRAO, SqlInseguro, validar_e_finalizar_sql


def test_sql_valido_ganha_limit_padrao():
    sql = (
        "SELECT n.id, n.valor_total FROM notas n "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'autorizada'"
    )
    resultado = validar_e_finalizar_sql(sql)
    assert resultado.endswith(f"LIMIT {LIMIT_PADRAO}")


def test_sql_com_limit_ja_presente_nao_duplica():
    sql = (
        "SELECT n.id FROM notas n "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'autorizada' LIMIT 10"
    )
    resultado = validar_e_finalizar_sql(sql)
    assert resultado.count("LIMIT") == 1
    assert resultado.endswith("LIMIT 10")


def test_sql_com_join_em_tabelas_permitidas_passa():
    sql = (
        "SELECT p.nome_canonico, SUM(i.valor_total) FROM notas n "
        "JOIN itens_nota i ON i.nota_id = n.id "
        "JOIN produtos_canonicos p ON p.id = i.produto_canonico_id "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'autorizada' "
        "GROUP BY p.nome_canonico"
    )
    resultado = validar_e_finalizar_sql(sql)
    assert "produtos_canonicos" in resultado


def test_rejeita_notas_sem_mencionar_situacao():
    """situacao decide se nota CANCELADA entra na conta -- exigir a coluna
    explicitamente impede que o SQL gerado ignore isso em silêncio (mesmo
    princípio de exigir :cliente_caso_id)."""
    sql = "SELECT n.id, n.valor_total FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id"
    with pytest.raises(SqlInseguro):
        validar_e_finalizar_sql(sql)


def test_aceita_situacao_cancelada_quando_pergunta_pede_explicitamente():
    sql = (
        "SELECT n.id FROM notas n "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'cancelada'"
    )
    resultado = validar_e_finalizar_sql(sql)
    assert "situacao" in resultado.lower()


def test_situacao_nao_e_exigida_sem_a_tabela_notas():
    sql = "SELECT id, nome_canonico FROM produtos_canonicos WHERE cliente_caso_id = :cliente_caso_id"
    resultado = validar_e_finalizar_sql(sql)
    assert "produtos_canonicos" in resultado


def test_rejeita_mais_de_um_comando():
    sql = "SELECT * FROM notas WHERE cliente_caso_id = :cliente_caso_id; DROP TABLE notas"
    with pytest.raises(SqlInseguro):
        validar_e_finalizar_sql(sql)


def test_rejeita_tabela_fora_da_whitelist():
    sql = "SELECT * FROM usuarios WHERE cliente_caso_id = :cliente_caso_id"
    with pytest.raises(SqlInseguro):
        validar_e_finalizar_sql(sql)


def test_rejeita_palavra_chave_proibida():
    sql = "SELECT * FROM notas WHERE cliente_caso_id = :cliente_caso_id AND 1=1; INSERT INTO notas VALUES (1)"
    with pytest.raises(SqlInseguro):
        validar_e_finalizar_sql(sql)


def test_rejeita_sem_placeholder_cliente_caso_id():
    sql = "SELECT * FROM notas WHERE cliente_caso_id = 1"
    with pytest.raises(SqlInseguro):
        validar_e_finalizar_sql(sql)


def test_rejeita_comando_que_nao_e_select():
    sql = "UPDATE notas SET valor_total = 0 WHERE cliente_caso_id = :cliente_caso_id"
    with pytest.raises(SqlInseguro):
        validar_e_finalizar_sql(sql)


_FILTRO = "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'autorizada'"


@pytest.mark.parametrize(
    "sql",
    [
        # join por vírgula: o regex antigo só via a tabela logo após FROM
        f"SELECT u.email, u.hashed_password FROM notas n, usuarios u {_FILTRO}",
        f"SELECT n.id FROM notas n {_FILTRO} AND n.id IN (SELECT id FROM usuarios)",
        f"SELECT n.id FROM notas n {_FILTRO} UNION SELECT hashed_password FROM usuarios",
        f"WITH x AS (SELECT * FROM usuarios) SELECT n.id FROM notas n, x {_FILTRO}",
        f"SELECT n.id FROM notas n, (SELECT email FROM usuarios) x {_FILTRO}",
        f"SELECT n.id FROM notas n JOIN logs_auditoria l ON l.id = n.id {_FILTRO}",
        f"SELECT n.id FROM notas n, mysql.user m {_FILTRO}",
        f"SELECT n.id FROM nfe_sistema.notas n {_FILTRO}",
    ],
)
def test_rejeita_tabela_fora_da_whitelist_em_qualquer_posicao(sql):
    with pytest.raises(SqlInseguro):
        validar_e_finalizar_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT n.id FROM notas n WHERE n.situacao = 'autorizada' -- :cliente_caso_id",
        f"SELECT n.id FROM notas n {_FILTRO} /* comentario */",
        f"SELECT n.id FROM notas n {_FILTRO} # comentario",
    ],
)
def test_rejeita_comentarios(sql):
    with pytest.raises(SqlInseguro, match="Comentários"):
        validar_e_finalizar_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        f"SELECT SLEEP(10) FROM notas n {_FILTRO}",
        f"SELECT BENCHMARK(100000000, MD5('a')) FROM notas n {_FILTRO}",
        f"SELECT user() FROM notas n {_FILTRO}",
        f"SELECT DATABASE() FROM notas n {_FILTRO}",
        f"SELECT version () FROM notas n {_FILTRO}",
        f"SELECT CURRENT_USER FROM notas n {_FILTRO}",
        f"SELECT @@version FROM notas n {_FILTRO}",
        f"SELECT n.id FROM notas n {_FILTRO} INTO DUMPFILE '/tmp/x'",
        f"SELECT n.id FROM notas n {_FILTRO} INTO OUTFILE '/tmp/x'",
    ],
)
def test_rejeita_funcoes_e_saidas_perigosas(sql):
    with pytest.raises(SqlInseguro):
        validar_e_finalizar_sql(sql)


def test_rejeita_limit_acima_do_teto():
    with pytest.raises(SqlInseguro, match="LIMIT"):
        validar_e_finalizar_sql(f"SELECT n.id FROM notas n {_FILTRO} LIMIT 999999")


def test_aceita_limit_no_teto():
    sql = f"SELECT n.id FROM notas n {_FILTRO} LIMIT {LIMIT_PADRAO}"
    assert validar_e_finalizar_sql(sql) == sql


def test_limit_so_na_subquery_ainda_ganha_limit_externo():
    sql = (
        "SELECT i.id FROM itens_nota i WHERE i.nota_id IN "
        f"(SELECT n.id FROM notas n {_FILTRO}) "
    )
    resultado = validar_e_finalizar_sql(sql)
    assert resultado.endswith(f"LIMIT {LIMIT_PADRAO}")


def test_subquery_com_tabelas_permitidas_passa():
    sql = (
        "SELECT COALESCE(SUM(i.quantidade), 0) AS total FROM itens_nota i "
        "WHERE i.produto_canonico_id IN "
        "(SELECT id FROM produtos_canonicos WHERE cliente_caso_id = :cliente_caso_id)"
    )
    assert validar_e_finalizar_sql(sql).endswith(f"LIMIT {LIMIT_PADRAO}")


def test_sql_que_o_parser_nao_entende_e_recusado():
    with pytest.raises(SqlInseguro):
        validar_e_finalizar_sql("SELECT FROM WHERE :cliente_caso_id (((")


@pytest.mark.parametrize(
    "sql",
    [
        # nome entre crases: invisível para a regex, pego pela árvore
        f"SELECT `sleep`(600) FROM notas n {_FILTRO}",
        f"SELECT `BENCHMARK`(1000000, 1) FROM notas n {_FILTRO}",
        f"SELECT WAIT_FOR_EXECUTED_GTID_SET('x', 600) FROM notas n {_FILTRO}",
        f"SELECT n.id FROM notas n {_FILTRO} LIMIT 10 FOR SHARE",
    ],
)
def test_rejeita_funcao_entre_crases_espera_e_trava(sql):
    with pytest.raises(SqlInseguro):
        validar_e_finalizar_sql(sql)


@pytest.mark.parametrize("limite", ["2.5", "1e3"])
def test_limit_nao_inteiro_e_sql_inseguro_e_nao_erro_500(limite):
    with pytest.raises(SqlInseguro, match="inteiro"):
        validar_e_finalizar_sql(f"SELECT n.id FROM notas n {_FILTRO} LIMIT {limite}")


def test_caracteres_especiais_dentro_de_texto_nao_sao_confundidos_com_sql():
    """`#`, `--`, `@` e palavras proibidas dentro de um literal são dado da
    busca (ex.: lixa nº 80), não comentário nem comando."""
    sql = (
        "SELECT i.descricao_original FROM itens_nota i JOIN notas n ON n.id = i.nota_id "
        f"{_FILTRO} AND i.descricao_original LIKE '%#80%' "
        "AND i.descricao_original NOT LIKE '%--%' AND n.emitente_nome <> 'a@b.com' "
        "AND i.descricao_original NOT LIKE '%INTO%' AND i.descricao_original <> 'x\\'#'"
    )
    assert validar_e_finalizar_sql(sql).startswith(sql)


def test_placeholder_so_dentro_de_texto_nao_conta_como_filtro():
    with pytest.raises(SqlInseguro, match="cliente_caso_id"):
        validar_e_finalizar_sql(
            "SELECT n.id FROM notas n WHERE n.situacao = 'autorizada' "
            "AND n.emitente_nome <> ':cliente_caso_id'"
        )


def test_contagem_itens_e_tabela_permitida():
    sql = (
        "SELECT c.unidade_final, SUM(c.quantidade_convertida) FROM contagem_itens c "
        "WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou' "
        "GROUP BY c.unidade_final"
    )
    assert "contagem_itens" in validar_e_finalizar_sql(sql)


def test_contagem_itens_continua_exigindo_cliente_caso_id():
    sql = "SELECT c.situacao FROM contagem_itens c WHERE c.situacao = 'entrou'"
    with pytest.raises(SqlInseguro, match="cliente_caso_id"):
        validar_e_finalizar_sql(sql)


def test_notas_com_contagem_itens_exige_situacao_da_propria_nota():
    """contagem_itens.situacao não pode satisfazer a exigência de notas.situacao."""
    so_da_contagem = (
        "SELECT n.id FROM notas n JOIN itens_nota i ON i.nota_id = n.id "
        "JOIN contagem_itens c ON c.item_nota_id = i.id "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou'"
    )
    with pytest.raises(SqlInseguro, match="situacao"):
        validar_e_finalizar_sql(so_da_contagem)
    com_as_duas = so_da_contagem + " AND n.situacao = 'autorizada'"
    assert validar_e_finalizar_sql(com_as_duas).endswith(f"LIMIT {LIMIT_PADRAO}")


def test_tabela_fora_da_whitelist_continua_recusada_junto_de_contagem_itens():
    sql = (
        "SELECT c.situacao FROM contagem_itens c, usuarios u "
        "WHERE c.cliente_caso_id = :cliente_caso_id"
    )
    with pytest.raises(SqlInseguro, match="usuarios"):
        validar_e_finalizar_sql(sql)


def test_contagem_itens_sem_notas_exige_situacao_da_contagem():
    """Sem notas na consulta, a situacao da contagem é o que separa o que entrou
    do que ficou fora: somar sem ela inclui devolução, 'fora' e canceladas."""
    sem_situacao = (
        "SELECT i.unidade, SUM(i.quantidade) FROM itens_nota i "
        "JOIN contagem_itens c ON c.item_nota_id = i.id "
        "WHERE c.cliente_caso_id = :cliente_caso_id GROUP BY i.unidade"
    )
    with pytest.raises(SqlInseguro, match="situacao da contagem"):
        validar_e_finalizar_sql(sem_situacao)
    com_situacao = sem_situacao.replace(
        "GROUP BY", "AND c.situacao = 'entrou' GROUP BY"
    )
    assert validar_e_finalizar_sql(com_situacao).endswith(f"LIMIT {LIMIT_PADRAO}")


def test_situacao_citada_so_em_alias_ou_literal_nao_satisfaz_a_contagem():
    so_no_alias = (
        "SELECT c.quantidade_convertida AS situacao FROM contagem_itens c "
        "WHERE c.cliente_caso_id = :cliente_caso_id"
    )
    with pytest.raises(SqlInseguro, match="situacao da contagem"):
        validar_e_finalizar_sql(so_no_alias)
    em_literal = (
        "SELECT c.quantidade_convertida FROM contagem_itens c "
        "WHERE c.cliente_caso_id = :cliente_caso_id AND c.motivo <> 'situacao'"
    )
    with pytest.raises(SqlInseguro, match="situacao da contagem"):
        validar_e_finalizar_sql(em_literal)


# Política de notas canceladas: escopo, forma exata e prova para a observação.
from app.core import sql_seguranca
from app.core.sql_seguranca import (
    contagem_sem_notas,
    le_so_catalogo,
    motivo_sem_prova_da_situacao,
    situacao_das_notas_provada,
)

N = "SELECT n.id FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id"
B = "SELECT n.id FROM notas n JOIN itens_nota i ON i.nota_id = n.id JOIN contagem_itens c ON c.item_nota_id = i.id WHERE n.cliente_caso_id = :cliente_caso_id"
F = "n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'autorizada'"
IN2 = " AND n.situacao IN ('autorizada','cancelada')"
SO_CONT = "SELECT i.id AS item_id, c.situacao FROM itens_nota i JOIN contagem_itens c ON c.item_nota_id = i.id WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou'"
SO_ITENS = "SELECT i.id AS item_id FROM itens_nota i JOIN produtos_canonicos p ON p.id = i.produto_canonico_id WHERE p.cliente_caso_id = :cliente_caso_id"
CAT = "SELECT p.id, p.nome_canonico FROM produtos_canonicos p WHERE p.cliente_caso_id = :cliente_caso_id"


@pytest.mark.parametrize("sql", [
    N + IN2,
    N + " AND n.situacao IN ('AUTORIZADA', 'CANCELADA')",
    N + " AND n.situacao IN ('autorizada')",
    N + " AND 'autorizada' = n.situacao",
    N + " AND (n.situacao = 'autorizada')",
    N + " AND n.situacao = 'cancelada'",
    "SELECT `n`.`id` FROM `notas` `n` WHERE `n`.`cliente_caso_id` = :cliente_caso_id AND `n`.`situacao` = 'autorizada'",
    "SELECT COUNT(*) AS total FROM notas WHERE cliente_caso_id = :cliente_caso_id AND situacao = 'AUTORIZADA'",
    B + " AND c.situacao = 'entrou' AND n.situacao = 'autorizada'",
    "SELECT i.id FROM itens_nota i LEFT JOIN notas n ON n.id = i.nota_id WHERE " + F,
    "SELECT n.id FROM notas n JOIN notas m ON m.id = n.id WHERE " + F + " AND m.situacao = 'cancelada'",
    N + " AND n.situacao = 'autorizada' UNION " + N + " AND n.situacao = 'cancelada'",
    "SELECT i.id FROM itens_nota i WHERE i.nota_id IN (SELECT n.id FROM notas n WHERE " + F + ")",
    "SELECT x.id FROM (SELECT n.id FROM notas n WHERE " + F + ") x",
    N + IN2 + " AND n.situacao = 'autorizada'",
    "SELECT i.unidade FROM notas n JOIN itens_nota i ON i.nota_id = n.id WHERE " + F + " GROUP BY i.unidade WITH ROLLUP",
])
def test_formas_de_politica_sem_escolha_preservam_sql(sql):
    assert validar_e_finalizar_sql(sql) == sql + " LIMIT 200"


_PARECERES_SEM_POLITICA = [
    "SELECT SUM(n.valor_total) AS situacao FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id",
    "SELECT COUNT(n.situacao) AS q FROM notas n JOIN itens_nota i ON i.nota_id = n.id JOIN contagem_itens c ON c.item_nota_id = i.id WHERE n.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou'",
    "SELECT SUM(n.valor_total) FROM notas n JOIN contagem_itens c ON 1 = 1 LEFT JOIN itens_nota i ON c.item_nota_id = i.id AND i.nota_id = n.id WHERE n.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou'",
    "SELECT SUM(i.valor_total) FROM itens_nota i JOIN contagem_itens c ON 1 = 1 LEFT JOIN notas n ON c.item_nota_id = i.id AND i.nota_id = n.id WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou'",
]


@pytest.mark.parametrize("escolha", [None, "excluir", "incluir", "somente"])
@pytest.mark.parametrize("sql", _PARECERES_SEM_POLITICA)
def test_pareceres_sem_politica_sao_recusados_em_toda_escolha(sql, escolha):
    with pytest.raises(SqlInseguro, match="^A consulta usa a tabela notas"):
        validar_e_finalizar_sql(sql, escolha)


@pytest.mark.parametrize("sql", [
    N,
    N + " AND n.situacao <> 'cancelada'",
    N + " AND n.situacao NOT IN ('cancelada')",
    N.replace("n.id", "n.situacao"),
    B + " AND c.situacao = 'entrou'",
    "SELECT n.id FROM notas n JOIN itens_nota i ON i.nota_id = n.id AND n.situacao = 'autorizada' WHERE n.cliente_caso_id = :cliente_caso_id",
    N + " HAVING n.situacao = 'autorizada'",
    N + " ORDER BY n.situacao = 'autorizada'",
    N + " OR n.situacao = 'autorizada'",
    N + " AND (n.situacao = 'autorizada' OR 1 = 1)",
    N + " AND NOT (n.situacao = 'cancelada')",
    N + " AND CASE WHEN n.situacao = 'autorizada' THEN 1 ELSE 0 END = 1",
    N + " AND LOWER(n.situacao) = 'autorizada'",
    N + " AND n.situacao IN ('autorizada','x')",
    N + " AND n.situacao = 'autorizadas'",
    N + " AND n.situacao IN (SELECT 'autorizada')",
    N + " AND n.situacao IN ('autorizada', NULL)",
    N + " AND n.situacao = 0",
    N + " AND n.situacao <=> 'autorizada'",
    N + " AND n.situacao LIKE 'autorizada'",
    N + " AND n.situacao = n.situacao",
    N + " AND 'autorizada' = 'autorizada'",
    N + " AND n.situacao = 'autorizada' = 0",
    N + " AND n.situacao COLLATE utf8mb4_bin = 'autorizada'",
    N + " AND n.situacao = 'autorizada' XOR 1",
    B + " AND situacao = 'autorizada'",
    "SELECT n.id FROM notas n JOIN (SELECT 1 AS id) x ON 1 = 1 WHERE n.cliente_caso_id = :cliente_caso_id AND situacao = 'autorizada'",
    N + " AND notas.situacao = 'autorizada'",
    N + " AND x.n.situacao = 'autorizada'",
    N + " AND n.situacao = 'autorizada' AND n.situacao = 'cancelada'",
    "SELECT n.id FROM notas n JOIN notas m ON m.id = n.id WHERE " + F,
    N + " AND n.situacao = 'autorizada' UNION " + N,
    N + " AND n.situacao = 'autorizada' AND n.id IN (SELECT m.id FROM notas m)",
    N + " AND n.situacao = 'autorizada' AND EXISTS (SELECT 1 FROM notas m)",
    "SELECT (SELECT SUM(m.valor_total) FROM notas m) AS t FROM notas n WHERE " + F,
    "SELECT x.id FROM (" + N + ") x WHERE x.situacao = 'autorizada'",
    N + " AND N.situacao = 'autorizada'",
])
def test_mencao_e_forma_fora_do_where_nao_provam_politica(sql):
    with pytest.raises(SqlInseguro, match="^A consulta usa a tabela notas"):
        validar_e_finalizar_sql(sql)


@pytest.mark.parametrize("escolha", [None, "excluir"])
@pytest.mark.parametrize("sql", [
    "SELECT SUM(N.valor_total) AS total FROM notas N JOIN (SELECT 'autorizada' AS situacao) n ON 1 = 1 WHERE N.cliente_caso_id = :cliente_caso_id AND n.situacao = 'autorizada'",
    "SELECT SUM(N.valor_total) AS total FROM notas N JOIN notas n ON n.id = (SELECT MIN(m.id) FROM notas m WHERE m.cliente_caso_id = :cliente_caso_id AND m.situacao = 'autorizada') WHERE N.cliente_caso_id = :cliente_caso_id AND n.situacao = 'autorizada'",
    "SELECT (SELECT SUM(N.valor_total) FROM notas N WHERE N.cliente_caso_id = n.cliente_caso_id AND n.situacao = 'autorizada') AS total FROM notas n WHERE " + F + " LIMIT 1",
    "SELECT notas.id FROM notas JOIN NOTAS ON 1 = 1 WHERE notas.cliente_caso_id = :cliente_caso_id AND notas.situacao = 'autorizada'",
    "SELECT SUM(N.valor_total) AS total FROM notas N JOIN (VALUES ROW('autorizada')) AS n (situacao) ON 1 = 1 WHERE N.cliente_caso_id = :cliente_caso_id AND N.situacao = 'autorizada'",
])
def test_fontes_que_diferem_so_na_caixa_sao_recusadas(sql, escolha):
    with pytest.raises(SqlInseguro, match="diferem só em maiúsculas"):
        validar_e_finalizar_sql(sql, escolha)


@pytest.mark.parametrize("sql", [
    "SELECT SUM(x.v) AS t FROM (WITH notas AS (SELECT c.quantidade_convertida AS valor_total, 'autorizada' AS situacao, c.cliente_caso_id AS cliente_caso_id FROM contagem_itens c) SELECT n.valor_total AS v FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'autorizada') x",
    "SELECT x.v FROM (WITH itens_nota AS (SELECT 1 AS v) SELECT v FROM itens_nota) x WHERE 1 = 1 AND :cliente_caso_id = :cliente_caso_id",
    "SELECT N.id FROM notas N JOIN (WITH n AS (SELECT 1 AS id) SELECT id FROM n) x ON 1 = 1 WHERE N.cliente_caso_id = :cliente_caso_id AND N.situacao = 'autorizada'",
])
def test_cte_em_qualquer_posicao_e_recusada(sql):
    with pytest.raises(SqlInseguro, match="CTE"):
        validar_e_finalizar_sql(sql)


@pytest.mark.parametrize("escolha", [None, "excluir", "incluir"])
@pytest.mark.parametrize("fonte, filtro, mensagem", [
    (", LATERAL (SELECT n.situacao AS s) x", "x.s = 'AUTORIZADA'", "LATERAL"),
    (" JOIN LATERAL (SELECT n.situacao AS s) x ON TRUE", "x.s = 'AUTORIZADA'", "LATERAL"),
    (", LATERAL (SELECT n.cancelada_em AS ce) x", "x.ce IS NULL", "LATERAL"),
    (", JSON_TABLE(JSON_ARRAY(n.situacao), '$[*]' COLUMNS (s VARCHAR(20) PATH '$')) j", "j.s = 'AUTORIZADA'", "JSON_TABLE"),
])
def test_fontes_laterais_nao_contornam_politica(fonte, filtro, mensagem, escolha):
    sql = "SELECT SUM(n.valor_total) AS t FROM notas n" + fonte + " WHERE n.cliente_caso_id = :cliente_caso_id" + IN2 + " AND " + filtro
    with pytest.raises(SqlInseguro, match=mensagem):
        validar_e_finalizar_sql(sql, escolha)


def test_lateral_e_recusada_antes_da_colisao_de_caixa():
    sql = "SELECT SUM(N.valor_total) AS total FROM notas N, LATERAL (SELECT 'autorizada' AS situacao) n WHERE N.cliente_caso_id = :cliente_caso_id AND N.situacao = 'autorizada'"
    with pytest.raises(SqlInseguro, match="LATERAL"):
        validar_e_finalizar_sql(sql)


@pytest.mark.parametrize("escolha, condicao, aceita", [
    ("excluir", "n.situacao = 'AUTORIZADA'", True),
    ("excluir", "n.situacao IN ('autorizada','cancelada')", False),
    ("excluir", "n.situacao IN ('autorizada','cancelada') AND n.situacao = 'autorizada'", True),
    ("excluir", "n.situacao = 'cancelada'", False),
    ("incluir", "n.situacao IN ('AUTORIZADA','CANCELADA')", True),
    ("incluir", "n.situacao = 'autorizada'", False),
    ("incluir", "n.situacao IN ('autorizada','cancelada') AND n.situacao = 'autorizada'", False),
    ("incluir", "n.situacao IN ('autorizada','cancelada') AND n.cancelada_em IS NULL", False),
    ("incluir", "n.situacao IN ('autorizada','cancelada') AND n.situacao <> 'cancelada'", False),
    ("somente", "n.situacao = 'CANCELADA'", True),
    ("somente", "n.situacao IN ('cancelada')", True),
    ("somente", "n.situacao = 'autorizada'", False),
])
def test_escolha_exige_valores_exatos(escolha, condicao, aceita):
    sql = N + " AND " + condicao
    if aceita:
        assert validar_e_finalizar_sql(sql, escolha) == sql + " LIMIT 200"
    else:
        with pytest.raises(SqlInseguro, match="^A consulta usa a tabela notas"):
            validar_e_finalizar_sql(sql, escolha)


@pytest.mark.parametrize("sql, aceita", [
    (B + IN2 + " AND c.situacao = 'entrou'", True),
    ("SELECT n.id FROM notas n JOIN itens_nota i ON i.nota_id = n.id AND n.situacao = 'autorizada' WHERE n.cliente_caso_id = :cliente_caso_id" + IN2, False),
    (N.replace("n.id", "SUM(CASE WHEN n.situacao = 'autorizada' THEN n.valor_total ELSE 0 END)") + IN2, False),
    (N.replace("n.id", "SUM(IF(n.cancelada_em IS NULL, n.valor_total, 0))") + IN2, False),
    (N.replace("SELECT n.id", "SELECT n.id, n.situacao") + IN2, True),
    (N.replace("SELECT n.id", "SELECT n.situacao AS situacao_nota") + IN2, True),
    (N.replace("SELECT n.id", "SELECT n.situacao AS s, COUNT(*)") + IN2 + " GROUP BY n.situacao HAVING s = 'autorizada'", False),
    (N + IN2 + " GROUP BY n.situacao", True),
    (N + IN2 + " AND n.id IN (" + N + IN2 + ")", True),
    (N + IN2 + " AND n.id IN (" + N + IN2 + " AND n.cancelada_em IS NULL)", False),
    (N + IN2 + " AND EXISTS (SELECT 1 FROM itens_nota i WHERE i.nota_id = n.id AND n.situacao = 'autorizada')", False),
    (N + IN2 + " AND 'autorizada' IN (SELECT m.situacao FROM notas m WHERE m.id = n.id AND m.cliente_caso_id = :cliente_caso_id AND m.situacao IN ('autorizada','cancelada'))", False),
])
def test_incluir_recusa_restricoes_extras_e_respeita_sombreamento(sql, aceita):
    if aceita:
        assert validar_e_finalizar_sql(sql, "incluir") == sql + " LIMIT 200"
    else:
        with pytest.raises(SqlInseguro, match="^A consulta usa a tabela notas"):
            validar_e_finalizar_sql(sql, "incluir")


@pytest.mark.parametrize("local", ["WHERE", "ON"])
def test_incluir_recusa_situacao_renomeada_em_derivada(local):
    sql = "SELECT SUM(n.valor_total) AS t FROM notas n JOIN (SELECT m.id, m.situacao AS s FROM notas m WHERE m.cliente_caso_id = :cliente_caso_id AND m.situacao IN ('autorizada','cancelada')) x ON x.id = n.id"
    filtro = " AND x.s = 'AUTORIZADA'"
    sql += (filtro if local == "ON" else "") + " WHERE n.cliente_caso_id = :cliente_caso_id" + IN2
    sql += filtro if local == "WHERE" else ""
    with pytest.raises(SqlInseguro, match="^A consulta usa a tabela notas"):
        validar_e_finalizar_sql(sql, "incluir")


@pytest.mark.parametrize("escolha", ["excluir", "incluir", "somente"])
@pytest.mark.parametrize("sql", [SO_CONT, SO_CONT.replace("= 'entrou'", "IN ('entrou','fora')"), CAT])
def test_contagem_ligada_e_catalogo_continuam_aceitos_com_aviso_na_rota(sql, escolha):
    assert validar_e_finalizar_sql(sql, escolha) == sql + " LIMIT 200"


@pytest.mark.parametrize("escolha", ["incluir", "somente"])
@pytest.mark.parametrize("sql", [
    SO_ITENS,
    "SELECT i.id FROM itens_nota i WHERE i.nota_id IN (" + N + " AND n.situacao = 'cancelada')",
    "SELECT i.unidade, SUM(i.quantidade) AS t FROM itens_nota i WHERE i.produto_canonico_id = 3 AND EXISTS (SELECT 1 FROM contagem_itens c WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou') GROUP BY i.unidade",
    "SELECT x.kg FROM (SELECT SUM(c.quantidade_convertida) AS kg FROM contagem_itens c WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou') x",
    SO_CONT + " UNION " + SO_CONT,
    "SELECT SUM(i.quantidade) AS t FROM contagem_itens c JOIN itens_nota i ON 1 = 1 WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou'",
    "SELECT (SELECT SUM(i.valor_total) FROM itens_nota i) AS t FROM contagem_itens c WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou'",
    "SELECT i.id FROM contagem_itens c LEFT JOIN itens_nota i ON c.item_nota_id = i.id WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou'",
])
def test_excecao_da_contagem_exige_raiz_e_itens_ligados_no_mesmo_select(sql, escolha):
    with pytest.raises(SqlInseguro, match="^Com a opção") as erro:
        validar_e_finalizar_sql(sql, escolha)
    assert str(erro.value).endswith("junte itens_nota por i.nota_id = n.id.")
    assert "contagem_itens" not in str(erro.value)


@pytest.mark.parametrize("escolha, condicao", [("incluir", IN2), ("somente", " AND n.situacao = 'cancelada'")])
def test_union_com_forma_correta_continua_recusado_sem_notas_na_raiz(escolha, condicao):
    # Falso positivo conservador aceito em D3.4(a), mesmo com a forma nos dois ramos.
    sql = N.replace("SELECT n.id", "SELECT n.situacao") + condicao
    with pytest.raises(SqlInseguro, match="^Com a opção"):
        validar_e_finalizar_sql(sql + " UNION " + sql, escolha)


def test_excluir_permite_itens_sem_notas_e_left_join_mas_recusa_union_misto():
    assert validar_e_finalizar_sql(SO_ITENS, "excluir") == SO_ITENS + " LIMIT 200"
    sql = "SELECT i.id FROM itens_nota i LEFT JOIN notas n ON n.id = i.nota_id WHERE " + F
    assert validar_e_finalizar_sql(sql, "excluir") == sql + " LIMIT 200"
    with pytest.raises(SqlInseguro, match="^A consulta usa a tabela notas"):
        validar_e_finalizar_sql(N + " AND n.situacao = 'autorizada' UNION " + N + " AND n.situacao = 'cancelada'", "excluir")


def test_contagem_sem_situacao_continua_recusada_com_incluir():
    with pytest.raises(SqlInseguro, match="situacao da contagem"):
        validar_e_finalizar_sql("SELECT SUM(c.quantidade_convertida) AS kg FROM contagem_itens c WHERE c.cliente_caso_id = :cliente_caso_id", "incluir")


@pytest.mark.parametrize("escolha, rotulo, forma", [
    ("excluir", "Sem canceladas", "n.situacao = 'autorizada'"),
    ("incluir", "Incluir canceladas", "n.situacao IN ('autorizada', 'cancelada')"),
    ("somente", "Só canceladas", "n.situacao = 'cancelada'"),
])
def test_recusa_explica_rotulo_e_forma(escolha, rotulo, forma):
    with pytest.raises(SqlInseguro) as erro:
        validar_e_finalizar_sql(N, escolha)
    assert rotulo in str(erro.value) and forma in str(erro.value)
    assert str(erro.value).endswith(".")


def test_recusa_sem_escolha_explica_tres_formas():
    with pytest.raises(SqlInseguro) as erro:
        validar_e_finalizar_sql(N)
    for forma in ("n.situacao = 'autorizada'", "n.situacao IN ('autorizada', 'cancelada')", "n.situacao = 'cancelada'"):
        assert forma in str(erro.value)


def test_escolha_invalida_e_recusada():
    with pytest.raises(SqlInseguro, match="Opção de notas canceladas inválida"):
        validar_e_finalizar_sql(N, "todas")


def test_erro_inesperado_da_analise_e_cobertura_incompleta_fecham_a_trava(monkeypatch):
    def falha(_):
        raise RuntimeError("falha sintética")
    monkeypatch.setattr(sql_seguranca, "_ocorrencias_de_notas", falha)
    with pytest.raises(SqlInseguro, match="Não foi possível conferir") as erro:
        validar_e_finalizar_sql(N + " AND n.situacao = 'autorizada'")
    assert isinstance(erro.value.__cause__, RuntimeError)
    monkeypatch.setattr(sql_seguranca, "_ocorrencias_de_notas", lambda _: [])
    with pytest.raises(SqlInseguro, match="^A consulta usa a tabela notas"):
        validar_e_finalizar_sql(N + " AND n.situacao = 'autorizada'")


_PROVAS = [
    (B + " AND n.situacao = 'autorizada' AND c.situacao = 'entrou'", None, False),
    ("SELECT i.id FROM notas n, itens_nota i WHERE " + F + " AND i.nota_id = n.id", None, False),
    ("SELECT i.id FROM notas n INNER JOIN itens_nota i ON n.id = i.nota_id WHERE " + F, None, False),
    ("SELECT i.id FROM notas n CROSS JOIN itens_nota i ON i.nota_id = n.id WHERE " + F, None, False),
    ("SELECT i.id FROM notas n STRAIGHT_JOIN itens_nota i ON i.nota_id = n.id WHERE " + F, None, False),
    ("SELECT i.id FROM notas n JOIN itens_nota i ON i.nota_id = i.nota_id WHERE " + F, "itens_sem_nota", False),
    ("SELECT i.id FROM itens_nota i LEFT JOIN notas n ON n.id = i.nota_id WHERE " + F, "itens_sem_nota", False),
    ("SELECT i.id FROM notas n JOIN itens_nota i ON (i.nota_id = n.id OR 1 = 1) WHERE " + F, "itens_sem_nota", False),
    ("SELECT i.id FROM notas n NATURAL JOIN itens_nota i WHERE " + F, "itens_sem_nota", False),
    ("SELECT d.t FROM notas n JOIN (SELECT SUM(i.valor_total) AS t FROM itens_nota i JOIN notas m ON 1 = 1 WHERE m.situacao = 'autorizada') d ON 1 = 1 WHERE " + F, "itens_sem_nota", False),
    (N + " AND n.situacao = 'autorizada' AND n.id IN (SELECT i.nota_id FROM itens_nota i)", "itens_sem_nota", False),
    (B.replace("c.item_nota_id = i.id", "1 = 1") + " AND n.situacao = 'autorizada'", "contagem_sem_nota", True),
    ("SELECT (SELECT SUM(c.quantidade_convertida) FROM contagem_itens c WHERE c.situacao = 'entrou') AS t FROM notas n WHERE " + F, "calculo_separado", True),
    ("SELECT d.t FROM notas n JOIN (SELECT SUM(c.quantidade_convertida) AS t FROM contagem_itens c WHERE c.situacao = 'entrou') d ON 1 = 1 WHERE " + F, "contagem_sem_nota", True),
    (SO_CONT + " UNION " + SO_CONT, "consulta_composta", True),
    (SO_CONT, "sem_notas", True),
    (N + " AND n.situacao = 'autorizada' GROUP BY n.situacao ORDER BY n.situacao LIMIT 1", "limite_sobre_situacao", False),
    (N.replace("SELECT n.id", "SELECT n.situacao AS s") + " AND n.situacao = 'autorizada' ORDER BY s LIMIT 5", "limite_sobre_situacao", False),
    (N.replace("SELECT n.id", "SELECT n.id, n.situacao") + " AND n.situacao = 'autorizada' ORDER BY 2 LIMIT 5", "limite_sobre_situacao", False),
    (N.replace("SELECT n.id", "SELECT n.id, n.situacao") + " AND n.situacao = 'autorizada' GROUP BY 2 LIMIT 5", "limite_sobre_situacao", False),
    (N + " AND n.situacao = 'autorizada' ORDER BY n.cancelada_em DESC LIMIT 10", "limite_sobre_situacao", False),
    ("SELECT n.id FROM notas n JOIN (SELECT m.id FROM notas m WHERE m.situacao = 'autorizada' ORDER BY m.situacao LIMIT 3) d ON d.id = n.id WHERE " + F, "limite_sobre_situacao", False),
    (N + " AND n.situacao = 'autorizada' ORDER BY n.situacao LIMIT 200", None, False),
    (N + " AND n.situacao = 'autorizada' ORDER BY n.data_emissao LIMIT 10", None, False),
    (B + " AND n.situacao = 'autorizada' AND i.produto_canonico_id IN (SELECT p.id FROM produtos_canonicos p)", None, False),
    (N + " AND n.situacao = 'autorizada' AND n.id IN (SELECT m.id FROM notas m WHERE m.situacao = 'autorizada' AND m.cliente_caso_id = :cliente_caso_id)", None, False),
    ("SELECT (SELECT SUM(i.valor_total) FROM itens_nota i) AS t FROM notas n WHERE " + F, "calculo_separado", False),
    ("SELECT d.t FROM notas n JOIN (SELECT SUM(i.valor_total) AS t FROM itens_nota i WHERE i.produto_canonico_id = 5) d ON 1 = 1 WHERE " + F, "itens_sem_nota", False),
    (N + " AND n.situacao = 'autorizada' AND EXISTS (SELECT 1 FROM itens_nota i WHERE i.nota_id = n.id)", "itens_sem_nota", False),
    (N + " AND n.situacao = 'autorizada' ORDER BY (SELECT 1)", "calculo_separado", False),
    ("SELECT n.id FROM notas n JOIN itens_nota i ON i.nota_id = N.id WHERE " + F, "itens_sem_nota", False),
]


@pytest.mark.parametrize("sql, motivo, contagem_sem_ligacao", _PROVAS)
def test_prova_da_observacao_exige_ligacao_em_cada_escopo(sql, motivo, contagem_sem_ligacao):
    sql_final = sql if "LIMIT" in sql else sql + " LIMIT 200"
    assert motivo_sem_prova_da_situacao(sql_final) == motivo
    assert situacao_das_notas_provada(sql_final) is (motivo is None)
    assert contagem_sem_notas(sql_final) is contagem_sem_ligacao


@pytest.mark.parametrize("limite, motivo", [
    ("LIMIT 200 OFFSET 1", "limite_sobre_situacao"),
    ("LIMIT 1, 200", "limite_sobre_situacao"),
    ("LIMIT 200 OFFSET 0", None),
    ("LIMIT 200", None),
])
def test_offset_sobre_situacao_tira_prova_mas_nao_bloqueia(limite, motivo):
    sql = "SELECT SUM(n.valor_total) AS total FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id" + IN2 + " GROUP BY n.situacao ORDER BY n.situacao DESC " + limite
    assert validar_e_finalizar_sql(sql, "incluir") == sql
    assert motivo_sem_prova_da_situacao(sql) == motivo
    assert situacao_das_notas_provada(sql) is (motivo is None)
    assert contagem_sem_notas(sql) is False


def test_funcoes_de_prova_nao_levantam_em_sql_invalido():
    sql = "SELECT FROM WHERE"
    assert motivo_sem_prova_da_situacao(sql) == "erro"
    assert situacao_das_notas_provada(sql) is False
    assert contagem_sem_notas(sql) is False
    assert le_so_catalogo(sql) is False


@pytest.mark.parametrize("sql, esperado", [(CAT, True), (SO_ITENS, False), (SO_CONT, False), (N, False)])
def test_so_catalogo_exige_conjunto_exato_de_tabelas(sql, esperado):
    assert le_so_catalogo(sql) is esperado


@pytest.mark.parametrize("escolha", [None, "excluir", "incluir", "somente"])
@pytest.mark.parametrize("join", [
    "JOIN (SELECT 'autorizada' AS situacao) v USING (situacao)",
    "NATURAL JOIN (SELECT 'autorizada' AS situacao) v",
    "JOIN (VALUES ROW('autorizada')) AS v (situacao) USING (situacao)",
])
@pytest.mark.parametrize("aninhada", [False, True])
def test_join_using_ou_natural_e_recusado_em_toda_arvore(escolha, join, aninhada):
    forma = {
        None: "IN ('autorizada','cancelada')",
        "excluir": "= 'autorizada'",
        "incluir": "IN ('autorizada','cancelada')",
        "somente": "= 'cancelada'",
    }[escolha]
    sql = (
        "SELECT SUM(n.valor_total) AS t FROM notas n " + join
        + " WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao " + forma
    )
    if aninhada:
        sql = "SELECT x.t FROM (" + sql + ") x"
    with pytest.raises(SqlInseguro, match="JOIN com USING ou NATURAL"):
        validar_e_finalizar_sql(sql, escolha)


@pytest.mark.parametrize("projecao", ["*", "m.*"])
@pytest.mark.parametrize("local", ["WHERE", "ON", "IN"])
def test_incluir_recusa_asterisco_na_derivada_filtrada_por_situacao(projecao, local):
    derivada = (
        "SELECT " + projecao + " FROM notas m WHERE m.cliente_caso_id = :cliente_caso_id "
        "AND m.situacao IN ('autorizada','cancelada')"
    )
    base = "SELECT SUM(n.valor_total) AS t FROM notas n"
    filtro = " AND x.situacao = 'AUTORIZADA'"
    if local == "IN":
        sql = base + " WHERE n.cliente_caso_id = :cliente_caso_id" + IN2
        sql += " AND n.id IN (SELECT x.id FROM (" + derivada + ") x WHERE x.situacao = 'AUTORIZADA')"
    else:
        sql = base + " JOIN (" + derivada + ") x ON x.id = n.id"
        sql += (filtro if local == "ON" else "") + " WHERE n.cliente_caso_id = :cliente_caso_id" + IN2
        sql += filtro if local == "WHERE" else ""
    with pytest.raises(SqlInseguro, match="^A consulta usa a tabela notas"):
        validar_e_finalizar_sql(sql, "incluir")


@pytest.mark.parametrize("fonte", ["produtos_canonicos n", "(SELECT 1 AS z) n"])
@pytest.mark.parametrize("filtro", ["situacao = 'autorizada'", "cancelada_em IS NULL"])
def test_alias_sombreado_nao_esconde_restricao_sem_qualificador(fonte, filtro):
    sql = N + IN2 + " AND EXISTS (SELECT 1 FROM " + fonte + " WHERE " + filtro + ")"
    with pytest.raises(SqlInseguro, match="^A consulta usa a tabela notas"):
        validar_e_finalizar_sql(sql, "incluir")


@pytest.mark.parametrize("sql", [
    N + IN2 + " AND N.situacao = 'autorizada'",
    N + IN2 + " AND N.cancelada_em IS NULL",
    "SELECT notas.id FROM notas WHERE notas.cliente_caso_id = :cliente_caso_id "
    "AND notas.situacao IN ('autorizada','cancelada') AND NOTAS.situacao = 'autorizada'",
])
def test_incluir_recusa_outra_restricao_com_caixa_diferente(sql):
    with pytest.raises(SqlInseguro, match="^A consulta usa a tabela notas"):
        validar_e_finalizar_sql(sql, "incluir")


def test_forma_da_politica_continua_exigindo_caixa_exata():
    with pytest.raises(SqlInseguro, match="^A consulta usa a tabela notas"):
        validar_e_finalizar_sql(N + " AND N.situacao IN ('autorizada','cancelada')", "incluir")


@pytest.mark.parametrize("projecao", ["*", "n.*"])
@pytest.mark.parametrize("corte, motivo", [
    ("ORDER BY 14 DESC LIMIT 5", "limite_sobre_situacao"),
    ("GROUP BY 14 LIMIT 5", "limite_sobre_situacao"),
    ("ORDER BY 14 DESC LIMIT 200 OFFSET 1", "limite_sobre_situacao"),
    ("ORDER BY 14 DESC LIMIT 200", None),
    ("ORDER BY 14 DESC LIMIT 200 OFFSET 0", None),
])
def test_ordinal_com_asterisco_considera_situacao_no_limite(projecao, corte, motivo):
    sql = N.replace("SELECT n.id", "SELECT " + projecao) + IN2 + " " + corte
    assert validar_e_finalizar_sql(sql, "incluir") == sql
    assert motivo_sem_prova_da_situacao(sql) == motivo
    assert situacao_das_notas_provada(sql) is (motivo is None)


@pytest.mark.parametrize("sql", [
    N.replace("SELECT n.id", "SELECT COUNT(*) AS t") + IN2 + " ORDER BY 1 LIMIT 5",
    N + IN2 + " AND EXISTS (SELECT COUNT(*) FROM notas m WHERE m.cliente_caso_id = :cliente_caso_id AND m.situacao IN ('autorizada','cancelada'))",
])
def test_count_nao_e_projecao_com_asterisco(sql):
    final = validar_e_finalizar_sql(sql, "incluir")
    assert motivo_sem_prova_da_situacao(final) is None
