"""Regras de conversão de quantidade (app/contagem/regras_conversao.py) e a
precedência de `converter_item` (app/contagem/conversao.py)."""

from decimal import Decimal

import pytest

from app.contagem import motivos
from app.contagem.conversao import (
    Conversao,
    ForaDaConta,
    conferir_preco_por_kg,
    converter_item,
    converter_quantidade,
    familia_de_contagem,
)
from app.contagem.regras_conversao import (
    RegraAplicavel,
    aplicar_regra,
    escolher_regra,
    escolher_regra_caso,
    peso_unitario_na_descricao,
    validar_regra,
)

D = Decimal


def _regra(id=1, escopo="caso_unidade", **campos) -> RegraAplicavel:
    campos.setdefault("unidade_alvo", "KG")
    if escopo != "item":
        campos.setdefault("familia_unidade", "FD")
    return RegraAplicavel(id=id, escopo=escopo, **campos)


# ---------------------------------------------------------------- validação


def _ok(**campos):
    base = dict(escopo="caso_unidade", unidade_alvo="KG", familia_unidade="FD", origem_peso="descricao")
    base.update(campos)
    validar_regra(**base)


def test_regra_valida_passa():
    _ok()
    _ok(usar_contador=True)
    _ok(origem_peso="fixo", peso_kg_fixo=D("1"), unidades_por_embalagem=D("10"))
    _ok(escopo="item", familia_unidade=None, item_nota_id=5)
    _ok(escopo="produto_unidade", produto_canonico_id=3, unidade_alvo="PCT", origem_peso="nenhum", unidades_por_embalagem=D("10"))
    _ok(unidade_alvo="KG", familia_unidade="KG", origem_peso="nenhum")
    _ok(contador_modo="exato", contador=10)


@pytest.mark.parametrize(
    "campos, trecho",
    [
        (dict(escopo="geral"), "Escopo inválido"),
        (dict(unidade_alvo="LT"), "Unidade alvo inválida"),
        (dict(contador_modo="tanto"), "Modo de contador"),
        (dict(origem_peso="chute"), "Origem do peso"),
        (dict(escopo="item", familia_unidade=None), "exige o item"),
        (dict(escopo="produto_unidade"), "exige o produto"),
        (dict(familia_unidade=None), "exige a família"),
        (dict(contador_modo="exato"), "Contador exato"),
        (dict(contador_modo="exato", contador=0), "Contador exato"),
        (dict(contador=10), "só é informado"),
        (dict(usar_contador=True, unidades_por_embalagem=D("10")), "OU"),
        (dict(usar_contador=True, contador_modo="sem"), "não combina"),
        (dict(unidades_por_embalagem=D("0")), "maior que zero"),
        (dict(origem_peso="fixo"), "Peso fixo"),
        (dict(origem_peso="fixo", peso_kg_fixo=D("0")), "Peso fixo"),
        (dict(peso_kg_fixo=D("1")), "só é informado"),
        (dict(origem_peso="nenhum"), "exige o peso"),
        (dict(origem_peso="nenhum", familia_unidade="KG", unidade_alvo="PCT"), "peso do pacote"),
    ],
)
def test_regra_invalida_levanta_value_error_em_portugues(campos, trecho):
    with pytest.raises(ValueError, match=trecho):
        _ok(**campos)


# ------------------------------------------------- peso_unitario_na_descricao


@pytest.mark.parametrize(
    "descricao, colado, esperado",
    [
        ("LINGUICA 1KG", None, D("1")),
        ("QUEIJO 500G", None, D("0.5")),
        ("LINGUICA 10X1KG", None, D("1")),
        ("LINGUICA 6 X 500G", None, D("0.5")),
        ("LINGUICA 10X1KG", 10, D("1")),
        ("LINGUICA 6X1KG", 10, None),  # "n X" diferente do contador colado
        ("LINGUICA 1KG CX 12KG", None, None),  # pesos conflitantes
        ("LINGUICA 6X1KG 12KG", None, None),
        ("LINGUICA SEM PESO", None, None),
        ("", None, None),
        (None, None, None),
    ],
)
def test_peso_unitario_na_descricao(descricao, colado, esperado):
    assert peso_unitario_na_descricao(descricao, colado) == esperado


# -------------------------------------------------------------- aplicar_regra


def test_fd10_com_usar_contador_e_peso_da_descricao():
    regra = _regra(id=12, usar_contador=True, origem_peso="descricao")
    r = aplicar_regra(regra, "FD10", D("10"), "FRANGO 1KG")
    assert isinstance(r, Conversao)
    assert (r.fator, r.quantidade, r.unidade, r.origem) == (D("10"), D("100"), "KG", "regra")
    assert (r.regra_id, r.regra_escopo) == (12, "caso_unidade")
    assert "regra #12" in r.descricao_fator


def test_peso_fixo_e_unidades_por_embalagem():
    regra = _regra(origem_peso="fixo", peso_kg_fixo=D("0.5"), unidades_por_embalagem=D("12"))
    r = aplicar_regra(regra, "CX", D("3"), "QUALQUER COISA")
    assert (r.fator, r.quantidade) == (D("6"), D("18"))


def test_alvo_pct_com_unidades_por_embalagem():
    regra = _regra(unidade_alvo="PCT", unidades_por_embalagem=D("10"))
    r = aplicar_regra(regra, "FD", D("4"), "MACARRAO")
    assert (r.fator, r.quantidade, r.unidade) == (D("10"), D("40"), "PCT")


def test_alvo_pct_com_usar_contador():
    regra = _regra(unidade_alvo="PCT", usar_contador=True)
    r = aplicar_regra(regra, "FD10", D("2"), "MACARRAO")
    assert (r.fator, r.quantidade) == (D("10"), D("20"))


def test_ucom_kg_em_alvo_pct_com_peso_fixo_do_pacote():
    regra = _regra(familia_unidade="KG", unidade_alvo="PCT", origem_peso="fixo", peso_kg_fixo=D("0.5"))
    r = aplicar_regra(regra, "KG", D("100"), "MACARRAO")
    assert (r.fator, r.quantidade, r.unidade) == (D("2"), D("200"), "PCT")


def test_ucom_kg_em_alvo_kg_e_fator_um():
    regra = _regra(familia_unidade="KG", unidade_alvo="KG", origem_peso="descricao")
    r = aplicar_regra(regra, "KG", D("7"), "SEM PESO")
    assert (r.fator, r.quantidade) == (D("1"), D("7"))


@pytest.mark.parametrize(
    "regra, ucom, descricao",
    [
        (_regra(id=7, origem_peso="descricao"), "FD", "FRANGO SEM PESO"),
        (_regra(id=7, origem_peso="descricao"), "FD", "FRANGO 1KG CX 12KG"),
        (_regra(id=7, usar_contador=True, origem_peso="descricao"), "FD", "FRANGO 1KG"),  # sem contador colado
        (_regra(id=7, usar_contador=True, origem_peso="descricao"), "FD10", "FRANGO 6X1KG"),  # ambíguo
        (_regra(id=7, familia_unidade="KG", unidade_alvo="PCT", origem_peso="descricao"), "KG", "MACARRAO"),
    ],
)
def test_regra_sem_dado_para_calcular_vira_regra_nao_aplicavel(regra, ucom, descricao):
    r = aplicar_regra(regra, ucom, D("10"), descricao)
    assert isinstance(r, ForaDaConta)
    assert r.codigo == motivos.REGRA_NAO_APLICAVEL
    assert "#7" in r.motivo


def test_regra_sem_quantidade_nao_se_aplica():
    r = aplicar_regra(_regra(origem_peso="fixo", peso_kg_fixo=D("1")), "FD", None, "X")
    assert isinstance(r, ForaDaConta) and r.codigo == motivos.REGRA_NAO_APLICAVEL


# -------------------------------------------------------------- escolher_regra


def test_contador_exato_vence_qualquer_e_sem_mesmo_com_id_menor():
    qualquer = _regra(id=9, escopo="produto_unidade", origem_peso="descricao")
    sem = _regra(id=8, escopo="produto_unidade", origem_peso="descricao", contador_modo="sem")
    exato = _regra(id=2, escopo="produto_unidade", origem_peso="descricao", contador_modo="exato", contador=10)
    assert escolher_regra("FD10", regras_produto=[qualquer, sem, exato]).id == 2
    assert escolher_regra("FD12", regras_produto=[qualquer, sem, exato]).id == 9
    assert escolher_regra("FD", regras_produto=[qualquer, sem, exato]).id == 9  # empate qualquer/sem: maior id


def test_sem_so_casa_unidade_sem_digitos_ou_com_um():
    sem = _regra(id=1, escopo="produto_unidade", contador_modo="sem", origem_peso="descricao")
    assert escolher_regra("FD", regras_produto=[sem]).id == 1
    assert escolher_regra("FD1", regras_produto=[sem]).id == 1
    assert escolher_regra("FD10", regras_produto=[sem]) is None


def test_familia_diferente_nao_casa():
    r = _regra(id=1, escopo="produto_unidade", origem_peso="descricao")
    assert escolher_regra("CX", regras_produto=[r]) is None


def test_regra_de_item_vence_a_de_produto_e_so_vale_para_o_proprio_item():
    do_item = _regra(id=1, escopo="item", item_nota_id=5, origem_peso="descricao")
    de_outro = _regra(id=3, escopo="item", item_nota_id=6, origem_peso="descricao")
    produto = _regra(id=2, escopo="produto_unidade", origem_peso="descricao")
    assert escolher_regra("FD", regras_item=[do_item, de_outro], regras_produto=[produto], item_id=5).id == 1
    assert escolher_regra("FD", regras_item=[do_item, de_outro], regras_produto=[produto], item_id=7).id == 2


def test_escolher_regra_nao_olha_a_de_caso():
    caso = _regra(id=1, escopo="caso_unidade", origem_peso="descricao")
    assert escolher_regra("FD", regras_item=[], regras_produto=[]) is None
    assert escolher_regra_caso("FD", [caso]).id == 1
    assert escolher_regra_caso("CX", [caso]) is None


# ----------------------------------------------- converter_item: precedência


def _converter(ucom, qcom, descricao, utrib=None, qtrib=None, **kw):
    return converter_item(ucom, qcom, utrib, qtrib, descricao, **kw)


def test_precedencia_item_sobre_produto_sobre_automatica():
    item = _regra(id=1, escopo="item", item_nota_id=5, origem_peso="fixo", peso_kg_fixo=D("2"))
    produto = _regra(id=2, escopo="produto_unidade", origem_peso="fixo", peso_kg_fixo=D("3"))
    # automática daria 5 kg por CX (descrição "5KG"); FD não tem automática
    r = _converter("FD", D("2"), "X 5KG", regras_item=[item], regras_produto=[produto], item_id=5)
    assert r.fator == D("2") and r.regra_escopo == "item"
    r = _converter("FD", D("2"), "X 5KG", regras_item=[item], regras_produto=[produto], item_id=9)
    assert r.fator == D("3") and r.regra_escopo == "produto_unidade"


def test_regra_de_produto_sobrepoe_a_conversao_automatica():
    produto = _regra(id=2, escopo="produto_unidade", familia_unidade="PCT", origem_peso="fixo", peso_kg_fixo=D("2"))
    r = _converter("PCT", D("3"), "QUEIJO 5KG", regras_produto=[produto])
    assert (r.origem, r.quantidade) == ("regra", D("6"))


def test_regra_de_caso_nao_se_aplica_quando_a_automatica_converte():
    caso = _regra(id=3, escopo="caso_unidade", familia_unidade="PCT", origem_peso="fixo", peso_kg_fixo=D("2"))
    r = _converter("PCT", D("3"), "QUEIJO 5KG", regras_caso=[caso])
    assert (r.origem, r.quantidade) == ("descricao", D("15"))


def test_regra_de_caso_so_vale_quando_a_automatica_deixa_fora():
    caso = _regra(id=3, escopo="caso_unidade", familia_unidade="FD", usar_contador=True, origem_peso="descricao")
    r = _converter("FD10", D("10"), "FRANGO 1KG", regras_caso=[caso])
    assert isinstance(r, Conversao)
    assert (r.fator, r.quantidade, r.regra_id) == (D("10"), D("100"), 3)


def test_fd10_com_1kg_sem_regra_continua_fora_embalagem_com_contador():
    r = _converter("FD10", D("10"), "FRANGO 1KG")
    assert isinstance(r, ForaDaConta) and r.codigo == motivos.EMBALAGEM_COM_CONTADOR


def test_regra_que_casa_e_nao_calcula_nao_cai_para_o_nivel_de_baixo():
    produto = _regra(id=4, escopo="produto_unidade", familia_unidade="PCT", origem_peso="descricao")
    r = _converter("PCT", D("3"), "QUEIJO SEM PESO", regras_produto=[produto])
    assert isinstance(r, ForaDaConta) and r.codigo == motivos.REGRA_NAO_APLICAVEL
    # nem para a automática: "5KG" lido pela automática daria 15, mas a regra casou
    r = _converter(
        "PCT", D("3"), "QUEIJO 1KG CX 12KG",
        regras_produto=[_regra(id=4, escopo="produto_unidade", familia_unidade="PCT", origem_peso="descricao")],
    )
    assert r.codigo == motivos.REGRA_NAO_APLICAVEL


def test_fd_sem_numero_com_peso_unico_mantem_o_comportamento_atual():
    atual = converter_quantidade("FD", D("3"), "FD", D("3"), "FRANGO 1KG")
    novo = _converter("FD", D("3"), "FRANGO 1KG", utrib="FD", qtrib=D("3"))
    assert isinstance(atual, Conversao)
    assert novo == atual


def test_pct_com_5kg_na_descricao_e_unidade_de_contagem_kg():
    r = _converter("PCT", D("4"), "LINGUICA 5KG", utrib="PCT", qtrib=D("4"))
    assert (r.quantidade, r.unidade, r.fator, r.origem) == (D("20"), "KG", D("5"), "descricao")


def test_ucom_kg_continua_valendo_com_unidade_de_contagem_kg():
    r = _converter("KG", D("7"), "X")
    assert (r.fator, r.origem, r.unidade) == (D("1"), "uCom", "KG")


# ------------------------------------- converter_item: unidade de contagem != KG


def test_pct_em_produto_pct_tem_fator_um_unidade_igual():
    r = _converter("PCT", D("12"), "MACARRAO 500G", unidade_contagem="PCT")
    assert (r.quantidade, r.unidade, r.fator, r.origem) == (D("12"), "PCT", D("1"), "unidade_igual")


@pytest.mark.parametrize(
    "ucom, contagem",
    [("PC", "PCT"), ("PACOTE", "PCT"), ("UND", "UN"), ("UNIDADE", "UN"), ("CXA", "CX"), ("CAIXA", "CX"), ("CXA1", "CX")],
)
def test_familias_de_unidade_igual(ucom, contagem):
    r = _converter(ucom, D("2"), "X", unidade_contagem=contagem)
    assert r.origem == "unidade_igual" and r.unidade == contagem


def test_ucom_kg_em_produto_pct_sem_regra_fica_fora():
    r = _converter("KG", D("10"), "MACARRAO", unidade_contagem="PCT")
    assert isinstance(r, ForaDaConta) and r.codigo == motivos.UNIDADE_DIFERENTE_DA_CONTAGEM


def test_fd_em_produto_pct_sem_regra_fica_fora_mesmo_com_peso_na_descricao():
    r = _converter("FD", D("10"), "MACARRAO 1KG", unidade_contagem="PCT")
    assert isinstance(r, ForaDaConta) and r.codigo == motivos.UNIDADE_DIFERENTE_DA_CONTAGEM


def test_contador_colado_maior_que_um_nao_e_unidade_igual():
    r = _converter("PCT10", D("2"), "MACARRAO", unidade_contagem="PCT")
    assert isinstance(r, ForaDaConta) and r.codigo == motivos.UNIDADE_DIFERENTE_DA_CONTAGEM


def test_macarrao_em_pct_fd_com_regra_de_10_pct():
    produto = _regra(id=1, escopo="produto_unidade", unidade_alvo="PCT", unidades_por_embalagem=D("10"))
    r = _converter("FD", D("5"), "MACARRAO 500G", unidade_contagem="PCT", regras_produto=[produto])
    assert (r.quantidade, r.unidade, r.fator) == (D("50"), "PCT", D("10"))


def test_ucom_kg_em_produto_pct_com_regra_de_peso_do_pacote():
    produto = _regra(
        id=1, escopo="produto_unidade", familia_unidade="KG", unidade_alvo="PCT",
        origem_peso="fixo", peso_kg_fixo=D("0.5"),
    )
    r = _converter("KG", D("10"), "MACARRAO", unidade_contagem="PCT", regras_produto=[produto])
    assert (r.quantidade, r.unidade) == (D("20"), "PCT")


def test_regra_de_caso_resolve_o_que_a_unidade_de_contagem_deixou_fora():
    caso = _regra(id=5, escopo="caso_unidade", unidade_alvo="PCT", unidades_por_embalagem=D("6"))
    r = _converter("FD", D("2"), "MACARRAO", unidade_contagem="PCT", regras_caso=[caso])
    assert (r.quantidade, r.regra_escopo) == (D("12"), "caso_unidade")


def test_regra_de_caso_nao_vale_para_campos_trib_ausentes():
    caso = _regra(id=5, escopo="caso_unidade", usar_contador=False, origem_peso="fixo", peso_kg_fixo=D("2"))
    r = converter_item("FD", D("2"), None, None, "FRANGO", regras_caso=[caso])
    assert isinstance(r, ForaDaConta) and r.codigo == motivos.CAMPOS_TRIB_AUSENTES
    # com uTrib/qTrib importados (unidade_sem_conversao) a regra de caso continua valendo
    r = converter_item("FD", D("2"), "FD", D("2"), "FRANGO", regras_caso=[caso])
    assert isinstance(r, Conversao) and r.quantidade == D("4")


# ------------------------------------------------------------------- diversos


@pytest.mark.parametrize(
    "unidade, esperado",
    [("KG", "KG"), ("KG9", "KG"), ("pct", "PCT"), ("PC", "PCT"), ("UN", "UN"), ("UNID", "UN"),
     ("CXA", "CX"), ("CAIXA", "CX"), ("FD", None), ("SC", None), ("G", None), (None, None)],
)
def test_familia_de_contagem(unidade, esperado):
    assert familia_de_contagem(unidade) == esperado


def test_conferir_preco_texto_por_kg_nao_muda_e_aceita_outra_unidade():
    kg = conferir_preco_por_kg(D("13300.50"), D("50"), D("12.35"))
    assert "/kg" in kg and "/PCT" not in kg
    assert kg == conferir_preco_por_kg(D("13300.50"), D("50"), D("12.35"), unidade="KG")
    pct = conferir_preco_por_kg(D("13300.50"), D("50"), D("12.35"), unidade="PCT")
    assert "/PCT" in pct and "/kg" not in pct


def test_novos_codigos_tem_rotulo_e_conjunto_da_fila():
    assert motivos.CODIGOS_AGUARDANDO_QUANTIDADE == {
        "quantidade_com_sugestao", "quantidade_sem_sugestao", "regra_nao_aplicavel",
    }
    for codigo in (*motivos.CODIGOS_AGUARDANDO_QUANTIDADE, "devolucao_unidade_diferente", "unidade_diferente_da_contagem"):
        assert codigo in motivos.ROTULOS


# ------------------------------------------------- correções da revisão crítica


def test_regra_descricao_sem_unidades_com_n_x_peso_nao_se_aplica():
    # "CX 12X500G" com regra CX->KG pela descrição e n padrão 1: ambíguo, nunca 0,5 kg.
    regra = _regra(escopo="produto_unidade", familia_unidade="CX", origem_peso="descricao", produto_canonico_id=1)
    r = aplicar_regra(regra, "CX", D("10"), "BISCOITO CX 12X500G")
    assert isinstance(r, ForaDaConta) and r.codigo == motivos.REGRA_NAO_APLICAVEL
    assert "12" in r.motivo and "ambíguo" in r.motivo


def test_regra_descricao_com_n_igual_ao_da_descricao_aplica():
    regra = _regra(escopo="produto_unidade", familia_unidade="CX", origem_peso="descricao",
                   unidades_por_embalagem=D("12"), produto_canonico_id=1)
    r = aplicar_regra(regra, "CX", D("10"), "BISCOITO CX 12X500G")
    assert isinstance(r, Conversao) and r.fator == D("6") and r.quantidade == D("60")
    outra = _regra(escopo="produto_unidade", familia_unidade="CX", origem_peso="descricao",
                   unidades_por_embalagem=D("6"), produto_canonico_id=1)
    assert isinstance(aplicar_regra(outra, "CX", D("10"), "BISCOITO CX 12X500G"), ForaDaConta)


def test_regra_descricao_sem_n_na_descricao_continua_aplicando():
    regra = _regra(escopo="produto_unidade", familia_unidade="CX", origem_peso="descricao", produto_canonico_id=1)
    r = aplicar_regra(regra, "CX", D("2"), "BISCOITO 500G")
    assert isinstance(r, Conversao) and r.fator == D("0.5")


def test_regra_com_contador_so_casa_com_contador_colado_maior_que_1():
    regra = _regra(escopo="produto_unidade", usar_contador=True, origem_peso="descricao", produto_canonico_id=1)
    assert escolher_regra("FD", regras_produto=[regra]) is None
    assert escolher_regra("FD1", regras_produto=[regra]) is None
    assert escolher_regra("FD10", regras_produto=[regra]) is regra


def test_regra_com_contador_nao_esconde_a_conversao_automatica_do_fd_sem_numero():
    # A3: "FD" + "FRANGO 1KG" continua entrando como hoje.
    regra = _regra(escopo="produto_unidade", usar_contador=True, origem_peso="descricao", produto_canonico_id=1)
    com = converter_item("FD", D("2"), "KG", D("2"), "FRANGO 1KG", regras_produto=[regra])
    sem = converter_item("FD", D("2"), "KG", D("2"), "FRANGO 1KG")
    assert isinstance(com, Conversao) and com.origem != "regra"
    assert (com.quantidade, com.unidade, com.fator) == (sem.quantidade, sem.unidade, sem.fator)


def test_regra_de_outra_unidade_de_contagem_nao_se_aplica_em_item_e_produto():
    regra = _regra(escopo="produto_unidade", unidade_alvo="PCT", unidades_por_embalagem=D("10"), produto_canonico_id=1)
    r = aplicar_regra(regra, "FD", D("1"), "X", unidade_contagem="KG")
    assert isinstance(r, ForaDaConta) and r.codigo == motivos.REGRA_NAO_APLICAVEL
    assert "PCT" in r.motivo and "KG" in r.motivo
    via_converter = converter_item("FD", D("1"), "FD", D("1"), "X", regras_produto=[regra], unidade_contagem="KG")
    assert isinstance(via_converter, ForaDaConta) and via_converter.codigo == motivos.REGRA_NAO_APLICAVEL
    item = _regra(escopo="item", unidade_alvo="PCT", unidades_por_embalagem=D("10"), item_nota_id=7)
    assert isinstance(
        converter_item("FD", D("1"), "FD", D("1"), "X", regras_item=[item], item_id=7, unidade_contagem="KG"),
        ForaDaConta,
    )


def test_regra_de_caso_de_outra_unidade_ou_que_nao_calcula_mantem_o_codigo_original():
    caso_pct = _regra(escopo="caso_unidade", unidade_alvo="PCT", unidades_por_embalagem=D("10"))
    sem = converter_item("FD", D("1"), "FD", D("1"), "X SEM PESO")
    assert isinstance(sem, ForaDaConta)
    r = converter_item("FD", D("1"), "FD", D("1"), "X SEM PESO", regras_caso=[caso_pct], unidade_contagem="KG")
    assert isinstance(r, ForaDaConta) and r.codigo == sem.codigo and r.motivo == sem.motivo
    caso_kg = _regra(escopo="caso_unidade", origem_peso="descricao")  # descrição sem peso: não calcula
    r2 = converter_item("FD", D("1"), "FD", D("1"), "X SEM PESO", regras_caso=[caso_kg], unidade_contagem="KG")
    assert isinstance(r2, ForaDaConta) and r2.codigo == sem.codigo


def test_n_da_descricao_nao_conta_com_ucom_em_quilo():
    regra = _regra(escopo="produto_unidade", familia_unidade="KG", unidade_alvo="PCT", origem_peso="descricao",
                   produto_canonico_id=1)
    r = aplicar_regra(regra, "KG", D("10"), "MACARRAO FD 10X500G", unidade_contagem="PCT")
    assert isinstance(r, Conversao) and r.fator == D("2") and r.quantidade == D("20")


def test_regra_de_caso_de_outra_unidade_nao_bloqueia_a_certa():
    pct = _regra(id=1, escopo="caso_unidade", unidade_alvo="PCT", unidades_por_embalagem=D("10"))
    kg_nova = _regra(id=2, escopo="caso_unidade", unidade_alvo="KG", origem_peso="fixo", peso_kg_fixo=D("5"))
    r = converter_item("FD", D("3"), "FD", D("3"), "MACARRAO", regras_caso=[pct, kg_nova], unidade_contagem="PCT")
    assert isinstance(r, Conversao) and r.regra_id == 1 and r.unidade == "PCT" and r.quantidade == D("30")


def test_regra_de_caso_escolhida_que_nao_calcula_nao_cede_a_proxima():
    sem_peso = _regra(id=2, escopo="caso_unidade", origem_peso="descricao")
    fixa = _regra(id=1, escopo="caso_unidade", origem_peso="fixo", peso_kg_fixo=D("5"))
    # a de maior id é a escolhida; não calcula (descrição sem peso) e o item segue para a fila
    r = converter_item("FD", D("1"), "FD", D("1"), "X SEM PESO", regras_caso=[fixa, sem_peso], unidade_contagem="KG")
    assert isinstance(r, ForaDaConta) and r.codigo != motivos.REGRA_NAO_APLICAVEL


def test_usar_contador_com_contador_exato_1_e_recusado():
    with pytest.raises(ValueError, match="nunca casa"):
        _ok(usar_contador=True, contador_modo="exato", contador=1)
    _ok(usar_contador=True, contador_modo="exato", contador=10)
