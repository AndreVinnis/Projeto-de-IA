"""A5: script que propõe/preenche ProdutoCanonico.marca a partir do nome."""

from app.models.models import ProdutoCanonico
from app.scripts import preencher_marca_canonicos as script
from app.scripts.preencher_marca_canonicos import propor_marcas
from tests.test_normalizacao_por_caso import _criar_caso


def test_propor_so_com_uma_marca_unica_e_sem_sobrescrever():
    propostas, nao = propor_marcas([
        (1, 7, "Carré Suíno Sadia 20kg", None),
        (2, 7, "Linguiça Calabresa Perdigão", ""),
        (3, 7, "Linguiça Toscana Aurora", "Sadia"),  # já tem marca: intocado, nem listado
        (4, 7, "Combo Sadia e Seara", None),  # duas marcas
        (5, 7, "Presunto Fatiado", None),  # nenhuma
    ])
    assert [(p.id, p.marca) for p in propostas] == [(1, "Sadia"), (2, "Perdigão")]
    assert [(i, motivo.split(":")[0]) for i, _, motivo in nao] == [
        (4, "mais de uma marca no nome"),
        (5, "nenhuma marca conhecida no nome"),
    ]


def _montar(db_session_factory):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Marca Canônicos")
    s.add_all([
        ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Carré Suíno Sadia 20kg", marca=None),
        ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Linguiça Aurora", marca="Perdigão"),
        ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Presunto Fatiado", marca=None),
    ])
    s.commit()
    caso_id = caso.id
    s.close()
    return caso_id


def test_dry_run_e_o_padrao_e_nao_grava(db_session_factory, monkeypatch, capsys):
    caso_id = _montar(db_session_factory)
    monkeypatch.setattr(script, "SessionLocal", db_session_factory)

    assert script.main(["--cliente-caso-id", str(caso_id)]) == 0

    s = db_session_factory()
    marcas = {c.nome_canonico: c.marca for c in s.query(ProdutoCanonico).all()}
    assert marcas["Carré Suíno Sadia 20kg"] is None
    saida = capsys.readouterr().out
    assert "dry-run" in saida and "Nada foi gravado" in saida


def test_aplicar_grava_so_a_marca_unica_e_nunca_sobrescreve(db_session_factory, monkeypatch, capsys):
    caso_id = _montar(db_session_factory)
    monkeypatch.setattr(script, "SessionLocal", db_session_factory)

    assert script.main(["--cliente-caso-id", str(caso_id), "--aplicar"]) == 0

    s = db_session_factory()
    marcas = {c.nome_canonico: c.marca for c in s.query(ProdutoCanonico).all()}
    assert marcas == {
        "Carré Suíno Sadia 20kg": "Sadia",
        "Linguiça Aurora": "Perdigão",  # existente, mesmo contradizendo o nome
        "Presunto Fatiado": None,
    }
    assert "1 marca(s) gravada(s)" in capsys.readouterr().out
