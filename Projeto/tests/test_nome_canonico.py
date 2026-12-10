"""
Nome canônico sem estado de conservação e sem embalagem/apresentação
(app/contagem/nome_canonico.py): o que muda o produto fica no nome, o termo em
dúvida também fica, e só é listado para o escritório.
"""

import pytest

from app.contagem.nome_canonico import (
    chave_nome_canonico,
    chave_sem_duvida,
    limpar_nome_canonico,
    termos_em_duvida,
)

CARRE = chave_nome_canonico("CARRE SUINO SADIA", "Sadia")


@pytest.mark.parametrize(
    "nome",
    [
        "CARRE SUINO CONGELADO SADIA",
        "CARRE SUI CONG SADIA IWP",
        "CARRE SUINO SADIA",
        "Carré Suíno Congelado Sadia",
        "Carré Suíno Resfriado (Sadia)",
        "CARRE SUI CONG IWP PVAR SADIA CX 18KG",
        "Carré Suíno a Vácuo Sadia",
        "Carré Suíno Sadia Bandeja",
        "Carré Suíno In Natura",
    ],
)
def test_conservacao_e_embalagem_resultam_no_mesmo_canonico(nome):
    assert chave_nome_canonico(nome, "Sadia") == CARRE


@pytest.mark.parametrize(
    "nome",
    [
        "CARRE SUINO DEFUMADO SADIA",
        "BISTECA SUINA SADIA",
        "LOMBO SUINO CONGELADO SADIA",
        "CARRE SUINO TEMPERADO CONG SADIA",
        "CARRE SUINO FATIADO SADIA",  # em dúvida: não decide sozinho
    ],
)
def test_o_que_muda_o_produto_continua_separando(nome):
    assert chave_nome_canonico(nome, "Sadia") != CARRE


def test_marca_diferente_e_outro_canonico():
    assert chave_nome_canonico("CARRE SUINO SADIA", "Perdigão") != CARRE
    assert chave_nome_canonico("CARRE SUINO", None) != CARRE


def test_sufixo_sem_marca_do_worker_nao_separa():
    assert chave_nome_canonico("Linguiça Toscana (sem marca)", None) == chave_nome_canonico(
        "Linguiça Toscana", None
    )


def test_int_fica_no_nome_porque_pode_ser_integral():
    assert chave_nome_canonico("ARROZ INT TIO JOAO", None) != chave_nome_canonico("ARROZ TIO JOAO", None)
    assert termos_em_duvida("ARROZ INT TIO JOAO") == {"INT"}
    # "inteiro" é apresentação e sai
    assert chave_nome_canonico("FRANGO INTEIRO CONG SADIA", "Sadia") == chave_nome_canonico(
        "FRANGO SADIA", "Sadia"
    )


def test_termo_em_duvida_so_casa_pela_chave_sem_duvida():
    nome = "CARRE SUINO FATIADO SADIA"
    assert termos_em_duvida(nome) == {"FATIADO"}
    assert chave_sem_duvida(nome, "Sadia") == chave_sem_duvida("CARRE SUINO SADIA", "Sadia")
    assert termos_em_duvida("Peito de Frango Sem Pele Sadia") == {"SEM PELE"}
    assert termos_em_duvida("CARRE SUINO SADIA") == set()


@pytest.mark.parametrize(
    "nome, esperado",
    [
        ("Carré Suíno Congelado Sadia", "Carré Suíno Sadia"),
        ("CARRE SUI CONG SADIA IWP", "CARRE SUI SADIA"),
        ("Carré Suíno a Vácuo Sadia 18kg", "Carré Suíno Sadia"),
        ("Linguiça Calabresa - Congelada - Perdigão", "Linguiça Calabresa - Perdigão"),
        ("Carré Suíno Defumado Sadia", "Carré Suíno Defumado Sadia"),
        ("Carré Suíno Fatiado Sadia", "Carré Suíno Fatiado Sadia"),
        ("Arroz Int Tio João", "Arroz Int Tio João"),
        ("Congelado", "Congelado"),  # esvaziaria o nome: devolve o original
        ("Carré Suíno (Congelado) Sadia", "Carré Suíno Sadia"),
        ("Frango, congelado, Sadia", "Frango, Sadia"),
        ("Carré Suíno Cong. Sadia IWP", "Carré Suíno Sadia"),
        ("Carré Suíno Congelado-Sadia", "Carré Suíno Sadia"),
        ("Peito de Frango c/ osso Cong", "Peito de Frango c/ osso"),
        ("Linguiça Calabresa Perdigão CX C/20 KG", "Linguiça Calabresa Perdigão"),
    ],
)
def test_limpar_nome_canonico_preserva_acento_e_caixa(nome, esperado):
    assert limpar_nome_canonico(nome) == esperado


def test_c_barra_osso_e_termo_em_duvida():
    assert termos_em_duvida("Peito de Frango c/ osso") == {"C OSSO"}
    assert termos_em_duvida("Peito de Frango s/ pele") == {"S PELE"}


def test_nobre_como_palavra_comum_nao_sai_da_chave():
    assert chave_nome_canonico("Presunto Corte Nobre Nobre", "Nobre") != chave_nome_canonico(
        "Presunto Corte", "Nobre"
    )
    assert chave_nome_canonico("Presunto Nobre", "Nobre") == chave_nome_canonico("Presunto", "Nobre")


def test_agrupar_canonicos_por_nome_e_marca_efetiva():
    from app.contagem.nome_canonico import agrupar_canonicos
    canonicos = [
        {"id": 9, "nome_canonico": "PRODUTO X CONGELADO CX 5KG", "marca": "Sadia"},
        {"id": 3, "nome_canonico": "PRODUTO X SADIA", "marca": None},
        {"id": 5, "nome_canonico": "PRODUTO X RESFRIADO IWP", "marca": "Sadia"},
        {"id": 7, "nome_canonico": "PRODUTO X", "marca": "Aurora"},
        {"id": 2, "nome_canonico": "PRODUTO Y", "marca": None},
        {"id": 1, "nome_canonico": "PRODUTO Y CX", "marca": None},
        {"id": 10, "nome_canonico": "", "marca": None},
        {"id": 11, "nome_canonico": "", "marca": None},
    ]
    assert agrupar_canonicos(canonicos) == [[1, 2], [3, 5, 9]]


@pytest.mark.parametrize("nome, marca", [
    ("PRODUTO X SADIA", None), ("PRODUTO X SADIA", "Aurora"), ("PRODUTO X", None),
])
def test_marca_efetiva_equivale_as_regras_existentes(nome, marca):
    from app.contagem.nome_canonico import marca_efetiva
    from app.workers.tasks import _marca_efetiva_canonico
    from app.scripts.propor_fusao_canonicos import marca_efetiva as marca_do_script
    assert marca_efetiva(nome, marca) == marca_do_script(nome, marca)
    assert marca_efetiva(nome, marca) == _marca_efetiva_canonico({"nome_canonico": nome, "marca": marca})


@pytest.mark.parametrize("com_grupo", [True, False])
def test_prompt_inclui_grupos_quando_existem(monkeypatch, com_grupo):
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from app.ai import consulta_nl_sql
    cliente = MagicMock()
    cliente.messages.create.return_value = SimpleNamespace(content=[SimpleNamespace(
        type="tool_use", input={"consultas": [{"finalidade": "listagem", "sql": "SELECT 1"}]}
    )])
    monkeypatch.setattr(consulta_nl_sql, "_get_client", lambda: cliente)
    canonicos = [
        {"id": 3, "nome_canonico": "PRODUTO X CX", "marca": None},
        {"id": 5, "nome_canonico": "PRODUTO X 5KG" if com_grupo else "PRODUTO Y", "marca": None},
    ]
    consulta_nl_sql.gerar_plano_consulta("Quanto de produto X?", canonicos)
    cliente.messages.create.assert_called_once()
    mensagem = "".join(b["text"] for b in cliente.messages.create.call_args.kwargs["messages"][0]["content"])
    assert ("Grupos de canônicos que são o mesmo produto" in mensagem) is com_grupo
    if com_grupo:
        assert "- ids 3, 5: PRODUTO X CX | PRODUTO X 5KG" in mensagem
    assert "use TODOS os ids do grupo" in consulta_nl_sql._SYSTEM_PROMPT
    assert "'campos_trib_ausentes'" in consulta_nl_sql._SYSTEM_PROMPT
