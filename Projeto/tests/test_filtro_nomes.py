import time
from decimal import Decimal

import pytest

from app.contagem import filtro_nomes
from app.contagem.filtro_nomes import MAX_TERMOS, TAMANHO_MAX_TERMO, classificar, preparar_termos, tokens


def _nota(termo, descricao):
    return classificar({"d": descricao}, [termo])["d"].nota


@pytest.mark.parametrize(
    "texto,esperado",
    [
        ("Cabo Flexível 2,5mm", ["CABO", "FLEXIVEL", "2.5MM"]),
        ("Cabo flexivel 2.5 mm", ["CABO", "FLEXIVEL", "2.5MM"]),
        ("PARAFUSO SEXTAVADO 10 MM", ["PARAFUSO", "SEXTAVADO", "10MM"]),
        ("Tubo PVC 100 milímetros", ["TUBO", "PVC", "100MM"]),
        ("óleo de soja 0900 ML", ["OLEO", "SOJA", "900ML"]),
        ("ARROZ 5KGS", ["ARROZ", "5KG"]),
        ("LEITE 1,0 LT", ["LEITE", "1L"]),
        ("PARAF. M6 - INOX", ["PARAF", "M6", "INOX"]),
        ("2,50 metros", ["2.5M"]),
        ("", []),
    ],
)
def test_tokens_normalizados(texto, esperado):
    assert tokens(texto) == esperado


@pytest.mark.parametrize(
    "termo,descricao,minimo,maximo",
    [
        ("Parafuso Sextavado 10mm", "PARAFUSO SEXTAVADO 10 MM", "1", "1"),
        ("Parafuso Sextavado 10mm", "Parafuso Sextavado 10 mm", "1", "1"),
        ("Parafuso Sextavado 10mm", "PARAF SEXT ZINC 10MM", "0.9", "0.95"),
        ("Cabo Flexível 2,5mm", "Cabo flexivel 2.5 mm", "1", "1"),
        ("Cabo Flexível 2,5mm", "CABO FLEXIVEL 2,5 MM", "1", "1"),
        # medida diferente só reduz a nota (decisão do escritório)
        ("Cabo Flexível 2,5mm", "CABO FLEXIVEL 4MM", "0.65", "0.75"),
        # ordem das palavras e descrição mais longa não penalizam
        ("Sextavado Parafuso", "PARAFUSO ACO SEXTAVADO ZINCADO 10MM CX 100", "1", "1"),
        # grafia parecida
        ("Parafuso Sextavado 10mm", "PARAFUZO SEXTAVADO 10MM", "0.9", "1"),
        # espaço ausente na descrição e no termo
        ("Parafuso Sextavado 10mm", "PARAFUSOSEXTAVADO 10MM", "1", "1"),
        ("ParafusoSextavado", "PARAFUSO SEXTAVADO 10MM", "1", "1"),
        ("Tubo PVC 100mm", "CABO FLEXIVEL 2,5MM", "0", "0.1"),
    ],
)
def test_nota_de_exemplos(termo, descricao, minimo, maximo):
    nota = _nota(termo, descricao)
    assert Decimal(minimo) <= nota <= Decimal(maximo)


def test_medida_e_codigo_so_valem_iguais():
    # 10MM x 100MM seria "parecido" pelo fuzz.ratio
    assert _nota("10mm", "100MM") == 0
    assert _nota("M6", "M8") == 0


def test_palavra_curta_parecida_nao_conta():
    # CABO x CANO dá 75 no fuzz.ratio, abaixo do corte de palavra curta
    assert _nota("Cabo", "CANO PVC") == 0


@pytest.mark.parametrize(
    "termo,descricao",
    [
        ("Sal", "SALSICHA HOT DOG"),
        ("Sal", "CASAL"),
        ("Salsicha", "SAL REFINADO CISNE 1KG"),
        ("Parafuso", "PAR DE MEIAS"),
        ("Panetone", "PAN DE LO"),
        ("Arroz", "ARROZEIRA ELETRICA"),
    ],
)
def test_abreviacao_curta_ou_prefixo_pequeno_nao_aprova(termo, descricao):
    assert _nota(termo, descricao) < Decimal("0.65")


def test_nome_mais_curto_que_a_palavra_aprova_quando_cobre_a_maior_parte():
    assert _nota("Cabo", "CABOS FLEX") == Decimal("0.9")


@pytest.mark.parametrize(
    "termo,descricao",
    [
        ("REF 123456", "REF 1234567 XYZ"),
        ("KIT 1234", "KIT 12345 ABC"),
        ("CABO 10", "CABO 100MM"),
        ("PARAFUSO 2", "PARAFUSO 25MM"),
        ("BOMBA 1", "BOMBA 1HP"),
    ],
)
def test_nome_junto_nao_passa_por_cima_de_numero_diferente(termo, descricao):
    assert _nota(termo, descricao) < 1


def test_melhor_nota_entre_todos_os_termos_e_qual_termo():
    resultado = classificar(
        {"a": "CABO FLEXIVEL 2,5MM", "b": "TUBO PVC 100MM", "c": "ARROZ 5KG"},
        ["Tubo PVC 100mm", "Cabo Flexível 2,5mm"],
    )
    assert resultado["a"].termo == "Cabo Flexível 2,5mm" and resultado["a"].nota == 1
    assert resultado["b"].termo == "Tubo PVC 100mm" and resultado["b"].nota == 1
    assert resultado["c"].termo is None and resultado["c"].nota == 0


def test_nota_tem_quatro_casas():
    nota = _nota("Cabo Flexível 2,5mm", "CABO FLEXIVEL 4MM")
    assert nota == nota.quantize(Decimal("0.0001"))


def test_preparar_termos_deduplica_pela_forma_normalizada():
    assert preparar_termos(["Cabo 2,5mm", " CABO 2.5 MM ", "cabo  2,5 mm", "Tubo"]) == ["Cabo 2,5mm", "Tubo"]


@pytest.mark.parametrize(
    "nomes,trecho",
    [
        ([], "ao menos um"),
        (["   "], "vazio"),
        (["de com"], "nenhuma palavra"),
        (["--"], "nenhuma palavra"),
        (["x" * (TAMANHO_MAX_TERMO + 1)], "no máximo"),
        ([f"produto {i}" for i in range(MAX_TERMOS + 1)], "no máximo"),
        # repetições não servem para mandar uma lista enorme ao laço
        (["Cabo"] * (filtro_nomes.MAX_NOMES_RECEBIDOS + 1), "no máximo"),
    ],
)
def test_preparar_termos_recusa(nomes, trecho):
    with pytest.raises(ValueError, match=trecho):
        preparar_termos(nomes)


def test_preparar_termos_aceita_o_maximo_depois_de_deduplicar():
    nomes = [f"produto {i}" for i in range(MAX_TERMOS)] + ["PRODUTO 0"]
    assert len(preparar_termos(nomes)) == MAX_TERMOS


def test_classificar_sem_descricoes():
    assert classificar({}, ["Cabo"]) == {}


def test_desempenho_com_muitas_descricoes_e_termos():
    palavras = ["PARAFUSO", "SEXTAVADO", "CABO", "FLEXIVEL", "TUBO", "PVC", "ARROZ", "FEIJAO",
                "OLEO", "SOJA", "LEITE", "INTEGRAL", "ZINCADO", "INOX", "BRANCO", "PRETO"]
    descricoes = {
        str(i): f"{palavras[i % 16]} {palavras[(i * 7) % 16]} PROD{i % 3000} {i % 120}MM"
        for i in range(20000)
    }
    termos = [f"{palavras[i % 16]} {palavras[(i * 3) % 16]} {i}mm" for i in range(MAX_TERMOS)]
    inicio = time.perf_counter()
    resultado = classificar(descricoes, termos)
    assert len(resultado) == len(descricoes)
    assert time.perf_counter() - inicio < 60


def test_versao_do_filtro_existe():
    assert filtro_nomes.VERSAO_FILTRO
