import json
from datetime import datetime

from app.models.models import (
    ClienteCaso,
    ExecucaoReprocessamento,
    RoleUsuario,
    StatusCadastro,
    Usuario,
)
from app.reprocessamento.registro import REPROCESSAMENTOS

NOME = next(iter(REPROCESSAMENTOS))


def _usuario(session, role, email, nome):
    usuario = Usuario(
        nome=nome, email=email, hashed_password="x", role=role,
        status_cadastro=StatusCadastro.APROVADO, is_active=True,
    )
    session.add(usuario)
    session.commit()
    session.refresh(usuario)
    return usuario


def _admin(session):
    return _usuario(session, RoleUsuario.ADMINISTRADOR, "admin@x.com", "Admin")


def _super(session):
    return _usuario(session, RoleUsuario.SUPERADMINISTRADOR, "super@x.com", "Super")


def _execucao(session, status="concluido", escopo="todos", caso_id=None, nome=NOME, **kwargs):
    execucao = ExecucaoReprocessamento(
        nome=nome, escopo=escopo, cliente_caso_id=caso_id, status=status,
        **{"iniciado_em": datetime(2026, 10, 22, 10, 0, 0), **kwargs},
    )
    session.add(execucao)
    session.commit()
    return execucao


def test_detalhe_para_admin_de_execucao_automatica(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    logar_usuario(_admin(session))
    execucao = _execucao(
        session, terminado_em=datetime(2026, 10, 22, 10, 1, 30),
        resultado=json.dumps({"notas_processadas": 5}),
    )

    corpo = client.get(f"/api/reprocessamentos/{execucao.id}").json()

    assert corpo["nome"] == NOME and corpo["descricao"] == REPROCESSAMENTOS[NOME].descricao
    assert corpo["disparado_por"] == "Sistema (deploy)"
    assert corpo["escopo"] == "todos" and corpo["cliente_caso_nome"] is None
    assert corpo["duracao_segundos"] == 90.0
    assert corpo["resultado"] == {"notas_processadas": 5}
    assert corpo["em_andamento"] is False and corpo["origem_id"] is None


def test_detalhe_mostra_disparador_caso_e_em_andamento(client, db_session_factory, logar_usuario, trava_reprocessamento):
    session = db_session_factory()
    admin = _admin(session)
    super_ = _super(session)
    caso = ClienteCaso(nome_cliente="Cliente X")
    session.add(caso)
    session.commit()
    logar_usuario(admin)
    execucao = _execucao(session, escopo="caso", caso_id=caso.id, disparado_por_id=super_.id)
    trava_reprocessamento.dono = "alguem"

    corpo = client.get(f"/api/reprocessamentos/{execucao.id}").json()

    assert corpo["disparado_por"] == "Super" and corpo["cliente_caso_nome"] == "Cliente X"
    assert corpo["em_andamento"] is True


def test_detalhe_em_andamento_por_execucao_na_fila(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    logar_usuario(_admin(session))
    # `na_fila` recente: uma antiga (mensagem perdida) seria recuperada como falha
    _execucao(session, status="na_fila", iniciado_em=datetime.utcnow())
    execucao = _execucao(session)

    assert client.get(f"/api/reprocessamentos/{execucao.id}").json()["em_andamento"] is True


def test_detalhe_404_e_403_para_usuario_comum(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    comum = _usuario(session, RoleUsuario.COMUM, "c@x.com", "Comum")
    admin = _admin(session)
    execucao = _execucao(session)

    logar_usuario(comum)
    assert client.get(f"/api/reprocessamentos/{execucao.id}").status_code == 403
    logar_usuario(admin)
    assert client.get("/api/reprocessamentos/9999").status_code == 404


def test_repetir_403_para_admin_comum(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    logar_usuario(_admin(session))
    execucao = _execucao(session)

    assert client.post(f"/api/reprocessamentos/{execucao.id}/repetir").status_code == 403
    assert session.query(ExecucaoReprocessamento).count() == 1


def test_repetir_202_com_mesmo_escopo_e_origem(client, db_session_factory, logar_usuario):
    from app.workers import tasks

    session = db_session_factory()
    super_ = _super(session)
    caso = ClienteCaso(nome_cliente="C")
    session.add(caso)
    session.commit()
    logar_usuario(super_)
    origem = _execucao(session, escopo="caso", caso_id=caso.id)

    resp = client.post(f"/api/reprocessamentos/{origem.id}/repetir")

    assert resp.status_code == 202
    nova = session.get(ExecucaoReprocessamento, resp.json()["execucao_id"])
    assert (nova.nome, nova.escopo, nova.cliente_caso_id) == (NOME, "caso", caso.id)
    assert nova.origem_id == origem.id and nova.disparado_por_id == super_.id
    assert nova.status == "na_fila"
    tasks.executar_reprocessamento.delay.assert_called_once_with(nova.id)


def test_repetir_409_com_trava_ocupada(client, db_session_factory, logar_usuario, trava_reprocessamento):
    session = db_session_factory()
    logar_usuario(_super(session))
    origem = _execucao(session)
    trava_reprocessamento.dono = "alguem"

    assert client.post(f"/api/reprocessamentos/{origem.id}/repetir").status_code == 409
    assert session.query(ExecucaoReprocessamento).count() == 1


def test_repetir_404(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    logar_usuario(_super(session))

    assert client.post("/api/reprocessamentos/9999/repetir").status_code == 404


def test_repetir_422_com_caso_excluido(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    logar_usuario(_super(session))
    origem = _execucao(session, escopo="caso", caso_id=None)  # caso excluído: SET NULL

    resp = client.post(f"/api/reprocessamentos/{origem.id}/repetir")

    assert resp.status_code == 422
    assert session.query(ExecucaoReprocessamento).count() == 1  # nunca vira "todos"


def test_repetir_422_com_nome_fora_do_registro(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    logar_usuario(_super(session))
    origem = _execucao(session, nome="removido-do-registro")

    assert client.post(f"/api/reprocessamentos/{origem.id}/repetir").status_code == 422
