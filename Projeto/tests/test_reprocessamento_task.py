import json
from datetime import datetime

from app.models.models import ExecucaoReprocessamento, LogAuditoria, RoleUsuario, StatusCadastro, Usuario
from app.reprocessamento.registro import Reprocessamento
from app.workers import tasks

NOME = "teste-reprocessamento"


def _usuario(session):
    usuario = Usuario(
        nome="Super", email="s@x.com", hashed_password="x",
        role=RoleUsuario.SUPERADMINISTRADOR, status_cadastro=StatusCadastro.APROVADO, is_active=True,
    )
    session.add(usuario)
    session.commit()
    return usuario


def _execucao(session, disparado_por_id=None, status="na_fila", origem_id=None):
    execucao = ExecucaoReprocessamento(
        nome=NOME, escopo="todos", disparado_por_id=disparado_por_id,
        status=status, iniciado_em=datetime.utcnow(), origem_id=origem_id,
    )
    session.add(execucao)
    session.commit()
    return execucao.id


def _registrar(monkeypatch, executar):
    monkeypatch.setitem(tasks.REPROCESSAMENTOS, NOME, Reprocessamento(descricao="x", executar=executar))


def _logs(session, execucao_id):
    return list(
        session.query(LogAuditoria).filter_by(reprocessamento_id=execucao_id).order_by(LogAuditoria.id)
    )


def test_sucesso_grava_dois_logs_ligados_a_execucao(db_session_factory, monkeypatch, trava_reprocessamento):
    _registrar(
        monkeypatch,
        lambda caso, renovar: {"notas_processadas": 3, "notas_com_problema": 1, "casos_recalculados": [7]},
    )
    session = db_session_factory()
    execucao_id = _execucao(session)

    assert tasks.executar_reprocessamento(execucao_id)["status"] == "ok"

    session.expire_all()
    execucao = session.get(ExecucaoReprocessamento, execucao_id)
    assert execucao.status == "concluido" and execucao.terminado_em is not None
    assert json.loads(execucao.resultado)["notas_processadas"] == 3
    logs = _logs(session, execucao_id)
    assert [log.acao for log in logs] == ["reprocessamento_iniciado", "reprocessamento_concluido"]
    assert all(log.usuario_id is None for log in logs)
    assert "3 nota(s)" in logs[1].resultado_resumo
    assert trava_reprocessamento.dono is None  # trava liberada


def test_execucao_manual_registra_usuario_e_repeticao(db_session_factory, monkeypatch):
    _registrar(monkeypatch, lambda caso, renovar: {})
    session = db_session_factory()
    usuario = _usuario(session)
    origem_id = _execucao(session, status="concluido")
    execucao_id = _execucao(session, disparado_por_id=usuario.id, origem_id=origem_id)

    tasks.executar_reprocessamento(execucao_id)

    logs = _logs(session, execucao_id)
    assert [log.usuario_id for log in logs] == [usuario.id, usuario.id]
    assert "repetição" in logs[0].resultado_resumo


def test_excecao_grava_iniciado_e_falhou_com_o_erro(db_session_factory, monkeypatch, trava_reprocessamento):
    def quebra(caso, renovar):
        raise ValueError("deu ruim " + "x" * 1000)

    _registrar(monkeypatch, quebra)
    session = db_session_factory()
    execucao_id = _execucao(session)

    assert tasks.executar_reprocessamento(execucao_id)["status"] == "falhou"

    session.expire_all()
    execucao = session.get(ExecucaoReprocessamento, execucao_id)
    assert execucao.status == "falhou" and "ValueError: deu ruim" in execucao.erro
    logs = _logs(session, execucao_id)
    assert [log.acao for log in logs] == ["reprocessamento_iniciado", "reprocessamento_falhou"]
    assert "deu ruim" in logs[1].resultado_resumo
    assert len(logs[1].resultado_resumo) < 450  # erro truncado no log
    assert trava_reprocessamento.dono is None


def test_sem_trava_manual_falha_sem_rodar_e_sem_log(db_session_factory, monkeypatch, trava_reprocessamento):
    chamadas = []
    _registrar(monkeypatch, lambda caso, renovar: chamadas.append(1) or {})
    trava_reprocessamento.dono = "outra-task"
    session = db_session_factory()
    usuario = _usuario(session)
    execucao_id = _execucao(session, disparado_por_id=usuario.id)

    assert tasks.executar_reprocessamento(execucao_id)["status"] == "ja_em_andamento"

    session.expire_all()
    execucao = session.get(ExecucaoReprocessamento, execucao_id)
    assert execucao.status == "falhou" and "outro reprocessamento" in execucao.erro
    assert chamadas == [] and _logs(session, execucao_id) == []
    assert trava_reprocessamento.dono == "outra-task"  # não mexeu na trava alheia


def test_sem_trava_automatica_reenfileira_com_countdown(db_session_factory, monkeypatch, trava_reprocessamento):
    chamadas = []
    _registrar(monkeypatch, lambda caso, renovar: chamadas.append(1) or {})
    trava_reprocessamento.dono = "outra-task"
    session = db_session_factory()
    execucao_id = _execucao(session)

    assert tasks.executar_reprocessamento(execucao_id)["status"] == "reenfileirada"

    tasks.executar_reprocessamento.apply_async.assert_called_once_with(
        args=[execucao_id], countdown=tasks.ESPERA_REENFILEIRAR_REPROCESSAMENTO
    )
    session.expire_all()
    assert session.get(ExecucaoReprocessamento, execucao_id).status == "na_fila"
    assert chamadas == [] and _logs(session, execucao_id) == []


def test_perda_de_trava_no_meio_aborta_como_falha(db_session_factory, monkeypatch, trava_reprocessamento):
    def roda(caso, renovar):
        renovar()  # ainda dono
        trava_reprocessamento.dono = "outra-task"  # expirou e outra assumiu
        renovar()
        return {}

    _registrar(monkeypatch, roda)
    session = db_session_factory()
    execucao_id = _execucao(session)

    assert tasks.executar_reprocessamento(execucao_id)["status"] == "falhou"

    session.expire_all()
    execucao = session.get(ExecucaoReprocessamento, execucao_id)
    assert execucao.status == "falhou" and "trava" in execucao.erro
    assert trava_reprocessamento.dono == "outra-task"  # não liberou a trava de outro


def test_nome_fora_do_registro_falha(db_session_factory):
    session = db_session_factory()
    execucao = ExecucaoReprocessamento(
        nome="nao-existe", escopo="todos", status="na_fila", iniciado_em=datetime.utcnow()
    )
    session.add(execucao)
    session.commit()

    assert tasks.executar_reprocessamento(execucao.id)["status"] == "falhou"
    session.expire_all()
    assert "registro" in session.get(ExecucaoReprocessamento, execucao.id).erro


def test_execucao_ja_encerrada_nao_roda_de_novo(db_session_factory, monkeypatch):
    chamadas = []
    _registrar(monkeypatch, lambda caso, renovar: chamadas.append(1) or {})
    session = db_session_factory()
    execucao_id = _execucao(session, status="concluido")

    assert tasks.executar_reprocessamento(execucao_id)["status"] == "ignorada"
    assert chamadas == []
