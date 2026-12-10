"""Relatório de consumo sobre logs sintéticos, sem escrita no banco."""

import json
from datetime import date, datetime
from unittest.mock import MagicMock

import pytest
from sqlalchemy import event

from app.ai.consumo import ConsumoNormalizacao
from app.models.models import LogAuditoria
from app.scripts import medir_normalizacao as script


def _resumo(caso=1, enviadas=2, status="ok", **contadores):
    consumo = ConsumoNormalizacao(descricoes_enviadas_ia=enviadas).para_dict()
    consumo.update(contadores)
    return {
        "cliente_caso_id": caso, "status": status, "descricoes_unicas": 2,
        "consumo": consumo, "duracao_segundos": 1.25,
    }


def _log(resumo, dia=23, acao="normalizacao_execucao"):
    return LogAuditoria(
        acao=acao, criado_em=datetime(2026, 10, dia),
        resultado_resumo=json.dumps(resumo, ensure_ascii=False),
    )


@pytest.fixture
def banco(db_session_factory, monkeypatch):
    monkeypatch.setattr(script, "SessionLocal", db_session_factory)
    return db_session_factory


def test_medias_ponderadas_separam_tokens_e_excluem_falhas_antigos_e_data(banco):
    antigo = _resumo(tokens_entrada=9000)
    for campo in script.CAMPOS_R2C:
        del antigo["consumo"][campo]
    with banco() as db:
        logs = [
            _log(_resumo(enviadas=2, tokens_entrada=10, tokens_cache_criacao=6,
                         tokens_cache_leitura=4, tokens_saida=2), dia=22),
            _log(_resumo(enviadas=8, tokens_entrada=90, tokens_cache_criacao=24,
                         tokens_cache_leitura=16, tokens_saida=18)),
            _log(_resumo(tokens_entrada=9000), dia=21),
            _log(_resumo(status="falha_lote", tokens_entrada=9000)),
            _log(_resumo(status="erro_inesperado", tokens_entrada=9000)),
            _log(antigo),
            _log(_resumo(enviadas=0)),
            _log(_resumo(caso=2, tokens_entrada=9000)),
            _log(_resumo(tokens_entrada=9000), acao="outra_acao"),
        ]
        db.add_all(logs)
        db.commit()
    relatorio = script.medir_consumo(1, desde=date(2026, 10, 22))
    assert len(relatorio["execucoes"]) == 7
    assert relatorio["execucoes_comparaveis"] == 2
    assert relatorio["descricoes_enviadas_comparaveis"] == 10
    assert relatorio["medias_por_descricao_enviada"] == {
        "tokens_entrada": "10.000000", "tokens_cache_criacao": "3.000000",
        "tokens_cache_leitura": "2.000000", "tokens_saida": "2.000000",
    }
    assert {l["log_id"] for l in relatorio["lacunas"]} == {logs[3].id, logs[4].id}
    legado = next(e for e in relatorio["execucoes"] if e["log_id"] == logs[5].id)
    assert legado["anterior_r2c"] is True
    assert "anterior à R2c" in legado["exclusoes_das_medias"]
    assert all(legado["consumo"][campo] == 0 for campo in script.CAMPOS_R2C)
    assert legado["consumo"]["tokens_entrada"] == 9000


def test_lacunas_nao_atribuem_json_invalido_ao_caso(banco):
    sem_consumo = _resumo()
    del sem_consumo["consumo"]
    sem_campo = _resumo()
    del sem_campo["consumo"]["tentativas_embedding"]
    with banco() as db:
        invalido = _log({})
        invalido.resultado_resumo = "JSON SINTETICO INVALIDO"
        logs = [
            invalido, _log([]), _log(None), _log({}), _log(sem_consumo),
            _log(_resumo(tokens_entrada="inválido")), _log(sem_campo),
            _log({"cliente_caso_id": 2}),
        ]
        db.add_all(logs)
        db.commit()
    relatorio = script.medir_consumo(1)
    assert len(relatorio["execucoes"]) == 3
    assert {l["log_id"] for l in relatorio["lacunas"]} == {l.id for l in logs[:6]}
    assert all(l["cliente_caso_id"] is None for l in relatorio["lacunas"] if l["log_id"] in {
        log.id for log in logs[:4]
    })
    assert relatorio["execucoes_comparaveis"] == 0
    assert relatorio["medias_por_descricao_enviada"] == dict.fromkeys(script.CAMPOS_TOKENS)


def test_ultimas_filtra_caso_antes_do_limite_e_desempata_por_id(banco):
    with banco() as db:
        logs = [
            _log(_resumo(), dia=21), _log(_resumo(), dia=22),
            _log(_resumo(enviadas=5, tokens_entrada=15), dia=22),
            _log(_resumo(status="falha_lote")), _log(_resumo(caso=2)),
        ]
        db.add_all(logs)
        db.commit()
    relatorio = script.medir_consumo(1, ultimas=2)
    assert [e["log_id"] for e in relatorio["execucoes"]] == [logs[3].id, logs[2].id]
    assert relatorio["execucoes_comparaveis"] == 1
    assert relatorio["medias_por_descricao_enviada"]["tokens_entrada"] == "3.000000"
    assert [l["log_id"] for l in relatorio["lacunas"]] == [logs[3].id]


def test_main_lista_metricas_sem_flush_commit_ou_linhas_alteradas(banco, monkeypatch, capsys):
    resumo = _resumo(
        tentativas_claude=2, respostas_claude=1, tentativas_embedding=3,
        chamadas_embedding=2, textos_embedding=3,
        chamadas_embedding_consulta=1, textos_embedding_consulta=2,
        chamadas_embedding_documento=1, textos_embedding_documento=1,
    )
    resumo["motivo"] = "DESCRICAO SINTETICA QUE NAO DEVE SER EXIBIDA"
    with banco() as db:
        db.add(_log(resumo))
        db.commit()
        antes = db.query(LogAuditoria.__table__).all()
    leitura = banco()
    monkeypatch.setattr(script, "SessionLocal", lambda: leitura)
    flush = MagicMock(side_effect=AssertionError("flush proibido"))
    commit = MagicMock(side_effect=AssertionError("commit proibido"))
    rollback = MagicMock(wraps=leitura.rollback)
    fechar = MagicMock(wraps=leitura.close)
    monkeypatch.setattr(leitura, "flush", flush)
    monkeypatch.setattr(leitura, "commit", commit)
    monkeypatch.setattr(leitura, "rollback", rollback)
    monkeypatch.setattr(leitura, "close", fechar)
    consultas = []

    def registrar(conn, cursor, statement, parameters, context, executemany):
        consultas.append(statement)

    engine = leitura.get_bind()
    event.listen(engine, "before_cursor_execute", registrar)
    try:
        assert script.main([
            "consumo", "--cliente-caso-id", "1", "--ultimas", "10", "--desde", "2026-10-23",
        ]) == 0
    finally:
        event.remove(engine, "before_cursor_execute", registrar)
    saida = capsys.readouterr().out
    relatorio = json.loads(saida)
    execucao = relatorio["execucoes"][0]
    assert execucao["consumo"] == resumo["consumo"]
    assert execucao["data"] == "2026-10-23T00:00:00"
    assert execucao["status"] == "ok"
    assert execucao["descricoes_unicas"] == 2
    assert execucao["duracao_segundos"] == 1.25
    assert resumo["motivo"] not in saida
    flush.assert_not_called()
    commit.assert_not_called()
    rollback.assert_called_once_with()
    fechar.assert_called_once_with()
    assert consultas and all(sql.lstrip().upper().startswith("SELECT") for sql in consultas)
    with banco() as db:
        assert db.query(LogAuditoria.__table__).all() == antes


def test_rollback_e_close_mesmo_se_leitura_falhar(monkeypatch):
    db = MagicMock()
    db.query.side_effect = RuntimeError("falha sintética na leitura")
    monkeypatch.setattr(script, "SessionLocal", lambda: db)
    with pytest.raises(RuntimeError, match="falha sintética na leitura"):
        script.medir_consumo(1)
    db.rollback.assert_called_once_with()
    db.close.assert_called_once_with()
    db.flush.assert_not_called()
    db.commit.assert_not_called()


@pytest.mark.parametrize("argumentos", [
    [], ["consumo"], ["consumo", "--cliente-caso-id", "0"],
    ["consumo", "--cliente-caso-id", "abc"],
    ["consumo", "--cliente-caso-id", "1", "--ultimas", "-1"],
    ["consumo", "--cliente-caso-id", "1", "--desde", "2026-02-30"],
    ["consumo", "--cliente-caso-id", "1", "--desde", "20261023"],
])
def test_argumentos_invalidos_nao_abrem_sessao(argumentos, monkeypatch):
    abrir = MagicMock()
    monkeypatch.setattr(script, "SessionLocal", abrir)
    with pytest.raises(SystemExit) as erro:
        script.main(argumentos)
    assert erro.value.code == 2
    abrir.assert_not_called()


def test_caso_sem_execucoes_nao_divide_por_zero(banco):
    relatorio = script.medir_consumo(1)
    assert relatorio["execucoes"] == relatorio["lacunas"] == []
    assert relatorio["execucoes_comparaveis"] == relatorio["descricoes_enviadas_comparaveis"] == 0
    assert relatorio["medias_por_descricao_enviada"] == dict.fromkeys(script.CAMPOS_TOKENS)
