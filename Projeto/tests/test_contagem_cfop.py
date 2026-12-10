import pytest

from app.contagem.cfop import categoria_cfop, direcao_cfop


@pytest.mark.parametrize(
    "cfop, esperado",
    [
        ("5101", "venda"),
        ("5102", "venda"),
        ("5106", "venda"),
        ("5109", "venda"),
        ("5124", "venda"),
        ("5403", "venda"),
        ("6101", "venda"),
        ("6125", "venda"),
        ("6405", "venda"),
        ("7101", "venda"),
        ("5107", "outra"),  # não listado, revisar com o escritório
        ("1202", "devolucao"),
        ("1411", "devolucao"),
        ("1553", "devolucao"),
        ("2210", "devolucao"),
        ("5202", "devolucao"),
        ("5413", "devolucao"),
        ("5556", "devolucao"),
        ("6662", "devolucao"),
        ("5910", "bonificacao"),
        ("6910", "bonificacao"),
        ("1910", "bonificacao"),
        ("2910", "bonificacao"),
        ("5152", "transferencia"),
        ("6156", "transferencia"),
        ("1151", "transferencia"),
        ("2154", "transferencia"),
        ("5915", "remessa"),
        ("6949", "remessa"),
        ("1949", "remessa"),
        ("2901", "remessa"),
        ("5949", "remessa"),
        ("5.102", "venda"),
        (5102, "venda"),
        ("9999", "outra"),
        ("510", "outra"),
        ("", "outra"),
        (None, "outra"),
    ],
)
def test_categoria_cfop(cfop, esperado):
    assert categoria_cfop(cfop) == esperado


@pytest.mark.parametrize(
    "cfop, esperado",
    [("1202", 0), ("2102", 0), ("3102", 0), ("5102", 1), ("6102", 1), ("7102", 1), ("4102", None), (None, None)],
)
def test_direcao_cfop(cfop, esperado):
    assert direcao_cfop(cfop) == esperado
