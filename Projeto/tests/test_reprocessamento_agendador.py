from datetime import datetime

from app.models.models import ExecucaoReprocessamento, LogAuditoria
from app.reprocessamento.registro import Reprocessamento
from app.workers import tasks

NOME = "teste-agendador"


def _so_este_nome(monkeypatch):
    monkeypatch.setattr(
        tasks, "REPROCESSAMENTOS",
        {NOME: Reprocessamento(descricao="x", executar=lambda caso, renovar: {})},
    )


def _criar(session, status, escopo="todos", nome=NOME):
    execucao = ExecucaoReprocessamento(
        nome=nome, escopo=escopo, status=status, iniciado_em=datetime.utcnow(),
    )
    session.add(execucao)
    session.commit()
    return execucao.id


def test_pendente_e_enfileirado_uma_vez(db_session_factory, monkeypatch):
    _so_este_nome(monkeypatch)

    primeiro = tasks.agendar_reprocessamentos_pendentes()
    segundo = tasks.agendar_reprocessamentos_pendentes()  # outro boot, ainda na fila

    assert primeiro["agendadas"] == [NOME] and segundo["agendadas"] == []
    session = db_session_factory()
    execucoes = session.query(ExecucaoReprocessamento).all()
    assert len(execucoes) == 1
    assert (execucoes[0].escopo, execucoes[0].status, execucoes[0].disparado_por_id) == ("todos", "na_fila", None)
    tasks.executar_reprocessamento.delay.assert_called_once_with(execucoes[0].id)


def test_nome_ja_concluido_com_escopo_todos_nao_e_agendado(db_session_factory, monkeypatch):
    _so_este_nome(monkeypatch)
    _criar(db_session_factory(), "concluido")

    assert tasks.agendar_reprocessamentos_pendentes()["agendadas"] == []
    tasks.executar_reprocessamento.delay.assert_not_called()


def test_concluido_so_de_um_caso_continua_pendente(db_session_factory, monkeypatch):
    _so_este_nome(monkeypatch)
    _criar(db_session_factory(), "concluido", escopo="caso")

    assert tasks.agendar_reprocessamentos_pendentes()["agendadas"] == [NOME]


def test_falha_anterior_e_tentada_de_novo(db_session_factory, monkeypatch):
    _so_este_nome(monkeypatch)
    _criar(db_session_factory(), "falhou")

    assert tasks.agendar_reprocessamentos_pendentes()["agendadas"] == [NOME]


def test_em_andamento_orfao_vira_falhou_e_pendente_volta_a_ser_agendado(db_session_factory, monkeypatch):
    _so_este_nome(monkeypatch)
    orfa_id = _criar(db_session_factory(), "em_andamento")

    resumo = tasks.agendar_reprocessamentos_pendentes()

    assert resumo["orfas"] == 1 and resumo["agendadas"] == [NOME]
    session = db_session_factory()
    orfa = session.get(ExecucaoReprocessamento, orfa_id)
    assert orfa.status == "falhou" and orfa.erro == "interrompido: worker reiniciou"
    assert session.query(LogAuditoria).filter_by(reprocessamento_id=orfa_id).one().acao == "reprocessamento_falhou"


def test_em_andamento_com_trava_ocupada_nao_e_orfa(db_session_factory, monkeypatch, trava_reprocessamento):
    _so_este_nome(monkeypatch)
    execucao_id = _criar(db_session_factory(), "em_andamento")
    trava_reprocessamento.dono = "worker-vivo"

    resumo = tasks.agendar_reprocessamentos_pendentes()

    assert resumo == {"orfas": 0, "agendadas": []}
    assert db_session_factory().get(ExecucaoReprocessamento, execucao_id).status == "em_andamento"


def test_falha_ao_enfileirar_marca_falhou_e_nao_propaga(db_session_factory, monkeypatch):
    _so_este_nome(monkeypatch)

    def sem_broker(*_a, **_k):
        raise ConnectionError("broker fora")

    monkeypatch.setattr("app.workers.tasks.executar_reprocessamento.delay", sem_broker)

    assert tasks.agendar_reprocessamentos_pendentes()["agendadas"] == []
    assert db_session_factory().query(ExecucaoReprocessamento).one().status == "falhou"


def test_excecao_no_agendador_nao_propaga(monkeypatch):
    _so_este_nome(monkeypatch)

    def estoura():
        raise RuntimeError("Redis morreu")

    monkeypatch.setattr("app.core.trava_reprocessamento.em_andamento", estoura)

    assert tasks.agendar_reprocessamentos_pendentes() == {"orfas": 0, "agendadas": []}


def test_sinal_worker_ready_nunca_derruba_o_worker(monkeypatch):
    from app.workers import celery_app as modulo

    def estoura():
        raise RuntimeError("falha")

    monkeypatch.setattr("app.workers.tasks.agendar_reprocessamentos_pendentes", estoura)
    modulo._agendar_reprocessamentos_ao_subir()  # não levanta
