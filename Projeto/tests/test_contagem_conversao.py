from decimal import Decimal

import pytest

from app.contagem.conversao import (
    Conversao,
    ForaDaConta,
    conferir_preco_por_kg,
    converter_quantidade,
    mediana,
    peso_da_embalagem,
)

D = Decimal


@pytest.mark.parametrize(
    "descricao, ucom, esperado",
    [
        ("CARRE SUINO SADIA CX C/20 KG", "CX", D("20")),
        ("LINGUICA CX C/ 20KG", "CX", D("20")),
        ("LINGUICA TIPO CALABRESA CX.15KG", "CX", D("15")),
        ("LINGUICA CX 15 KG", "CX", D("15")),
        ("LINGUICA CALABRESA - 5KG - CHURRASCO", "UN", D("5")),
        ("LINGUICA DE FRANGO AURORA 5 KG", "PCT", D("5")),
        ("QUEIJO 2,5KG", "UN", D("2.5")),
        ("QUEIJO 2.5 KG", "UN", D("2.5")),
        ("QUEIJO 2,5 kg", "un", D("2.5")),
        ("PRESUNTO 500G", "PCT", D("0.5")),
        ("PRESUNTO 500 GR", "PCT", D("0.5")),
        ("PRESUNTO 500 GRS", "UN", D("0.5")),
        ("APRESUNTADO 1.000G", "PCT", D("1")),  # ponto de milhar em gramas
        # caixa com pacotes e peso total
        ("PRESUNTO CX 4PCT 18KG", "CX", D("18")),
        ("PRESUNTO CX 4PCT 18KG", "PCT", D("4.5")),
        ("PRESUNTO CX 4PCT 18KG", "PCTE", D("4.5")),
        # n X peso
        ("SALSICHA 6X1KG", "CX", D("6")),
        ("SALSICHA 6X1KG", "UN", D("1")),
        ("SALSICHA 6X1KG", "PCT", D("1")),
        ("ALMONDEGA 12 X 500G", "CX", D("6")),
        ("ALMONDEGA 12 X 500G", "UN", D("0.5")),
        ("ALMONDEGA 12 X 500 G", "FD", D("6")),
        # acentos e caixa mista
        ("Linguiça Calabresa Cx C/10 Kg", "Cx", D("10")),
    ],
)
def test_peso_da_embalagem(descricao, ucom, esperado):
    achado = peso_da_embalagem(descricao, ucom)
    assert achado is not None
    peso, texto = achado
    assert peso == esperado
    assert isinstance(peso, Decimal)
    assert "descrição" in texto


@pytest.mark.parametrize(
    "descricao, ucom",
    [
        ("LINGUICA SEM PESO NENHUM", "CX"),
        ("", "CX"),
        (None, "CX"),
        ("PEITO FRANGO 1KG CX 12KG", "CX"),  # dois pesos conflitantes, sem padrão que explique
        ("SALSICHA 6X1KG CX 8KG", "CX"),  # n X peso + outro peso
        ("PRESUNTO CX 4PCT 18KG", "UN"),  # 18kg/4pct ou 18kg por UN? ambíguo
        ("ALMONDEGA CX C/12 UN 500G", "CX"),  # 500g por unidade ou na caixa?
        ("LING CALABRESA PERDIGAO 2,5KG CX C/4", "CX"),  # "C/4" sem unidade: contador, não peso
        ("LINGUICA TOSCANA 5KG C/2", "CX"),
        ("LINGUICA TOSCANA 5KG CX C/ 12", "CX"),
        ("LINGUICA 5KG", "LT"),  # unidade que não é embalagem conhecida
        ("LINGUICA 5KG", None),
    ],
)
def test_peso_da_embalagem_ambiguo_ou_ausente_devolve_none(descricao, ucom):
    assert peso_da_embalagem(descricao, ucom) is None


@pytest.mark.parametrize("ucom", ["KG", "kg", "KGS", "KILO", "QUILO", "K", "KG.", " Kg ", "QUILOS"])
def test_ucom_em_quilo_usa_qcom(ucom):
    r = converter_quantidade(ucom, D("1000"), "CX", D("10"), "CARRE SUINO")
    assert isinstance(r, Conversao)
    assert r.quantidade == D("1000")
    assert r.unidade == "KG"
    assert r.fator == 1
    assert r.origem == "uCom"


def test_utrib_em_quilo_usa_qtrib():
    r = converter_quantidade("CX", D("50"), "KG", D("1000.0000"), "CARRE SUINO SADIA CX C/20 KG")
    assert isinstance(r, Conversao)
    assert r.quantidade == D("1000")
    assert r.fator == D("20")  # kg por caixa
    assert r.descricao_fator == "qTrib em KG (uTrib)"
    assert r.origem == "uTrib"


def test_utrib_em_quilo_com_qtrib_zero_cai_para_descricao():
    r = converter_quantidade("CX", D("50"), "KG", D("0"), "CARRE SUINO SADIA CX C/20 KG")
    assert isinstance(r, Conversao)
    assert r.origem == "descricao"
    assert r.quantidade == D("1000")


def test_caso_carre_50_caixas_de_20kg():
    r = converter_quantidade("CX", D("50"), None, None, "CARRE SUINO SADIA CX C/20 KG")
    assert isinstance(r, Conversao)
    assert r.quantidade == D("1000")
    assert r.unidade == "KG"
    assert r.fator == D("20")
    assert r.origem == "descricao"
    assert r.descricao_fator == "50 CX x 20 kg, peso da caixa na descrição"
    # preço por kg do item: vProd 13300.50 / 1000 kg = 13,3005
    assert D("13300.50") / r.quantidade == D("13.3005")


def test_1000_kg_direto_e_somam_2000_com_o_carre():
    caixas = converter_quantidade("CX", D("50"), None, None, "CARRE SUINO SADIA CX C/20 KG")
    quilos = converter_quantidade("KG", D("1000"), "KG", D("1000"), "CARRE SUINO SADIA")
    assert caixas.quantidade + quilos.quantidade == D("2000")


def test_ordem_ucom_kg_vence_utrib_e_descricao():
    r = converter_quantidade("KG", D("7"), "KG", D("999"), "ALGO CX C/20 KG")
    assert r.quantidade == D("7")


def test_un_sem_peso_fica_fora():
    r = converter_quantidade("UN", D("10"), "UN", D("10"), "DETERGENTE LIQUIDO")
    assert isinstance(r, ForaDaConta)
    assert r.motivo == "unidade UN sem conversão para KG"


def test_unidade_desconhecida_fica_fora():
    r = converter_quantidade("LT", D("10"), "LT", D("10"), "OLEO 900ML")
    assert isinstance(r, ForaDaConta)
    assert "LT" in r.motivo


def test_unidade_ausente_fica_fora():
    r = converter_quantidade(None, D("10"), None, None, "X")
    assert isinstance(r, ForaDaConta)
    assert "sem conversão para KG" in r.motivo


def test_embalagem_com_peso_ambiguo_fica_fora():
    r = converter_quantidade("CX", D("3"), None, None, "PEITO FRANGO 1KG CX 12KG")
    assert isinstance(r, ForaDaConta)


def test_quantidade_com_ausente_fica_fora():
    assert isinstance(converter_quantidade("CX", None, None, None, "CX C/20 KG"), ForaDaConta)


def test_resultados_sao_decimal_nao_float():
    r = converter_quantidade("PCT", D("3"), None, None, "PRESUNTO 500G")
    assert r.quantidade == D("1.5")
    assert isinstance(r.quantidade, Decimal) and isinstance(r.fator, Decimal)


def test_pacote_com_peso_total_dividido():
    r = converter_quantidade("PCT", D("8"), None, None, "PRESUNTO CX 4PCT 18KG")
    assert r.quantidade == D("36")
    assert "4,5 kg" in r.descricao_fator


def test_conferir_preco_dentro_da_faixa_nao_alerta():
    assert conferir_preco_por_kg(D("13300.50"), D("1000"), D("12.35")) is None


def test_conferir_preco_266_por_kg_contra_12_35_alerta():
    # 50 caixas lidas como 50 kg: 13300,50 / 50 = 266,01 por kg
    alerta = conferir_preco_por_kg(D("13300.50"), D("50"), D("12.35"))
    assert alerta is not None
    assert "266,01" in alerta
    assert "12,35" in alerta


def test_conferir_preco_muito_baixo_alerta():
    assert conferir_preco_por_kg(D("10"), D("100"), D("12.35")) is not None  # 0,10/kg


def test_conferir_preco_nos_limites_da_faixa_nao_alerta():
    assert conferir_preco_por_kg(D("300"), D("10"), D("10")) is None  # 30/kg = exatamente 3x
    assert conferir_preco_por_kg(D("30"), D("10"), D("9")) is None  # 3/kg = exatamente 1/3


@pytest.mark.parametrize(
    "valor, qtd, ref",
    [(None, D("1"), D("1")), (D("1"), None, D("1")), (D("1"), D("0"), D("1")), (D("1"), D("1"), None), (D("1"), D("1"), D("0"))],
)
def test_conferir_preco_sem_dados_nao_alerta(valor, qtd, ref):
    assert conferir_preco_por_kg(valor, qtd, ref) is None


def test_conferir_preco_faixa_customizada():
    assert conferir_preco_por_kg(D("20"), D("1"), D("10"), faixa=D("1.5")) is not None


def test_mediana():
    assert mediana([D("3"), D("1"), D("2")]) == D("2")
    assert mediana([D("1"), D("2"), D("3"), D("10")]) == D("2.5")
    assert mediana([]) is None
    assert isinstance(mediana([D("1"), D("2")]), Decimal)


@pytest.mark.parametrize(
    "descricao, esperado",
    [
        ("LINGUICA CALABRESA CX C/20 KG", Decimal(20)),  # aqui o C/20 é o peso
        ("LINGUICA CALABRESA CX C/ 20KG", Decimal(20)),
        ("LINGUICA CALABRESA CX C/20KG", Decimal(20)),
        ("LINGUICA CALABRESA CX C/2,5 KG", Decimal("2.5")),
    ],
)
def test_c_barra_seguido_de_peso_continua_sendo_peso_da_caixa(descricao, esperado):
    peso, _ = peso_da_embalagem(descricao, "CX")
    assert peso == esperado


def test_c_barra_sem_unidade_deixa_a_caixa_fora_da_conta():
    resultado = converter_quantidade("CX", Decimal(10), "CX", Decimal(10), "LING CALABRESA PERDIGAO 2,5KG CX C/4")
    assert isinstance(resultado, ForaDaConta)


# ------------------------------------------------ unidade com dígitos colados


@pytest.mark.parametrize("unidade", ["KG9", "KG0001", "KG1", "KGM", "kg.9", "KGS2"])
def test_unidade_de_quilo_com_digitos_colados_vira_quilo(unidade):
    r = converter_quantidade(unidade, D("12.5"), None, None, "CARNE")
    assert isinstance(r, Conversao)
    assert (r.quantidade, r.unidade, r.fator, r.origem) == (D("12.5"), "KG", D(1), "uCom")


def test_digitos_da_unidade_nunca_viram_peso_nem_quantidade():
    # KG0001 NÃO é 1 kg nem multiplica por 1; KG9 NÃO é 9 kg
    assert converter_quantidade("KG9", D("100"), None, None, "X").quantidade == D("100")
    assert converter_quantidade("KG0001", D("100"), None, None, "X").fator == D(1)


def test_utrib_de_quilo_com_digitos_colados_vale_na_regra_2():
    r = converter_quantidade("UN", D("10"), "KG9", D("50"), "X")
    assert (r.quantidade, r.origem) == (D("50"), "uTrib")


@pytest.mark.parametrize("unidade", ["UND9", "CXA1", "PCT04", "GFA9", "XX9", "CX20"])
def test_embalagem_ou_desconhecida_com_digitos_nao_vira_quilo(unidade):
    r = converter_quantidade(unidade, D("5"), unidade, D("5"), "CARNE SEM PESO")
    assert isinstance(r, ForaDaConta)
    assert r.motivo == f"unidade {unidade} sem conversão para KG"
    assert r.codigo == "unidade_sem_conversao"


def test_gfa9_continua_fora_mesmo_com_peso_na_descricao():
    # GFA não é embalagem conhecida: "9" é descartado só para famílias conhecidas
    assert isinstance(converter_quantidade("GFA9", D("5"), None, None, "CARNE CX C/20 KG"), ForaDaConta)


def test_cx20_sem_peso_na_descricao_fica_fora_com_motivo():
    r = converter_quantidade("CX20", D("5"), "CX20", D("5"), "PRESUNTO FATIADO")
    assert isinstance(r, ForaDaConta) and "CX20" in r.motivo


def test_cxa1_com_peso_na_descricao_vai_pela_regra_3():
    r = converter_quantidade("CXA1", D("3"), "CXA1", D("3"), "CARRE SUINO CX C/20 KG")
    assert isinstance(r, Conversao)
    assert (r.quantidade, r.fator, r.origem) == (D("60"), D("20"), "descricao")
    assert "3 CXA x 20 kg" in r.descricao_fator  # os dígitos da unidade não aparecem como peso


def test_peso_da_embalagem_usa_a_unidade_base():
    assert peso_da_embalagem("LINGUICA CX C/20 KG", "CXA1")[0] == D(20)
    assert peso_da_embalagem("PRESUNTO 500G", "PCT01")[0] == D("0.5")


@pytest.mark.parametrize("unidade", ["CX12", "FD6", "UN12", "PCT10", "PCT04"])
def test_embalagem_com_numero_colado_maior_que_1_e_ambigua(unidade):
    assert peso_da_embalagem("PRESUNTO 500G", unidade) is None
    r = converter_quantidade(unidade, D("5"), None, None, "PRESUNTO 500G")
    assert isinstance(r, ForaDaConta)
    assert r.codigo == "embalagem_com_contador"
    assert r.motivo == f"unidade {unidade}: número colado na embalagem pode ser quantidade por caixa"


def test_cx12_com_500g_na_descricao_fica_fora():
    r = converter_quantidade("CX12", D("10"), "CX12", D("10"), "SALSICHA HOT DOG 500G")
    assert isinstance(r, ForaDaConta) and r.codigo == "embalagem_com_contador"


def test_embalagem_com_numero_1_ou_sem_numero_segue_a_regra_3():
    assert converter_quantidade("CXA1", D("2"), None, None, "SALSICHA 500G").quantidade == D("1")
    assert converter_quantidade("CX1", D("2"), None, None, "SALSICHA 500G").origem == "descricao"
    assert converter_quantidade("CX", D("2"), None, None, "SALSICHA 500G").quantidade == D("1")


def test_embalagem_com_numero_colado_com_utrib_kg_valida_continua_na_regra_2():
    r = converter_quantidade("CX12", D("10"), "KG", D("55"), "SALSICHA 500G")
    assert (r.quantidade, r.origem) == (D("55"), "uTrib")


@pytest.mark.parametrize("unidade", ["K12", "K1", "KILOS2", "KGR3"])
def test_so_kg_kgs_kgm_quilo_kilo_aceitam_digitos_colados(unidade):
    r = converter_quantidade(unidade, D("10"), None, None, "KIT CHURRASCO")
    assert isinstance(r, ForaDaConta)
    assert r.codigo == "unidade_sem_conversao"


def test_k_sozinho_continua_sendo_quilo():
    assert converter_quantidade("K", D("10"), None, None, "X").quantidade == D("10")


@pytest.mark.parametrize("unidade", ["G", "G9", "GR", "L", "LT", "LT2"])
def test_grama_e_litro_so_normalizam_sem_conversao(unidade):
    r = converter_quantidade(unidade, D("10"), unidade, D("10"), "OLEO 900ML")
    assert isinstance(r, ForaDaConta) and unidade in r.motivo


# --------------------------------------------------------- tributável suspeita


def test_utrib_suspeita_fica_fora_com_codigo_proprio():
    r = converter_quantidade("CX", D("50"), "KG", D("50"), "CARRE SUINO SADIA")
    assert isinstance(r, ForaDaConta)
    assert r.motivo == "uTrib KG com qTrib igual a qCom em CX: unidade tributável provavelmente errada"
    assert r.codigo == "utrib_suspeita"


def test_utrib_suspeita_com_peso_na_descricao_usa_a_regra_3():
    r = converter_quantidade("CX", D("50"), "KG", D("50"), "CARRE SUINO SADIA CX C/20 KG")
    assert isinstance(r, Conversao)
    assert (r.quantidade, r.fator, r.origem) == (D("1000"), D("20"), "descricao")


def test_utrib_suspeita_vale_para_embalagem_com_digitos():
    assert converter_quantidade("CXA1", D("50"), "KGM", D("50"), "X").codigo == "utrib_suspeita"


def test_utrib_kg_com_qtrib_diferente_de_qcom_continua_na_regra_2():
    r = converter_quantidade("CX", D("50"), "KG", D("1000"), "CARRE SUINO SADIA")
    assert (r.quantidade, r.origem) == (D("1000"), "uTrib")


def test_utrib_igual_a_qcom_com_ucom_que_nao_e_embalagem_nao_e_suspeita():
    # uCom desconhecida (não embalagem): a regra 2 segue valendo como sempre
    r = converter_quantidade("FD9", D("50"), "KG", D("50"), "X")  # FD é embalagem -> suspeita
    assert isinstance(r, ForaDaConta) and r.codigo == "utrib_suspeita"
    r = converter_quantidade("ROLO", D("50"), "KG", D("50"), "X")
    assert isinstance(r, Conversao) and r.origem == "uTrib"


@pytest.mark.parametrize("ucom", ["CX", "UN", "PCT"])
def test_embalagem_sem_campos_tributaveis_orienta_reprocessamento(ucom):
    r = converter_quantidade(ucom, D("3"), None, None, "PRODUTO X")
    assert isinstance(r, ForaDaConta)
    assert r.codigo == "campos_trib_ausentes"
    assert "sem conversão para KG" in r.motivo
    assert "app/scripts/reprocessar_campos_auditoria.py" in r.motivo


@pytest.mark.parametrize(
    "ucom, utrib, qtrib, descricao, codigo",
    [
        ("CX12", None, None, "PRODUTO X 5KG", "embalagem_com_contador"),
        ("CX", "CX", D(3), "PRODUTO X", "unidade_sem_conversao"),
        ("CX", "KG", D(3), "PRODUTO X", "utrib_suspeita"),
        ("CX", "", None, "PRODUTO X", "unidade_sem_conversao"),
        ("CX", None, D(0), "PRODUTO X", "unidade_sem_conversao"),
        ("LT", None, None, "PRODUTO X", "unidade_sem_conversao"),
        (None, None, None, "PRODUTO X", "unidade_sem_conversao"),
    ],
)
def test_campos_trib_ausentes_preserva_demais_motivos(ucom, utrib, qtrib, descricao, codigo):
    assert converter_quantidade(ucom, D(3), utrib, qtrib, descricao).codigo == codigo


def test_caixa_sem_trib_com_peso_continua_convertendo():
    r = converter_quantidade("CX", D(3), None, None, "PRODUTO X CX 5KG")
    assert isinstance(r, Conversao)
    assert (r.quantidade, r.origem) == (D(15), "descricao")
