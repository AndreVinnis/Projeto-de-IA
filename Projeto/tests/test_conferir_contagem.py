import csv
from datetime import datetime
from decimal import Decimal

import pytest

from app.contagem.motor import recalcular_contagem
from app.scripts.conferir_contagem import (
    ErroCsvExterno,
    carregar_sistema,
    comparar,
    conferir,
    ler_csv_externo,
    main,
)
from tests.test_contagem_motor import _caso, _compra, _devolucao

D = Decimal
K1, K2, K3 = "1" * 44, "2" * 44, "3" * 44


def _escrever(caminho, linhas, delimitador=";", cabecalho=("chave", "nItem", "quantidade")):
    with open(caminho, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=delimitador)
        w.writerow(cabecalho)
        w.writerows(linhas)
    return caminho


def test_comparar_so_externo_so_sistema_e_diferentes():
    esperado = {(K1, 1): D("100"), (K2, 1): D("50"), (K3, 1): D("10")}
    sistema = {(K1, 1): D("100.0005"), (K2, 1): D("45"), (K3, 2): D("7")}
    detalhes = {(K3, 1): ("fora", "nota cancelada"), (K2, 1): ("entrou", None), (K3, 2): ("entrou", None)}

    r = comparar(esperado, sistema, detalhes)

    assert [(d["chave"], d["numero_item"]) for d in r.so_externo] == [(K3, 1)]
    assert r.so_externo[0]["situacao_sistema"] == "fora" and r.so_externo[0]["motivo_sistema"] == "nota cancelada"
    assert [(d["chave"], d["numero_item"]) for d in r.so_sistema] == [(K3, 2)]
    assert len(r.diferentes) == 1  # K1 está dentro da tolerância de 0,001
    assert r.diferentes[0]["diferenca"] == D("-5") and r.total == 3


def test_externo_ausente_do_caso_diz_ausente():
    r = comparar({(K1, 1): D(1)}, {}, {})
    assert r.so_externo[0]["situacao_sistema"] == "ausente"


def test_ler_csv_ponto_e_virgula_com_virgula_decimal_e_chave_protegida(tmp_path):
    caminho = _escrever(tmp_path / "e.csv", [[f'="{K1}"', "1", "1.234,50"], [K2, "2", "10,5"], [K2, "2", "0,5"]])
    assert ler_csv_externo(caminho) == {(K1, 1): D("1234.50"), (K2, 2): D("11.0")}


def test_ler_csv_virgula_com_ponto_decimal_e_cabecalho_livre(tmp_path):
    caminho = _escrever(tmp_path / "e.csv", [[K1, "3", "12.5"]], delimitador=",",
                        cabecalho=("Chave", "NITEM", "Quantidade"))
    assert ler_csv_externo(caminho) == {(K1, 3): D("12.5")}


@pytest.mark.parametrize(
    "linhas, cabecalho",
    [([[K1, "1", "abc"]], ("chave", "nItem", "quantidade")),
     ([["123", "1", "1"]], ("chave", "nItem", "quantidade")),
     ([[K1, "x", "1"]], ("chave", "nItem", "quantidade")),
     ([[K1, "1", "1"]], ("chave", "item", "qtd"))],
)
def test_csv_invalido(tmp_path, linhas, cabecalho):
    with pytest.raises(ErroCsvExterno):
        ler_csv_externo(_escrever(tmp_path / "e.csv", linhas, cabecalho=cabecalho))


def test_quantidade_efetiva_do_sistema_com_devolucao(db_session_factory, tmp_path):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=D("100"))], numero="c")
    dev = _devolucao(s, caso, [dict(quantidade=D("30"))], refs=[compra.chave_acesso], numero="d")
    fora = _compra(s, caso, [dict(quantidade=D("2"), unidade="UN", descricao_original="SEM PESO")],
                   data=datetime(2021, 8, 2), numero="f")
    recalcular_contagem(s, caso.id)
    s.commit()

    efetiva, detalhes = carregar_sistema(caso.id)
    assert efetiva == {(compra.chave_acesso, 1): D(100), (dev.chave_acesso, 1): D(-30)}
    assert detalhes[(fora.chave_acesso, 1)][0] == "fora"

    externo = _escrever(tmp_path / "e.csv", [
        [compra.chave_acesso, "1", "100"], [dev.chave_acesso, "1", "-30"], [fora.chave_acesso, "1", "6"]])
    r = conferir(caso.id, externo)
    assert [d["chave"] for d in r.so_externo] == [fora.chave_acesso]
    assert "sem conversão" in r.so_externo[0]["motivo_sistema"]
    assert not r.so_sistema and not r.diferentes


def test_cli_grava_divergencias(db_session_factory, tmp_path, capsys):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=D("100"))])
    recalcular_contagem(s, caso.id)
    s.commit()
    externo = _escrever(tmp_path / "e.csv", [[compra.chave_acesso, "1", "90"]])
    saida = tmp_path / "div.csv"

    assert main(["--cliente-caso-id", str(caso.id), "--esperado", str(externo), "--saida", str(saida)]) == 0

    assert "Quantidade diferente: 1" in capsys.readouterr().out
    linhas = list(csv.reader(open(saida, encoding="utf-8-sig"), delimiter=";"))
    assert linhas[0][0] == "divergencia" and linhas[1][0] == "quantidade_diferente"
    assert linhas[1][5] == "10"


def test_cli_csv_invalido_sai_com_2(db_session_factory, tmp_path, capsys):
    externo = _escrever(tmp_path / "e.csv", [[K1, "1", "x"]])
    assert main(["--cliente-caso-id", "1", "--esperado", str(externo)]) == 2
    assert "Erro no CSV externo" in capsys.readouterr().err


def test_comparar_separa_o_que_o_sistema_conta_fora_de_kg():
    esperado = {(K1, 1): D("10"), (K2, 1): D("5")}
    sistema = {(K1, 1): D("20"), (K2, 1): D("5")}  # K1 em PCT: 20 pacotes não são 10 kg
    unidades = {(K1, 1): "PCT", (K2, 1): "KG"}
    r = comparar(esperado, sistema, {}, unidades=unidades)
    assert r.diferentes == [] and r.so_externo == [] and r.so_sistema == []
    (fora,) = r.outra_unidade
    assert (fora["chave"], fora["unidade_final"], fora["quantidade_sistema"], fora["quantidade_externa"]) == (
        K1, "PCT", D("20"), D("10"))
    assert r.total == 1
    # sem o mapa de unidades, comporta-se como antes (compara tudo)
    assert len(comparar(esperado, sistema, {}).diferentes) == 1


def test_conferir_sinaliza_item_em_pct_e_a_saida_traz_a_unidade_final(db_session_factory, tmp_path, capsys):
    from app.models.models import ProdutoCanonico

    s = db_session_factory()
    caso = _caso(s)
    can = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Macarrao", unidade_contagem="PCT")
    s.add(can)
    s.commit()
    pct = _compra(s, caso, [dict(unidade="PCT", quantidade=D("20"), produto_canonico_id=can.id,
                                 descricao_original="MACARRAO")], numero="p")
    kg = _compra(s, caso, [dict(quantidade=D("100"))], numero="k")
    recalcular_contagem(s, caso.id)
    s.commit()
    externo = _escrever(tmp_path / "e.csv", [[pct.chave_acesso, "1", "10"], [kg.chave_acesso, "1", "100"]])
    saida = tmp_path / "div.csv"

    assert main(["--cliente-caso-id", str(caso.id), "--esperado", str(externo), "--saida", str(saida)]) == 0

    out = capsys.readouterr().out
    assert "Quantidade diferente: 0" in out and "Em outra unidade" in out and "(não comparado)" in out
    linhas = list(csv.reader(open(saida, encoding="utf-8-sig"), delimiter=";"))
    assert linhas[0][6] == "unidade_final"
    (linha,) = linhas[1:]
    assert linha[0] == "outra_unidade" and linha[6] == "PCT" and linha[4] == "20" and linha[3] == "10"
