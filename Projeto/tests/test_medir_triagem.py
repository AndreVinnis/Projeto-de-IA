"""Relatórios sintéticos de cobertura e consistência, estritamente de leitura."""

import json
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import event

from app.models.models import (
    ItemNota, LogAuditoria, Nota, ProdutoCanonico, StatusRevisao, SugestaoNormalizacao,
)
from app.scripts import medir_normalizacao as script
from app.workers import tasks
from tests.test_triagem_adaptador import (
    DESCRICAO_CARRE, _base, _canonico, _cenario_estimativa, _item, _sugestao,
)


def _esperado_estimativa(caso_id):
    return {
        "cliente_caso_id": caso_id,
        "desde": None,
        "versao_nucleo": "2",
        "itens_pendentes": 7,
        "chaves_pendentes": 5,
        "chaves_resolvidas_sim": 1,
        "p1_cobertura_chaves": Decimal("0.2000"),
        "chaves_resolvidas_sim_ou_talvez_sim": 2,
        "cobertura_chaves_sim_ou_talvez_sim": Decimal("0.4000"),
        "itens_por_classe": {"SIM": 3, "TALVEZ_SIM": 1, "TALVEZ_NAO": 2, "NAO": 1},
        "chaves_por_classe": {"SIM": 2, "TALVEZ_SIM": 1, "TALVEZ_NAO": 2, "NAO": 1},
        "itens_por_trava": {"1": 1, "2": 1, "4": 0, "5": 0, "6": 0},
        "tamanho_lote_ia": 50,
        "chamadas_estimadas_atual": 1,
        "chamadas_estimadas_com_sim": 1,
        "itens_marca_gravada_diferente": 5,
        "vinculados_marca_gravada_diferente": 1,
        "execucoes_comparaveis": 0,
        "tokens_medios_por_descricao_enviada": dict.fromkeys(script.CAMPOS_TOKENS),
    }


def _esperado_consistencia(caso_id):
    return {
        "cliente_caso_id": caso_id, "versao_nucleo": "2",
        "grupos": 3, "grupos_canonico_unico": 2, "itens": 7,
        "p1_consistencia": Decimal("0.6667"),
        "grupos_multiplas_origens": 2,
        "grupos_multiplas_origens_canonico_unico": 1,
        "itens_multiplas_origens": 5,
        "consistencia_multiplas_origens": Decimal("0.5000"),
    }


def _cenario_consistencia(fabrica):
    with fabrica() as db:
        d = _base(db)
        for nome, produto, marca in (
            ("c1", "Carré Suíno Sadia", "Sadia"),
            ("c2", "Linguiça Toscana Perdigão", "Perdigão"),
            ("c3", "Linguiça Calabresa Perdigão", "Perdigão"),
            ("c4", "Coxa de Frango Sadia", "Sadia"),
            ("c5", "Filé de Peito Sadia", "Sadia"),
            ("c6", "Presunto Cozido Sadia", "Sadia"),
        ):
            d[nome] = _canonico(db, d["a"], produto, marca)
        d["cb1"] = _canonico(db, d["b"], "Linguiça Toscana Perdigão", "Perdigão")
        d["cb2"] = _canonico(db, d["b"], "Linguiça Calabresa Perdigão", "Perdigão")
        for nome, descricao, ncm, canonico, dia, hora in (
            ("g1a", DESCRICAO_CARRE, "02031900", "c1", 20, 8),
            ("g1b", DESCRICAO_CARRE, "02031900", "c1", 20, 15),
            ("g2a", "LINGUICA TOSCANA PERDIGAO", "16010000", "c2", 20, 10),
            ("g2b", "LINGUICA TOSCANA PERDIGAO", "16010000", "c3", None, None),
            ("g3a", "COXA FRANGO SADIA", "02071400", "c4", 20, 9),
            ("g3b", "COXA FRANGO SADIA", "02071400", "c4", 21, 9),
            ("g3c", "COXA FRANGO SADIA", "02071400", "c4", None, None),
        ):
            d[nome] = _item(db, d["na"], descricao, ncm, canonico=d[canonico])
            if dia:
                _sugestao(db, d[nome], d[canonico], StatusRevisao.CONFIRMADO,
                          criado_em=datetime(2026, 10, dia, hora))
        for _ in range(2):
            _item(db, d["na"], "SADIA", canonico=d["c1"])
            _item(db, d["na"], "FILE PEITO SADIA", None, canonico=d["c5"])
            _item(db, d["nac"], "COXA FRANGO SADIA", "02071400", canonico=d["c3"])
        _item(db, d["na"], "PRESUNTO COZIDO SADIA", "16010000", canonico=d["c6"])
        _item(db, d["na"], DESCRICAO_CARRE)
        for canonico in ("cb1", "cb2"):
            _item(db, d["nb"], "LINGUICA TOSCANA PERDIGAO", "16010000", canonico=d[canonico])
        db.commit()
    return d


def _snapshot(fabrica):
    with fabrica() as db:
        return {
            modelo.__tablename__: db.query(modelo.__table__).order_by(modelo.id).all()
            for modelo in (ItemNota, SugestaoNormalizacao, ProdutoCanonico, Nota, LogAuditoria)
        }


@contextmanager
def _somente_leitura(fabrica, monkeypatch):
    sessoes, consultas = [], []
    with fabrica() as db:
        engine = db.get_bind()

    def abrir():
        if sessoes:
            # A leitura dos logs só pode começar depois de fechar a do caso.
            sessoes[-1].rollback.assert_called_once_with()
            sessoes[-1].close.assert_called_once_with()
        leitura = fabrica()
        leitura.autoflush = True
        monkeypatch.setattr(leitura, "flush", MagicMock(side_effect=AssertionError("flush proibido")))
        monkeypatch.setattr(leitura, "commit", MagicMock(side_effect=AssertionError("commit proibido")))
        monkeypatch.setattr(leitura, "rollback", MagicMock(wraps=leitura.rollback))
        monkeypatch.setattr(leitura, "close", MagicMock(wraps=leitura.close))
        sessoes.append(leitura)
        return leitura

    def registrar(conn, cursor, statement, parameters, context, executemany):
        consultas.append(statement)

    monkeypatch.setattr(script, "SessionLocal", abrir)
    event.listen(engine, "before_cursor_execute", registrar)
    try:
        yield sessoes, consultas
    finally:
        event.remove(engine, "before_cursor_execute", registrar)
    for sessao in sessoes:
        sessao.flush.assert_not_called()
        sessao.commit.assert_not_called()
        sessao.rollback.assert_called_once_with()
        sessao.close.assert_called_once_with()
    assert consultas and all(sql.lstrip().upper().startswith("SELECT") for sql in consultas)


def test_estimativa_literal_duas_sessoes_e_nenhuma_escrita(db_session_factory, monkeypatch):
    d = _cenario_estimativa(db_session_factory)
    antes = _snapshot(db_session_factory)
    with _somente_leitura(db_session_factory, monkeypatch) as (sessoes, _):
        relatorio = script.medir_estimativa(d["a"].id)
        assert len(sessoes) == 2
    assert relatorio == _esperado_estimativa(d["a"].id)
    assert list(relatorio) == list(_esperado_estimativa(d["a"].id))
    assert sum(relatorio["itens_por_classe"].values()) == relatorio["itens_pendentes"]
    assert _snapshot(db_session_factory) == antes


def test_lote_vem_do_worker_na_hora_do_uso(db_session_factory, monkeypatch):
    d = _cenario_estimativa(db_session_factory)
    monkeypatch.setattr(script, "SessionLocal", db_session_factory)
    monkeypatch.setattr(tasks, "TAMANHO_LOTE_IA", 2)
    relatorio = script.medir_estimativa(d["a"].id)
    esperado = _esperado_estimativa(d["a"].id)
    esperado.update(tamanho_lote_ia=2, chamadas_estimadas_atual=3, chamadas_estimadas_com_sim=2)
    assert relatorio == esperado


def test_desde_so_restringe_as_medias_de_consumo(db_session_factory, monkeypatch):
    d = _cenario_estimativa(db_session_factory)
    monkeypatch.setattr(script, "SessionLocal", db_session_factory)
    with db_session_factory() as db:
        for dia, tokens in ((20, 100), (25, 10)):
            consumo = script.ConsumoNormalizacao(descricoes_enviadas_ia=2, tokens_entrada=tokens)
            db.add(LogAuditoria(
                acao="normalizacao_execucao", criado_em=datetime(2026, 10, dia),
                resultado_resumo=json.dumps({
                    "cliente_caso_id": d["a"].id, "status": "ok", "consumo": consumo.para_dict(),
                }),
            ))
        db.commit()
    relatorio = script.medir_estimativa(d["a"].id, desde=date(2026, 10, 23))
    esperado = _esperado_estimativa(d["a"].id)
    esperado.update(desde="2026-10-23", execucoes_comparaveis=1,
                    tokens_medios_por_descricao_enviada={
                        campo: "5.000000" if campo == "tokens_entrada" else "0.000000"
                        for campo in script.CAMPOS_TOKENS
                    })
    assert relatorio == esperado


def test_consistencia_literal_uma_sessao_e_nenhuma_escrita(db_session_factory, monkeypatch):
    d = _cenario_consistencia(db_session_factory)
    antes = _snapshot(db_session_factory)
    with _somente_leitura(db_session_factory, monkeypatch) as (sessoes, consultas):
        relatorio = script.medir_consistencia(d["a"].id)
        assert len(sessoes) == 1
    assert relatorio == _esperado_consistencia(d["a"].id)
    # As origens vêm juntas, não de uma consulta por item.
    assert sum("sugestoes_normalizacao" in sql.lower() for sql in consultas) == 1
    assert _snapshot(db_session_factory) == antes


def test_origem_e_a_confirmacao_de_menor_id_nao_a_menor_data(db_session_factory, monkeypatch):
    d = _cenario_consistencia(db_session_factory)
    with db_session_factory() as db:
        _sugestao(db, d["g1b"], d["c1"], StatusRevisao.CONFIRMADO,
                  criado_em=datetime(2026, 10, 19, 9))
        db.commit()
    monkeypatch.setattr(script, "SessionLocal", db_session_factory)
    assert script.medir_consistencia(d["a"].id) == _esperado_consistencia(d["a"].id)


def test_origens_sem_data_sao_distintas_por_sugestao(db_session_factory, monkeypatch):
    d = _cenario_consistencia(db_session_factory)
    with db_session_factory() as db:
        db.query(SugestaoNormalizacao).filter(
            SugestaoNormalizacao.item_nota_id.in_([d["g1a"].id, d["g1b"].id]),
        ).update({SugestaoNormalizacao.criado_em: None}, synchronize_session=False)
        db.commit()
    monkeypatch.setattr(script, "SessionLocal", db_session_factory)
    esperado = _esperado_consistencia(d["a"].id)
    esperado.update(grupos_multiplas_origens=3, grupos_multiplas_origens_canonico_unico=2,
                    itens_multiplas_origens=7, consistencia_multiplas_origens=Decimal("0.6667"))
    assert script.medir_consistencia(d["a"].id) == esperado


@pytest.mark.parametrize("comando,campo,valor,descricao", [
    ("estimar", "p1_cobertura_chaves", "0.2000", DESCRICAO_CARRE),
    ("consistencia", "p1_consistencia", "0.6667", "LINGUICA TOSCANA PERDIGAO"),
])
def test_main_decimais_como_string_e_detalhes_optativos(
    db_session_factory, monkeypatch, capsys, comando, campo, valor, descricao,
):
    criar = _cenario_estimativa if comando == "estimar" else _cenario_consistencia
    d = criar(db_session_factory)
    monkeypatch.setattr(script, "SessionLocal", db_session_factory)
    args = [comando, "--cliente-caso-id", str(d["a"].id)]
    assert script.main(args) == 0
    saida = capsys.readouterr().out
    assert json.loads(saida)[campo] == valor
    assert DESCRICAO_CARRE not in saida and descricao not in saida
    assert '"detalhes"' not in saida
    assert script.main(args + ["--detalhes"]) == 0
    detalhado = capsys.readouterr().out
    assert descricao in detalhado
    relatorio = json.loads(detalhado)
    assert relatorio[campo] == valor
    if comando == "estimar":
        assert [r["item_id"] for r in relatorio["detalhes"]] == [d[f"p{i}"].id for i in range(1, 8)]
        assert [r["classe"] for r in relatorio["detalhes"]] == [
            "SIM", "SIM", "TALVEZ_SIM", "SIM", "TALVEZ_NAO", "TALVEZ_NAO", "NAO",
        ]
        assert set(relatorio["detalhes"][0]) == {
            "item_id", "descricao", "marca", "ncm", "classe", "canonico_id", "trava", "itens_historico", "motivo",
        }
    else:
        assert relatorio["detalhes"] == [{
            "descricao_norm": "LINGUICA TOSCANA PERDIGAO", "marca_norm": "PERDIGAO",
            "ncm": "16010000", "canonicos": [d["c2"].id, d["c3"].id], "itens": 2,
        }]


@pytest.mark.parametrize("argumentos", [
    ["estimar"], ["estimar", "--cliente-caso-id", "0"],
    ["estimar", "--cliente-caso-id", "1", "--desde", "20261023"],
    ["consistencia"], ["consistencia", "--cliente-caso-id", "0"],
])
def test_argumentos_invalidos_nao_abrem_sessao(argumentos, monkeypatch):
    abrir = MagicMock()
    monkeypatch.setattr(script, "SessionLocal", abrir)
    with pytest.raises(SystemExit) as erro:
        script.main(argumentos)
    assert erro.value.code == 2
    abrir.assert_not_called()


@pytest.mark.parametrize("medir", [script.medir_estimativa, script.medir_consistencia])
def test_caso_invalido_nao_abre_sessao(medir, monkeypatch):
    abrir = MagicMock()
    monkeypatch.setattr(script, "SessionLocal", abrir)
    with pytest.raises(ValueError, match="positivo"):
        medir(0)
    abrir.assert_not_called()


@pytest.mark.parametrize("medir", [script.medir_estimativa, script.medir_consistencia])
def test_rollback_e_close_mesmo_se_leitura_falhar(medir, monkeypatch):
    db = MagicMock()
    db.query.side_effect = RuntimeError("falha sintética na leitura")
    monkeypatch.setattr(script, "SessionLocal", lambda: db)
    with pytest.raises(RuntimeError, match="falha sintética na leitura"):
        medir(1)
    db.rollback.assert_called_once_with()
    db.close.assert_called_once_with()
    db.flush.assert_not_called()
    db.commit.assert_not_called()


def test_relatorios_vazios_nao_dividem_por_zero(db_session_factory, monkeypatch):
    monkeypatch.setattr(script, "SessionLocal", db_session_factory)
    estimativa = script.medir_estimativa(1)
    consistencia = script.medir_consistencia(1)
    assert estimativa["p1_cobertura_chaves"] is None
    assert estimativa["cobertura_chaves_sim_ou_talvez_sim"] is None
    assert estimativa["chamadas_estimadas_atual"] == estimativa["chamadas_estimadas_com_sim"] == 0
    assert estimativa["itens_por_classe"] == dict.fromkeys(script.nucleo.CLASSES, 0)
    assert consistencia["p1_consistencia"] is None
    assert consistencia["consistencia_multiplas_origens"] is None
    assert consistencia["itens"] == consistencia["grupos"] == 0
