import csv
from datetime import datetime
from decimal import Decimal

import pytest

from app.contagem.motor import recalcular_contagem
from app.scripts import pacote_conferencia
from tests.test_contagem_motor import _canonico, _caso, _compra, _devolucao


def _ler(caminho):
    with open(caminho, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))


@pytest.fixture
def caso_com_dados(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    a = _canonico(s, caso, "Calabresa")
    b = _canonico(s, caso, "Mortadela")
    c1 = _compra(s, caso, [dict(quantidade=Decimal("100"), produto_canonico_id=a.id)],
                 data=datetime(2021, 3, 1), numero="1")
    _devolucao(s, caso, [dict(quantidade=Decimal("40"), produto_canonico_id=a.id)],
               refs=[c1.chave_acesso], data=datetime(2021, 4, 1), numero="2")
    _compra(s, caso, [dict(quantidade=Decimal("50"), produto_canonico_id=b.id)],
            data=datetime(2021, 5, 1), numero="3")
    _compra(s, caso, [dict(quantidade=Decimal("9"), unidade="UN", unidade_trib="UN", quantidade_trib=Decimal("9"), descricao_original="SEM PESO")],
            data=datetime(2021, 6, 1), numero="4")  # fora, sem produto
    _compra(s, caso, [dict(quantidade=Decimal("70"), produto_canonico_id=a.id)],
            data=datetime(2022, 1, 5), numero="5")  # fora do período
    recalcular_contagem(s, caso.id)
    s.commit()
    return caso, a, b


def test_gera_os_quatro_arquivos(caso_com_dados, tmp_path):
    caso, a, _ = caso_com_dados
    saida = tmp_path / "pacote"
    contagens = pacote_conferencia.gerar_pacote(
        caso.id, [a.id], datetime(2021, 1, 1).date(), datetime(2021, 12, 31).date(), saida
    )
    assert sorted(p.name for p in saida.iterdir()) == sorted(
        ["itens_produtos.csv", "itens_periodo.csv", "resumo_produto_ano.csv", "itens_fora_por_motivo.csv"]
    )

    produtos = _ler(saida / "itens_produtos.csv")  # só a Calabresa em 2021: compra e devolução
    assert sorted(l["Número da nota"] for l in produtos) == ["1", "2"]

    periodo = _ler(saida / "itens_periodo.csv")  # sem filtro de produto, inclui o fora sem canônico
    assert sorted(l["Número da nota"] for l in periodo) == ["1", "2", "3", "4"]
    assert next(l for l in periodo if l["Número da nota"] == "4")["Situação"] == "fora"

    resumo = _ler(saida / "resumo_produto_ano.csv")
    calabresa = next(l for l in resumo if l["Produto efetivo"] == "Calabresa")
    assert (calabresa["Ano"], calabresa["Entradas brutas"], calabresa["Devoluções de compra"],
            calabresa["Vendas"], calabresa["Líquido (entradas - devoluções)"]) == ("2021", "100", "40", "0", "60")
    assert {l["Ano"] for l in resumo} == {"2021"}  # 2022 fora do período

    fora = _ler(saida / "itens_fora_por_motivo.csv")  # caso inteiro, sem filtro de período
    assert [l["Número da nota"] for l in fora] == ["4"]
    assert fora[0]["Código do motivo"] == "quantidade_sem_sugestao"

    assert contagens == {"itens_produtos.csv": 2, "itens_periodo.csv": 4, "resumo_produto_ano.csv": 3,
                         "itens_fora_por_motivo.csv": 1}


def test_main_exige_produtos_e_grava(caso_com_dados, tmp_path, capsys):
    caso, a, b = caso_com_dados
    with pytest.raises(SystemExit):
        pacote_conferencia.main(["--cliente-caso-id", str(caso.id), "--saida", str(tmp_path)])
    codigo = pacote_conferencia.main(
        ["--cliente-caso-id", str(caso.id), "--produtos", f"{a.id},{b.id}", "--inicio", "2021-01-01",
         "--fim", "2022-12-31", "--saida", str(tmp_path / "x")]
    )
    assert codigo == 0
    assert len(_ler(tmp_path / "x" / "itens_produtos.csv")) == 4
    assert "itens_produtos.csv: 4 linhas" in capsys.readouterr().out
