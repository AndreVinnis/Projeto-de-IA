from fastapi_users.password import PasswordHelper

from app.api.routes_usuarios import (
    ALFABETO_SENHA_TEMPORARIA,
    TAMANHO_SENHA_TEMPORARIA,
    gerar_senha_temporaria,
)
from app.core.auth import pode_bloquear
from app.models.models import LogAuditoria, RoleUsuario, StatusCadastro, Usuario


def _criar_usuario(
    session,
    email="usuario@x.com",
    nome="Usuária Teste",
    role=RoleUsuario.COMUM,
    status_cadastro=StatusCadastro.APROVADO,
    is_active=True,
):
    usuario = Usuario(
        nome=nome,
        email=email,
        hashed_password="x",
        role=role,
        status_cadastro=status_cadastro,
        is_active=is_active,
    )
    session.add(usuario)
    session.commit()
    session.refresh(usuario)
    return usuario


def _criar_admin(session, email="admin@x.com", nome="Admin Teste"):
    return _criar_usuario(session, email=email, nome=nome, role=RoleUsuario.ADMINISTRADOR)


def _criar_superadmin(session, email="super@x.com", nome="Super Teste"):
    return _criar_usuario(session, email=email, nome=nome, role=RoleUsuario.SUPERADMINISTRADOR)


# --------------------------------------------------------------------------
# GET /api/usuarios
# --------------------------------------------------------------------------


def test_listar_usuarios_com_sucesso(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    _criar_usuario(session, email="comum1@x.com", nome="Comum Um")
    _criar_usuario(session, email="comum2@x.com", nome="Comum Dois", status_cadastro=StatusCadastro.PENDENTE)
    session.close()
    logar_usuario(admin)

    resp = client.get("/api/usuarios")

    assert resp.status_code == 200
    corpo = resp.json()
    assert corpo["total"] == 3
    assert len(corpo["itens"]) == 3


def test_listar_usuarios_filtra_por_role_e_status_e_busca(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    _criar_usuario(session, email="pendente@x.com", nome="Fulano Pendente", status_cadastro=StatusCadastro.PENDENTE)
    _criar_usuario(session, email="aprovado@x.com", nome="Beltrano Aprovado")
    session.close()
    logar_usuario(admin)

    resp_role = client.get("/api/usuarios", params={"role": "administrador"})
    assert resp_role.status_code == 200
    assert resp_role.json()["total"] == 1

    resp_status = client.get("/api/usuarios", params={"status_cadastro": "pendente"})
    assert resp_status.status_code == 200
    assert resp_status.json()["total"] == 1
    assert resp_status.json()["itens"][0]["email"] == "pendente@x.com"

    resp_busca = client.get("/api/usuarios", params={"busca": "beltrano"})
    assert resp_busca.status_code == 200
    assert resp_busca.json()["total"] == 1
    assert resp_busca.json()["itens"][0]["email"] == "aprovado@x.com"


def test_listar_usuarios_status_invalido_retorna_400(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    session.close()
    logar_usuario(admin)

    resp = client.get("/api/usuarios", params={"status_cadastro": "invalido"})
    assert resp.status_code == 400


def test_listar_usuarios_sem_ser_admin_retorna_403(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    comum = _criar_usuario(session)
    session.close()
    logar_usuario(comum)

    resp = client.get("/api/usuarios")
    assert resp.status_code == 403


def test_listar_usuarios_sem_autenticacao_retorna_401(client, db_session_factory):
    db_session_factory()
    resp = client.get("/api/usuarios")
    assert resp.status_code == 401


# --------------------------------------------------------------------------
# PATCH /api/usuarios/{id} (papel -- só superadministrador)
# --------------------------------------------------------------------------


def test_editar_usuario_troca_papel_com_log(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    alvo = _criar_usuario(session)
    session.close()
    logar_usuario(superadmin)

    resp = client.patch(f"/api/usuarios/{alvo.id}", json={"role": "administrador"})

    assert resp.status_code == 200
    corpo = resp.json()
    assert corpo["role"] == "administrador"

    session = db_session_factory()
    alvo_atualizado = session.get(Usuario, alvo.id)
    assert alvo_atualizado.role == RoleUsuario.ADMINISTRADOR
    log = session.query(LogAuditoria).filter_by(usuario_id=superadmin.id, acao="alteracao_papel_usuario").one()
    assert "papel" in log.resultado_resumo.lower()
    session.close()


def test_editar_usuario_promove_a_superadministrador(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    alvo = _criar_admin(session, email="outro-admin@x.com")
    session.close()
    logar_usuario(superadmin)

    resp = client.patch(f"/api/usuarios/{alvo.id}", json={"role": "superadministrador"})

    assert resp.status_code == 200
    assert resp.json()["role"] == "superadministrador"


def test_editar_usuario_papel_igual_nao_gera_log(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    alvo = _criar_usuario(session)
    session.close()
    logar_usuario(superadmin)

    resp = client.patch(f"/api/usuarios/{alvo.id}", json={"role": "comum"})

    assert resp.status_code == 200
    session = db_session_factory()
    assert session.query(LogAuditoria).count() == 0
    session.close()


def test_superadmin_nao_rebaixa_outro_superadmin(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    outro_superadmin = _criar_superadmin(session, email="super2@x.com")
    session.close()
    logar_usuario(superadmin)

    resp = client.patch(f"/api/usuarios/{outro_superadmin.id}", json={"role": "administrador"})

    assert resp.status_code == 403
    session = db_session_factory()
    assert session.get(Usuario, outro_superadmin.id).role == RoleUsuario.SUPERADMINISTRADOR
    session.close()


def test_editar_usuario_admin_nao_altera_papel_403(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    alvo = _criar_usuario(session)
    session.close()
    logar_usuario(admin)

    resp = client.patch(f"/api/usuarios/{alvo.id}", json={"role": "administrador"})
    assert resp.status_code == 403


def test_editar_usuario_papel_invalido_retorna_400(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    alvo = _criar_usuario(session)
    session.close()
    logar_usuario(superadmin)

    resp = client.patch(f"/api/usuarios/{alvo.id}", json={"role": "super-admin"})
    assert resp.status_code == 400


def test_editar_usuario_sem_role_retorna_422(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    alvo = _criar_usuario(session)
    session.close()
    logar_usuario(superadmin)

    # is_active saiu desta rota (bloqueio tem rota própria).
    resp = client.patch(f"/api/usuarios/{alvo.id}", json={"is_active": False})
    assert resp.status_code == 422


def test_editar_usuario_autoedicao_bloqueada(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    session.close()
    logar_usuario(superadmin)

    resp = client.patch(f"/api/usuarios/{superadmin.id}", json={"role": "comum"})
    assert resp.status_code == 400


def test_editar_usuario_inexistente_retorna_404(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    session.close()
    logar_usuario(superadmin)

    resp = client.patch("/api/usuarios/999999", json={"role": "comum"})
    assert resp.status_code == 404


def test_editar_usuario_sem_ser_admin_retorna_403(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    comum = _criar_usuario(session)
    alvo = _criar_usuario(session, email="outro@x.com")
    session.close()
    logar_usuario(comum)

    resp = client.patch(f"/api/usuarios/{alvo.id}", json={"role": "administrador"})
    assert resp.status_code == 403


# --------------------------------------------------------------------------
# Bloquear / desbloquear
# --------------------------------------------------------------------------


def test_admin_bloqueia_e_desbloqueia_comum_com_log(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    alvo = _criar_usuario(session)
    session.close()
    logar_usuario(admin)

    resp = client.post(f"/api/usuarios/{alvo.id}/bloquear")
    assert resp.status_code == 200
    assert resp.json()["is_active"] is False
    assert resp.json()["bloqueado"] is True

    resp = client.post(f"/api/usuarios/{alvo.id}/desbloquear")
    assert resp.status_code == 200
    assert resp.json()["is_active"] is True
    assert resp.json()["bloqueado"] is False

    session = db_session_factory()
    acoes = [log.acao for log in session.query(LogAuditoria).order_by(LogAuditoria.id).all()]
    assert acoes == ["bloqueio_usuario", "desbloqueio_usuario"]
    session.close()


def test_bloquear_ja_bloqueado_nao_gera_log(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    alvo = _criar_usuario(session, is_active=False)
    session.close()
    logar_usuario(admin)

    resp = client.post(f"/api/usuarios/{alvo.id}/bloquear")

    assert resp.status_code == 200
    session = db_session_factory()
    assert session.query(LogAuditoria).count() == 0
    session.close()


def test_admin_nao_bloqueia_admin_nem_superadmin(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    outro_admin = _criar_admin(session, email="admin2@x.com")
    superadmin = _criar_superadmin(session)
    session.close()
    logar_usuario(admin)

    assert client.post(f"/api/usuarios/{outro_admin.id}/bloquear").status_code == 403
    assert client.post(f"/api/usuarios/{superadmin.id}/bloquear").status_code == 403
    assert client.post(f"/api/usuarios/{outro_admin.id}/desbloquear").status_code == 403


def test_superadmin_bloqueia_admin_mas_nao_outro_superadmin(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    admin = _criar_admin(session)
    outro_superadmin = _criar_superadmin(session, email="super2@x.com")
    session.close()
    logar_usuario(superadmin)

    assert client.post(f"/api/usuarios/{admin.id}/bloquear").status_code == 200
    assert client.post(f"/api/usuarios/{outro_superadmin.id}/bloquear").status_code == 403
    assert client.post(f"/api/usuarios/{outro_superadmin.id}/desbloquear").status_code == 403


def test_bloquear_propria_conta_retorna_400(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    session.close()
    logar_usuario(superadmin)

    assert client.post(f"/api/usuarios/{superadmin.id}/bloquear").status_code == 400


def test_bloquear_cadastro_pendente_retorna_400(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    pendente = _criar_usuario(session, status_cadastro=StatusCadastro.PENDENTE, is_active=False)
    session.close()
    logar_usuario(admin)

    assert client.post(f"/api/usuarios/{pendente.id}/desbloquear").status_code == 400


def test_bloquear_inexistente_retorna_404(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    session.close()
    logar_usuario(admin)

    assert client.post("/api/usuarios/999999/bloquear").status_code == 404


def test_comum_nao_bloqueia_403(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    comum = _criar_usuario(session)
    alvo = _criar_usuario(session, email="outro@x.com")
    session.close()
    logar_usuario(comum)

    assert client.post(f"/api/usuarios/{alvo.id}/bloquear").status_code == 403


# --------------------------------------------------------------------------
# Redefinir senha (só superadministrador)
# --------------------------------------------------------------------------


def test_superadmin_redefine_senha_sem_vazar_no_log(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    alvo = _criar_admin(session)
    session.close()
    logar_usuario(superadmin)

    resp = client.post(f"/api/usuarios/{alvo.id}/redefinir-senha")

    assert resp.status_code == 200
    assert resp.headers["cache-control"] == "no-store"
    senha = resp.json()["senha_temporaria"]
    assert len(senha) == TAMANHO_SENHA_TEMPORARIA
    assert all(c in ALFABETO_SENHA_TEMPORARIA for c in senha)

    session = db_session_factory()
    alvo_atualizado = session.get(Usuario, alvo.id)
    valida, _ = PasswordHelper().verify_and_update(senha, alvo_atualizado.hashed_password)
    assert valida
    log = session.query(LogAuditoria).filter_by(acao="redefinicao_senha_usuario").one()
    assert log.usuario_id == superadmin.id
    assert senha not in (log.resultado_resumo or "")
    session.close()


def test_superadmin_nao_redefine_senha_de_outro_superadmin(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    outro_superadmin = _criar_superadmin(session, email="super2@x.com")
    hash_original = outro_superadmin.hashed_password
    session.close()
    logar_usuario(superadmin)

    resp = client.post(f"/api/usuarios/{outro_superadmin.id}/redefinir-senha")

    assert resp.status_code == 403
    session = db_session_factory()
    assert session.get(Usuario, outro_superadmin.id).hashed_password == hash_original
    assert session.query(LogAuditoria).count() == 0
    session.close()


def test_admin_nao_redefine_senha_403(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    alvo = _criar_usuario(session)
    session.close()
    logar_usuario(admin)

    assert client.post(f"/api/usuarios/{alvo.id}/redefinir-senha").status_code == 403


def test_redefinir_propria_senha_retorna_400(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    session.close()
    logar_usuario(superadmin)

    assert client.post(f"/api/usuarios/{superadmin.id}/redefinir-senha").status_code == 400


def test_redefinir_senha_inexistente_retorna_404(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    session.close()
    logar_usuario(superadmin)

    assert client.post("/api/usuarios/999999/redefinir-senha").status_code == 404


def test_gerar_senha_temporaria_tem_letra_e_digito():
    for _ in range(200):
        senha = gerar_senha_temporaria()
        assert len(senha) == TAMANHO_SENHA_TEMPORARIA
        assert any(c.isalpha() for c in senha)
        assert any(c.isdigit() for c in senha)
        assert not set(senha) & set("0Oo1lI")


# --------------------------------------------------------------------------
# Superadministrador herda os acessos do administrador
# --------------------------------------------------------------------------


def test_superadmin_acessa_rotas_de_admin(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    pendente = _criar_usuario(session, status_cadastro=StatusCadastro.PENDENTE, is_active=False)
    session.close()
    logar_usuario(superadmin)

    assert client.get("/api/usuarios").status_code == 200
    assert client.get("/api/logs-auditoria").status_code == 200
    resp = client.post(f"/api/usuarios/{pendente.id}/aprovar")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"


def test_pode_bloquear_matriz():
    comum = Usuario(role=RoleUsuario.COMUM)
    admin = Usuario(role=RoleUsuario.ADMINISTRADOR)
    superadmin = Usuario(role=RoleUsuario.SUPERADMINISTRADOR)

    assert pode_bloquear(admin, comum)
    assert not pode_bloquear(admin, admin)
    assert not pode_bloquear(admin, superadmin)
    assert pode_bloquear(superadmin, comum)
    assert pode_bloquear(superadmin, admin)
    assert not pode_bloquear(superadmin, superadmin)
    assert not pode_bloquear(comum, comum)


# --------------------------------------------------------------------------
# Aprovar / reprovar (unitário e em lote)
# --------------------------------------------------------------------------


def test_aprovar_usuario_pendente_com_sucesso(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    alvo = _criar_usuario(session, status_cadastro=StatusCadastro.PENDENTE, is_active=False)
    session.close()
    logar_usuario(admin)

    resp = client.post(f"/api/usuarios/{alvo.id}/aprovar")

    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "usuario_id": alvo.id}

    session = db_session_factory()
    alvo_atualizado = session.get(Usuario, alvo.id)
    assert alvo_atualizado.status_cadastro == StatusCadastro.APROVADO
    assert alvo_atualizado.is_active is True
    assert alvo_atualizado.aprovado_por_usuario_id == admin.id
    session.close()


def test_reprovar_usuario_pendente_com_sucesso(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    alvo = _criar_usuario(session, status_cadastro=StatusCadastro.PENDENTE, is_active=False)
    session.close()
    logar_usuario(admin)

    resp = client.post(f"/api/usuarios/{alvo.id}/reprovar")

    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "usuario_id": alvo.id}

    session = db_session_factory()
    alvo_atualizado = session.get(Usuario, alvo.id)
    assert alvo_atualizado.status_cadastro == StatusCadastro.REPROVADO
    assert alvo_atualizado.is_active is False
    session.close()


def test_aprovar_usuario_ja_processado_retorna_erro_no_corpo(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    alvo = _criar_usuario(session, status_cadastro=StatusCadastro.APROVADO)
    session.close()
    logar_usuario(admin)

    resp = client.post(f"/api/usuarios/{alvo.id}/aprovar")

    assert resp.status_code == 200
    corpo = resp.json()
    assert corpo["status"] == "erro"


def test_aprovar_usuario_inexistente_retorna_erro_no_corpo(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    session.close()
    logar_usuario(admin)

    resp = client.post("/api/usuarios/999999/aprovar")

    assert resp.status_code == 200
    corpo = resp.json()
    assert corpo["status"] == "erro"


def test_aprovar_usuario_sem_ser_admin_retorna_403(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    comum = _criar_usuario(session)
    alvo = _criar_usuario(session, email="outro@x.com", status_cadastro=StatusCadastro.PENDENTE)
    session.close()
    logar_usuario(comum)

    resp = client.post(f"/api/usuarios/{alvo.id}/aprovar")
    assert resp.status_code == 403


def test_aprovar_usuarios_lote_com_sucesso_parcial(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    pendente = _criar_usuario(session, email="pendente@x.com", status_cadastro=StatusCadastro.PENDENTE, is_active=False)
    ja_aprovado = _criar_usuario(session, email="ja@x.com", status_cadastro=StatusCadastro.APROVADO)
    session.close()
    logar_usuario(admin)

    resp = client.post("/api/usuarios/aprovar-lote", json={"ids": [pendente.id, ja_aprovado.id, 999999]})

    assert resp.status_code == 200
    resultados = resp.json()["resultados"]
    assert resultados[0]["status"] == "ok"
    assert resultados[1]["status"] == "erro"
    assert resultados[2]["status"] == "erro"


def test_reprovar_usuarios_lote_com_sucesso(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = _criar_admin(session)
    pendente_a = _criar_usuario(session, email="a@x.com", status_cadastro=StatusCadastro.PENDENTE, is_active=False)
    pendente_b = _criar_usuario(session, email="b@x.com", status_cadastro=StatusCadastro.PENDENTE, is_active=False)
    session.close()
    logar_usuario(admin)

    resp = client.post("/api/usuarios/reprovar-lote", json={"ids": [pendente_a.id, pendente_b.id]})

    assert resp.status_code == 200
    resultados = resp.json()["resultados"]
    assert all(r["status"] == "ok" for r in resultados)

    session = db_session_factory()
    assert session.get(Usuario, pendente_a.id).status_cadastro == StatusCadastro.REPROVADO
    assert session.get(Usuario, pendente_b.id).status_cadastro == StatusCadastro.REPROVADO
    session.close()


def test_editar_papel_de_cadastro_pendente_retorna_400(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    superadmin = _criar_superadmin(session)
    pendente = _criar_usuario(session, status_cadastro=StatusCadastro.PENDENTE, is_active=False)
    session.close()
    logar_usuario(superadmin)

    resp = client.patch(f"/api/usuarios/{pendente.id}", json={"role": "superadministrador"})
    assert resp.status_code == 400
