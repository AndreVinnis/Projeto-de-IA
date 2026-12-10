from decimal import Decimal

import pytest

from app.contagem.sinais_quantidade import (
    DadosItem,
    ReferenciaPreco,
    SugestaoFator,
    chave_preco,
    construir_referencias_preco,
    indicador_gtin_caixa,
    registrar_fator,
    sugerir_fator,
)

D = Decimal

# GTIN-14 de caixa (indicador 1) válido, derivado do GTIN-13 7891000100103.
GTIN13 = "7891000100103"
GTIN14_CAIXA = "17891000100100"


def _item(**kw):
    base = dict(
        unidade_com="FD",
        quantidade_com=D("5"),
        unidade_trib="UN",
        quantidade_trib=D("50"),
        descricao="MACARRAO",
        valor_total=D("500"),
    )
    base.update(kw)
    return DadosItem(**base)


def _sugerir(item, unidade="KG", historico=None, referencias=None):
    return sugerir_fator(item, unidade, historico or {}, referencias or {})


def test_gtin14_de_caixa_de_teste_e_valido():
    assert indicador_gtin_caixa(GTIN14_CAIXA) == "1"
    assert indicador_gtin_caixa(GTIN13) is None
    assert indicador_gtin_caixa(None) is None
    assert indicador_gtin_caixa("17891000100101") is None  # dígito errado


# --------------------------------------------------------------------- S1


def test_s1_unidade_de_contagem_igual_a_familia_do_utrib():
    r = _sugerir(_item(), "UN")
    assert r == SugestaoFator(D("10"), "UN", "media", r.evidencia)
    assert "50" in r.evidencia and "10" in r.evidencia


def test_s1_em_kg_com_peso_unico_na_descricao():
    r = _sugerir(_item(descricao="ARROZ 2KG"), "KG")
    assert (r.fator, r.confianca) == (D("20"), "media")
    assert "10 x 2 kg" in r.evidencia


def test_s1_em_kg_sem_peso_na_descricao_nao_sugere():
    assert _sugerir(_item(descricao="ARROZ"), "KG") is None


def test_s1_k_nao_inteiro_ou_menor_que_dois_nao_sugere():
    assert _sugerir(_item(quantidade_trib=D("12.5")), "UN") is None
    assert _sugerir(_item(quantidade_trib=D("5")), "UN") is None  # k = 1
    assert _sugerir(_item(quantidade_trib=None), "UN") is None


def test_s1_utrib_kg_suspeita_nunca_vira_sinal():
    r = _sugerir(_item(unidade_trib="KG", quantidade_trib=D("5"), descricao="X 1KG"), "KG")
    assert r is None
    r = _sugerir(_item(unidade_trib="KG", quantidade_trib=D("50"), descricao="X 1KG"), "KG")
    assert r is None


def test_s1_unidade_de_contagem_diferente_da_familia_do_utrib():
    assert _sugerir(_item(), "PCT") is None
    assert _sugerir(_item(unidade_trib="PCT"), "PCT").fator == D("10")


# --------------------------------------------------------------------- S2


def _fd10(**kw):
    base = dict(
        unidade_com="FD10",
        quantidade_com=D("3"),
        unidade_trib="KG",
        quantidade_trib=D("3"),
        descricao="FRANGO 1KG",
        valor_total=D("300"),
    )
    base.update(kw)
    return DadosItem(**base)


def test_s2_sem_referencia_de_preco_fica_baixa_com_as_duas_hipoteses():
    r = _sugerir(_fd10())
    assert (r.fator, r.confianca) == (None, "baixa")
    assert "10 x 1 kg" in r.evidencia and "peso total" in r.evidencia
    assert "Sem referência de preço" in r.evidencia


def test_s2_nao_se_aplica_fora_de_kg_nem_sem_contador_nem_sem_peso():
    assert _sugerir(_fd10(), "PCT") is None
    assert _sugerir(_fd10(unidade_com="FD"), "KG") is None
    assert _sugerir(_fd10(unidade_com="FD1"), "KG") is None
    assert _sugerir(_fd10(descricao="FRANGO"), "KG") is None
    # "6X1KG" com FD10: o n da descrição não bate com o contador, ambíguo.
    assert _sugerir(_fd10(descricao="FRANGO 6X1KG"), "KG") is None


# --------------------------------------------------------------------- S5


def _ref(mediana, itens=3):
    return ReferenciaPreco(D(mediana), itens)


def _chave(item=None, **kw):
    kw.setdefault("canonico_id", 7)
    return chave_preco("KG", kw["canonico_id"], None, "")


def test_s5_preco_claro_escolhe_a_hipotese_com_media():
    # 3 FD10 de 1 kg por R$ 300: A = 30 kg -> R$ 10/kg, B = 3 kg -> R$ 100/kg.
    item = _fd10(canonico_id=7)
    r = _sugerir(item, referencias={_chave(): _ref("10")})
    assert (r.fator, r.confianca) == (D("10"), "media")
    assert "preço desempata" in r.evidencia and "10,00/KG" in r.evidencia
    r = _sugerir(item, referencias={_chave(): _ref("100")})
    assert (r.fator, r.confianca) == (D("1"), "media")


def test_s5_preco_nao_claro_fica_baixa_sem_fator():
    # FD5 de 1 kg, 3 fardos por R$ 300: A = 15 kg (R$ 20/kg) e B = 3 kg (R$ 100/kg).
    # Referência R$ 40/kg (faixa 13,33 a 120): as duas ficam dentro.
    item = _fd10(unidade_com="FD5", canonico_id=7)
    r = _sugerir(item, referencias={_chave(): _ref("40")})
    assert (r.fator, r.confianca) == (None, "baixa")
    assert "não desempata" in r.evidencia
    # Nenhuma dentro: referência 1000.
    r = _sugerir(item, referencias={_chave(): _ref("1000")})
    assert (r.fator, r.confianca) == (None, "baixa")


def test_s5_sem_referencia_fica_baixa():
    r = _sugerir(_fd10(canonico_id=7), referencias={})
    assert (r.fator, r.confianca) == (None, "baixa")
    assert "Sem referência de preço" in r.evidencia


def test_s5_sem_valor_do_item_nao_desempata():
    item = _fd10(canonico_id=7, valor_total=None)
    r = _sugerir(item, referencias={_chave(): _ref("10")})
    assert (r.fator, r.confianca) == (None, "baixa")


def test_s5_hipoteses_de_s1_e_s2_com_o_mesmo_fator_somam_se_o_preco_desempata():
    # uTrib UN, qTrib = 10 x qCom, "1KG": S1 dá 10 (= A de S2). B = 1 continua concorrente.
    item = _fd10(unidade_trib="UN", quantidade_trib=D("30"), canonico_id=7)
    sem = _sugerir(item)
    assert (sem.fator, sem.confianca) == (None, "baixa")
    com = _sugerir(item, referencias={_chave(): _ref("10")})
    assert (com.fator, com.confianca) == (D("10"), "media")


def test_construir_referencias_exige_dois_itens_e_usa_a_mediana():
    chave = chave_preco("KG", 1, None, "")
    refs = construir_referencias_preco(
        [(chave, D("10")), (chave, D("20")), (chave, D("40")), (chave_preco("KG", 2, None, ""), D("5"))]
    )
    assert refs == {chave: ReferenciaPreco(D("20"), 3)}


def test_chave_preco_prioriza_canonico_depois_gtin_depois_descricao():
    assert chave_preco("KG", 5, "G", "D") == ("KG", "canonico", 5)
    assert chave_preco("KG", None, "G", "D") == ("KG", "gtin", "G")
    assert chave_preco("KG", None, None, "D") == ("KG", "descricao", "D")
    assert chave_preco("KG", None, None, "") is None


# --------------------------------------------------------------------- S4


def _historico(*fatores, canonico_id=7, gtin=None, unidade_com="FD10", unidade="KG"):
    indice = {}
    for f in fatores:
        registrar_fator(
            indice, canonico_id=canonico_id, gtin=gtin, unidade_com=unidade_com, fator=D(f), unidade=unidade
        )
    return indice


def test_s4_historico_unanime_da_media_e_vence_o_preco():
    item = _fd10(canonico_id=7)
    r = _sugerir(item, historico=_historico("10", "10"), referencias={_chave(): _ref("100")})
    assert (r.fator, r.confianca) == (D("10"), "media")
    assert "2 outro(s) item(ns)" in r.evidencia


def test_s4_por_gtin_valido():
    item = _fd10(canonico_id=None, gtin="0" + GTIN13)
    r = _sugerir(item, historico=_historico("10", canonico_id=None, gtin="0" + GTIN13))
    assert (r.fator, r.confianca) == (D("10"), "media")


def test_s4_fatores_conflitantes_ficam_baixos_citando_os_fatores():
    r = _sugerir(_fd10(canonico_id=7), historico=_historico("10", "1", "1"))
    assert (r.fator, r.confianca) == (None, "baixa")
    assert "1 (2x)" in r.evidencia and "10 (1x)" in r.evidencia


def test_s4_exige_mesma_familia_contador_e_unidade_de_contagem():
    item = _fd10(canonico_id=7)
    assert _sugerir(item, historico=_historico("10", unidade_com="FD12")).confianca == "baixa"  # só S2
    assert _sugerir(item, historico=_historico("10", unidade_com="CX10")).confianca == "baixa"
    # outra unidade de contagem: o histórico em KG não vale para PCT
    assert _sugerir(item, unidade="PCT", historico=_historico("10")) is None


def test_s4_diverge_dos_dados_do_item_fica_baixa():
    # S2 aponta 10 ou 1; o histórico diz 4
    r = _sugerir(_fd10(canonico_id=7), historico=_historico("4"))
    assert (r.fator, r.confianca) == (None, "baixa")
    assert "divergentes" in r.evidencia


def test_s4_funciona_sem_nenhuma_hipotese_de_s1_s2():
    item = _item(descricao="ARROZ", unidade_trib="UN", quantidade_trib=D("5"), canonico_id=7)
    r = _sugerir(item, historico=_historico("12", unidade_com="FD", unidade="UN"), unidade="UN")
    assert (r.fator, r.confianca) == (D("12"), "media")


# --------------------------------------------------------------------- S3


def test_s3_so_acrescenta_evidencia_e_nao_muda_a_confianca():
    com = _sugerir(_fd10(gtins_brutos=(GTIN14_CAIXA,)))
    sem = _sugerir(_fd10())
    assert (com.fator, com.confianca) == (sem.fator, sem.confianca) == (None, "baixa")
    assert "GTIN-14" in com.evidencia and "caixa" in com.evidencia
    assert "GTIN-14" not in sem.evidencia


def test_s3_sozinho_gera_so_evidencia_baixa():
    item = _item(unidade_trib=None, quantidade_trib=None, gtins_brutos=(GTIN14_CAIXA,))
    r = _sugerir(item, "UN")
    assert (r.fator, r.confianca) == (None, "baixa")
    assert r.evidencia.startswith("O GTIN-14")


def test_s3_nao_vale_para_gtin13_nem_indicador_9():
    assert _sugerir(_item(unidade_trib=None, quantidade_trib=None, gtins_brutos=(GTIN13,)), "UN") is None


# ----------------------------------------------------------------- geral


def test_sem_sinal_devolve_none():
    assert _sugerir(_item(unidade_trib=None, quantidade_trib=None), "UN") is None


@pytest.mark.parametrize("unidade", ["KG", "PCT", "UN"])
def test_nunca_devolve_confianca_alta(unidade):
    for item in (_item(), _fd10(), _item(descricao="X 2KG")):
        r = _sugerir(item, unidade, historico=_historico("10"), referencias={_chave(): _ref("10")})
        assert r is None or r.confianca in ("media", "baixa")
