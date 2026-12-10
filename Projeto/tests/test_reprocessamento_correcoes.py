"""Correções da revisão crítica do reprocessamento automático: órfãs, trava,
caso excluído, execução automática repetida, resumo e engine do worker."""
import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.models.models import (
    ClienteCaso,
    ExecucaoReprocessamento,
    ItemNota,
    LogAuditoria,
    Nota,
    RoleUsuario,
    StatusCadastro,
    TipoNota,
    Usuario,
)
from app.reprocessamento.registro import REPROCESSAMENTOS, Reprocessamento
from app.scripts import reprocessar_campos_auditoria as script
from app.workers import tasks

NOME = "teste-correcoes"
FIXTURE = Path(__file__).parent / "fixtures" / "nfe_sem_namespace_completa.xml"


def _registrar(monkeypatch, executar):
    definicao = Reprocessamento(descricao="x", executar=executar)
    monkeypatch.setattr(tasks, "REPROCESSAMENTOS", {NOME: definicao})
    monkeypatch.setitem(REPROCESSAMENTOS, NOME, definicao)  # as rotas leem do mesmo dict


def _execucao(session, **kw):
    base = dict(nome=NOME, escopo="todos", status="na_fila", iniciado_em=datetime.utcnow())
    base.update(kw)
    execucao = ExecucaoReprocessamento(**base)
    session.add(execucao)
    session.commit()
    return execucao.id


def _superadmin(session, email="s@x.com"):
    usuario = Usuario(
        nome="S", email=email, hashed_password="x", role=RoleUsuario.SUPERADMINISTRADOR,
        status_cadastro=StatusCadastro.APROVADO, is_active=True,
    )
    session.add(usuario)
    session.commit()
    return usuario


def _recarregar(db_session_factory, execucao_id):
    session = db_session_factory()
    return session.get(ExecucaoReprocessamento, execucao_id)


# --- achados 2 e 3: órfãs ---------------------------------------------------

def test_na_fila_perdida_com_trava_livre_vira_falhou(db_session_factory, monkeypatch):
    _registrar(monkeypatch, lambda caso, renovar: {})
    antiga = datetime.utcnow() - tasks.MAX_ESPERA_NA_FILA - timedelta(minutes=1)
    eid = _execucao(db_session_factory(), status="na_fila", iniciado_em=antiga)

    resumo = tasks.agendar_reprocessamentos_pendentes()

    assert resumo["orfas"] == 1
    execucao = _recarregar(db_session_factory, eid)
    assert execucao.status == "falhou" and execucao.erro == "mensagem perdida na fila"
    log = db_session_factory().query(LogAuditoria).filter_by(reprocessamento_id=eid).one()
    assert log.acao == "reprocessamento_falhou"


def test_redis_fora_do_ar_nao_marca_execucao_viva_como_orfa(db_session_factory, monkeypatch):
    # Com o Redis fora, a task roda sem trava: a leitura que falhou não prova
    # que a execução em_andamento morreu.
    _registrar(monkeypatch, lambda caso, renovar: {})
    eid = _execucao(db_session_factory(), status="em_andamento")
    monkeypatch.setattr("app.core.trava_reprocessamento.em_andamento", lambda: False)
    monkeypatch.setattr("app.core.trava_reprocessamento.livre_confirmada", lambda: False)

    assert tasks.recuperar_orfas_reprocessamento(db_session_factory()) == 0
    assert _recarregar(db_session_factory, eid).status == "em_andamento"


def test_na_fila_recente_nao_e_tocada(db_session_factory, monkeypatch):
    _registrar(monkeypatch, lambda caso, renovar: {})
    eid = _execucao(db_session_factory(), status="na_fila")

    assert tasks.agendar_reprocessamentos_pendentes()["orfas"] == 0
    assert _recarregar(db_session_factory, eid).status == "na_fila"


def test_trava_ocupada_nao_mexe_e_reagenda_o_agendador(db_session_factory, monkeypatch, trava_reprocessamento):
    _registrar(monkeypatch, lambda caso, renovar: {})
    reagendar = []
    monkeypatch.setattr(
        tasks.agendar_reprocessamentos_pendentes_task, "apply_async", lambda **kw: reagendar.append(kw)
    )
    eid = _execucao(db_session_factory(), status="em_andamento")
    trava_reprocessamento.dono = "task-de-worker-morto"

    resumo = tasks.agendar_reprocessamentos_pendentes()

    assert resumo == {"orfas": 0, "agendadas": []}
    assert _recarregar(db_session_factory, eid).status == "em_andamento"
    assert reagendar == [{"countdown": tasks.trava_reprocessamento.TTL_TRAVA + 60}]


def test_passada_depois_da_trava_expirar_recupera_a_orfa_e_reagenda(
    db_session_factory, monkeypatch, trava_reprocessamento
):
    _registrar(monkeypatch, lambda caso, renovar: {})
    eid = _execucao(db_session_factory(), status="em_andamento")
    trava_reprocessamento.dono = None  # o TTL do morto venceu

    resumo = tasks.agendar_reprocessamentos_pendentes_task()

    assert resumo["orfas"] == 1 and resumo["agendadas"] == [NOME]
    execucao = _recarregar(db_session_factory, eid)
    assert execucao.status == "falhou" and execucao.erro == "interrompido: worker reiniciou"


def test_get_recupera_orfa_de_trava_expirada(db_session_factory, monkeypatch, client, logar_usuario, trava_reprocessamento):
    _registrar(monkeypatch, lambda caso, renovar: {})
    session = db_session_factory()
    eid = _execucao(session, status="em_andamento")
    logar_usuario(_superadmin(session))
    trava_reprocessamento.dono = None

    corpo = client.get(f"/api/reprocessamentos/{eid}").json()

    assert corpo["status"] == "falhou" and corpo["em_andamento"] is False
    assert corpo["erro"] == "interrompido: worker reiniciou"


def test_get_com_trava_ocupada_mantem_em_andamento(db_session_factory, monkeypatch, client, logar_usuario, trava_reprocessamento):
    _registrar(monkeypatch, lambda caso, renovar: {})
    session = db_session_factory()
    eid = _execucao(session, status="em_andamento")
    logar_usuario(_superadmin(session))
    trava_reprocessamento.dono = "task-viva"

    corpo = client.get(f"/api/reprocessamentos/{eid}").json()

    assert corpo["status"] == "em_andamento" and corpo["em_andamento"] is True


def test_repetir_nao_da_409_por_orfa_presa(db_session_factory, monkeypatch, client, logar_usuario):
    _registrar(monkeypatch, lambda caso, renovar: {})
    session = db_session_factory()
    antiga = _execucao(session, status="falhou")
    _execucao(session, status="na_fila", iniciado_em=datetime.utcnow() - timedelta(hours=1))
    logar_usuario(_superadmin(session))

    resposta = client.post(f"/api/reprocessamentos/{antiga}/repetir")

    assert resposta.status_code == 202


# --- achado 4: Redis fora do ar só vale para o `adquirir` -------------------

def test_apply_async_que_falha_nao_roda_sem_trava(db_session_factory, monkeypatch, trava_reprocessamento):
    chamadas = []
    _registrar(monkeypatch, lambda caso, renovar: chamadas.append(caso) or {})
    trava_reprocessamento.dono = "outra-task-viva"

    def quebra(*a, **k):
        raise ConnectionError("broker piscou")

    monkeypatch.setattr("app.workers.tasks.executar_reprocessamento.apply_async", quebra)
    eid = _execucao(db_session_factory())

    with pytest.raises(ConnectionError):
        tasks.executar_reprocessamento(eid)

    assert chamadas == []
    assert _recarregar(db_session_factory, eid).status == "falhou"
    assert trava_reprocessamento.dono == "outra-task-viva"


def test_redis_fora_do_ar_no_adquirir_segue_sem_trava(db_session_factory, monkeypatch):
    chamadas = []
    _registrar(monkeypatch, lambda caso, renovar: chamadas.append(caso) or {})

    def fora(_task_id):
        raise ConnectionError("redis fora")

    monkeypatch.setattr("app.core.trava_reprocessamento.adquirir", fora)
    eid = _execucao(db_session_factory())

    tasks.executar_reprocessamento(eid)

    assert chamadas == [None]
    assert _recarregar(db_session_factory, eid).status == "concluido"


# --- achado 5: caso excluído -------------------------------------------------

def test_escopo_caso_sem_caso_encerra_sem_rodar(db_session_factory, monkeypatch):
    chamadas = []
    _registrar(monkeypatch, lambda caso, renovar: chamadas.append(caso) or {})
    session = db_session_factory()
    usuario = _superadmin(session)
    nulo = _execucao(session, escopo="caso", cliente_caso_id=None, disparado_por_id=usuario.id)
    inexistente = _execucao(session, escopo="caso", cliente_caso_id=9999, disparado_por_id=usuario.id)

    tasks.executar_reprocessamento(nulo)
    tasks.executar_reprocessamento(inexistente)

    assert chamadas == []
    for eid in (nulo, inexistente):
        execucao = _recarregar(db_session_factory, eid)
        assert execucao.status == "falhou" and execucao.erro == "caso excluído"


# --- achado 6: duas automáticas ---------------------------------------------

def test_segunda_automatica_nao_roda_de_novo(db_session_factory, monkeypatch, trava_reprocessamento):
    chamadas = []
    _registrar(monkeypatch, lambda caso, renovar: chamadas.append(1) or {})
    session = db_session_factory()
    e1 = _execucao(session)
    e2 = _execucao(session)  # boot concorrente de dois workers

    tasks.executar_reprocessamento(e1)
    resultado = tasks.executar_reprocessamento(e2)

    assert chamadas == [1]
    assert resultado["status"] == "falhou"
    execucao = _recarregar(db_session_factory, e2)
    assert execucao.status == "falhou" and execucao.erro == "já concluído por outra execução"
    assert trava_reprocessamento.dono is None


def test_manual_repetida_roda_mesmo_com_concluida(db_session_factory, monkeypatch):
    chamadas = []
    _registrar(monkeypatch, lambda caso, renovar: chamadas.append(1) or {})
    session = db_session_factory()
    usuario = _superadmin(session)
    _execucao(session, status="concluido")
    manual = _execucao(session, disparado_por_id=usuario.id)

    tasks.executar_reprocessamento(manual)

    assert chamadas == [1]


# --- achado 7: contagem de casos ---------------------------------------------

def test_resumo_traz_contagem_de_casos_recalculados(db_session_factory, monkeypatch):
    monkeypatch.setattr(
        script, "reprocessar_campos_auditoria",
        lambda caso, recalcular, ao_progredir: {
            "processadas": 3, "problemas": [], "eventos_atualizados": 0, "eventos_duplicados": [],
            "eventos_documento_atualizados": 0, "cancelamentos_retroativos": 0, "casos_recalculados": [4, 7],
        },
    )
    resumo = REPROCESSAMENTOS["2026-10-campos-auditoria"].executar(None, lambda: None)
    assert resumo["casos_recalculados"] == 2

    monkeypatch.setattr(tasks, "REPROCESSAMENTOS", {NOME: Reprocessamento(descricao="x", executar=lambda c, r: resumo)})
    eid = _execucao(db_session_factory())
    tasks.executar_reprocessamento(eid)
    execucao = _recarregar(db_session_factory, eid)
    assert json.loads(execucao.resultado)["casos_recalculados"] == 2
    log = db_session_factory().query(LogAuditoria).filter_by(acao="reprocessamento_concluido").one()
    assert "2 caso(s)" in log.resultado_resumo


# --- achado 8: "Sistema (deploy)" por usuario_id ------------------------------

def test_sistema_e_decidido_por_usuario_id_nulo(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = Usuario(
        nome="", email="a@x.com", hashed_password="x", role=RoleUsuario.ADMINISTRADOR,
        status_cadastro=StatusCadastro.APROVADO, is_active=True,
    )
    session.add(admin)
    session.commit()
    session.add(LogAuditoria(usuario_id=admin.id, acao="login", criado_em=datetime(2026, 10, 22, 9)))
    session.add(LogAuditoria(usuario_id=None, acao="reprocessamento_iniciado", criado_em=datetime(2026, 10, 22, 10)))
    session.commit()
    logar_usuario(admin)

    itens = client.get("/api/logs-auditoria").json()["itens"]

    por_acao = {i["acao"]: i["usuario_nome"] for i in itens}
    assert por_acao["reprocessamento_iniciado"] == "Sistema (deploy)"
    assert por_acao["login"] == ""  # nome vazio de usuário real não vira "Sistema"


# --- achado 9: ao_progredir antes do commit -----------------------------------

def test_ao_progredir_roda_antes_do_commit_do_lote(db_session_factory, tmp_path, monkeypatch):
    pasta = tmp_path / "uploads"
    pasta.mkdir()
    monkeypatch.setattr("app.api.routes_upload.UPLOAD_DIR", pasta)
    monkeypatch.setattr(script, "_TAMANHO_LOTE_COMMIT", 1)
    session = db_session_factory()
    caso = ClienteCaso(nome_cliente="C")
    session.add(caso)
    session.commit()
    xml = pasta / "n.xml"
    shutil.copy(FIXTURE, xml)
    nota = Nota(
        chave_acesso="25240812345678000199550010000004561234567895", tipo=TipoNota.ENTRADA,
        cliente_caso_id=caso.id, arquivo_origem=str(xml),
    )
    session.add(nota)
    session.flush()
    session.add(ItemNota(nota_id=nota.id, numero_item=1, descricao_original="X", unidade="CX"))
    session.commit()
    nota_id = nota.id
    session.close()

    def perdeu():
        raise RuntimeError("trava perdida")

    with pytest.raises(RuntimeError):
        script.reprocessar_campos_auditoria(ao_progredir=perdeu)

    assert db_session_factory().get(Nota, nota_id).tp_nf is None  # nada foi gravado


def test_ao_progredir_e_chamado_antes_das_fases_de_eventos(db_session_factory):
    chamadas = []
    script.reprocessar_campos_auditoria(recalcular=False, ao_progredir=lambda: chamadas.append(1))
    assert len(chamadas) == 2  # antes do commit dos eventos e do dos cancelamentos


def test_main_do_cli_continua_funcionando(db_session_factory, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["reprocessar_campos_auditoria", "--sem-recalcular"])
    script.main()
    assert "0 nota(s) atualizada(s)." in capsys.readouterr().out


# --- achado 10: engine do worker -----------------------------------------------

def test_worker_ready_descarta_o_pool_do_mainprocess(monkeypatch):
    from app.core import database
    from app.workers import celery_app as modulo

    monkeypatch.setattr(tasks, "agendar_reprocessamentos_pendentes", lambda: {})
    chamadas = []
    monkeypatch.setattr(database.engine, "dispose", lambda close=True: chamadas.append(close))

    modulo._agendar_reprocessamentos_ao_subir()

    assert chamadas == [True]


def test_processo_filho_do_pool_esquece_as_conexoes_herdadas(monkeypatch):
    from app.core import database
    from app.workers import celery_app as modulo

    chamadas = []
    monkeypatch.setattr(database.engine, "dispose", lambda close=True: chamadas.append(close))

    modulo._descartar_conexoes_herdadas()

    assert chamadas == [False]
