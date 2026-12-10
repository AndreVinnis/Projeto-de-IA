import pytest

from app.contagem.gtin import gtin_valido


def _com_dv(corpo: str) -> str:
    """Anexa o dígito verificador GS1 (mesmo algoritmo do módulo, escrito de
    novo aqui para montar entradas válidas sem decorar códigos)."""
    soma = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(corpo)))
    return corpo + str((10 - soma % 10) % 10)


@pytest.mark.parametrize(
    "entrada, esperado",
    [
        ("7891234567895", "07891234567895"),  # GTIN-13 -> 14 dígitos
        ("  7891234567895 ", "07891234567895"),  # espaços nas pontas
        ("07891234567895", "07891234567895"),  # já normalizado
        (_com_dv("1789123456789"), "0" + _com_dv("789123456789")),  # GTIN-14 de caixa -> GTIN-13 do produto
        ("036000291452", "00036000291452"),  # GTIN-12 (UPC-A) real
        ("73513537", "00000073513537"),  # GTIN-8
    ],
)
def test_gtin_valido_aceita_e_normaliza_para_14_digitos(entrada, esperado):
    assert gtin_valido(entrada) == esperado


def test_gtin_13_e_14_com_indicador_zero_normalizam_igual():
    assert gtin_valido("7891234567895") == gtin_valido("07891234567895")


@pytest.mark.parametrize(
    "entrada",
    [
        None,
        "",
        "   ",
        "SEM GTIN",
        "sem gtin",
        "0",
        "0000000000000",  # só zeros
        "7891234567896",  # dígito verificador errado
        "789123456789",  # 12 dígitos com verificador errado
        "12345",  # tamanho inválido
        "78912345678951",  # 14 dígitos, verificador errado
        "789123456789A",  # não numérico
        "7891234 567895",  # espaço no meio
        "٧٨٩١٢٣٤٥٦٧٨٩٥٠",  # dígitos não ASCII
    ],
)
def test_gtin_valido_recusa_invalidos(entrada):
    assert gtin_valido(entrada) is None


def test_recusa_codigo_interno_com_zeros_a_esquerda():
    # 13 dígitos, verificador correto, mas 4+ zeros à esquerda: código interno
    assert gtin_valido(_com_dv("000000001234")) is None
    assert gtin_valido(_com_dv("00000000123456")) is None
    assert gtin_valido("0000000012345") is None


def test_tres_zeros_a_esquerda_nao_basta_para_recusar():
    # 3 zeros ainda pode ser um GTIN-12/14 legítimo
    assert gtin_valido(_com_dv("0001234567890")) is not None


@pytest.mark.parametrize(
    "corpo",
    [
        "200000000001",  # GTIN-13 começando com 2 (peso/preço variável, uso interno)
        "299999999999",
        "040000000001",  # 040-049, uso interno da empresa
        "020000000001",  # 020-029, distribuição restrita
    ],
)
def test_recusa_gtin13_de_uso_restrito(corpo):
    assert gtin_valido(_com_dv(corpo)) is None


def test_recusa_gtin14_cujo_gtin13_interno_e_restrito():
    # "0" + GTIN-13 começando com 2 -> normalizado "02..."
    assert gtin_valido(_com_dv("0200000000001")) is None
    # "0" + GTIN-13 começando com 04 (040-049, uso interno)
    assert gtin_valido(_com_dv("0040000000001")) is None


@pytest.mark.parametrize("corpo", ["20000000001", "40123456789"])
def test_recusa_upc_a_de_uso_restrito(corpo):
    assert gtin_valido(_com_dv(corpo)) is None


def test_upc_a_de_empresa_americana_e_aceito():
    # UPC "02..." vira GTIN-13 "002...", prefixo de empresa dos EUA, não restrito
    assert gtin_valido(_com_dv("02123456789")) is not None


def test_gtin13_comecando_com_4_e_aceito():
    # 400-440 é a Alemanha; só 040-049 é restrito
    assert gtin_valido(_com_dv("400000000001")) is not None


def test_prefixo_brasileiro_789_e_aceito():
    assert gtin_valido(_com_dv("789000000001")) == "0" + _com_dv("789000000001")


# ------------------------------------------------------- GTIN-14 de caixa


def test_digitos_verificadores_dos_gtins_de_caixa_do_carre_sadia():
    for codigo in ("27893000018772", "17893000018775", "7893000018778"):
        assert _com_dv(codigo[:-1]) == codigo, codigo


def test_gtin_14_de_caixa_resolve_para_o_gtin_13_da_unidade():
    assert gtin_valido("27893000018772") == "07893000018778"
    assert gtin_valido("17893000018775") == "07893000018778"
    assert gtin_valido("7893000018778") == "07893000018778"


def test_gtin_14_indicadores_1_a_8_recalculam_o_digito_do_gtin_13():
    for indicador in "12345678":
        caixa = _com_dv(indicador + "789300001877")
        assert gtin_valido(caixa) == "07893000018778", indicador


def test_gtin_14_de_caixa_de_faixa_restrita_e_recusado():
    assert gtin_valido(_com_dv("1" + "200000000001")) is None  # GTIN-13 derivado começa com 2
    assert gtin_valido(_com_dv("1" + "040000000001")) is None  # começa com 04
    assert gtin_valido(_com_dv("1" + "020000000001")) is None  # começa com 02


def test_gtin_14_indicador_9_nao_deriva_e_so_casa_exato():
    codigo = "97894904279794"  # DV válido
    assert _com_dv(codigo[:-1]) == codigo
    assert gtin_valido(codigo) == codigo
    assert gtin_valido(codigo) != gtin_valido("7894904279794")


def test_gtin_14_indicador_zero_continua_igual():
    assert gtin_valido("07893000018778") == "07893000018778"


def test_gtin_14_de_caixa_cujo_corpo_e_so_zeros_e_recusado():
    assert gtin_valido("10000000000007") is None


def test_gtin_14_de_caixa_com_zeros_a_esquerda_no_gtin13_derivado_e_recusado():
    assert gtin_valido("30000000000018") is None


def test_gtins_sadia_de_caixa_continuam_derivando():
    for codigo in ("27893000018772", "17893000018775", "7893000018778"):
        assert gtin_valido(codigo) == "07893000018778"
