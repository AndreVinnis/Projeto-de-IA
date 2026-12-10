"""
PATCH /api/auth/users/me: trocar senha ou e-mail exige a senha atual
(app/core/auth.py::UserManager._exigir_senha_atual); trocar só o nome, não.
Usa os fixtures de banco async e de usuário de test_routes_auth_cookie.py.
"""
import pytest

from tests.test_routes_auth_cookie import (  # noqa: F401 (fixtures)
    async_db_session_factory,
    cliente_sem_cookies_residuais,
    usuario_ativo_factory,
)

SENHA = "SenhaForte123"


def _token(cliente, email, senha=SENHA):
    resposta = cliente.post("/api/auth/jwt/login", data={"username": email, "password": senha})
    assert resposta.status_code == 200, resposta.text
    return {"Authorization": f"Bearer {resposta.json()['access_token']}"}


@pytest.mark.anyio
async def test_troca_de_senha_sem_senha_atual_e_recusada(
    usuario_ativo_factory, cliente_sem_cookies_residuais
):
    await usuario_ativo_factory(email="gil@teste.local", senha=SENHA)
    cabecalho = _token(cliente_sem_cookies_residuais, "gil@teste.local")

    resposta = cliente_sem_cookies_residuais.patch(
        "/api/auth/users/me", json={"password": "NovaSenha456"}, headers=cabecalho
    )

    assert resposta.status_code == 400
    assert "senha atual" in resposta.json()["detail"].lower()
    # A senha antiga continua valendo.
    _token(cliente_sem_cookies_residuais, "gil@teste.local")


@pytest.mark.anyio
async def test_troca_de_senha_com_senha_atual_errada_e_recusada(
    usuario_ativo_factory, cliente_sem_cookies_residuais
):
    await usuario_ativo_factory(email="hilda@teste.local", senha=SENHA)
    cabecalho = _token(cliente_sem_cookies_residuais, "hilda@teste.local")

    resposta = cliente_sem_cookies_residuais.patch(
        "/api/auth/users/me",
        json={"password": "NovaSenha456", "senha_atual": "SenhaErrada000"},
        headers=cabecalho,
    )

    assert resposta.status_code == 400
    assert resposta.json()["detail"] == "Senha atual incorreta."
    _token(cliente_sem_cookies_residuais, "hilda@teste.local")


@pytest.mark.anyio
async def test_troca_de_senha_com_senha_atual_certa_funciona(
    usuario_ativo_factory, cliente_sem_cookies_residuais
):
    await usuario_ativo_factory(email="ivo@teste.local", senha=SENHA)
    cabecalho = _token(cliente_sem_cookies_residuais, "ivo@teste.local")

    resposta = cliente_sem_cookies_residuais.patch(
        "/api/auth/users/me",
        json={"password": "NovaSenha456", "senha_atual": SENHA},
        headers=cabecalho,
    )

    assert resposta.status_code == 200
    assert "senha_atual" not in resposta.json()
    _token(cliente_sem_cookies_residuais, "ivo@teste.local", "NovaSenha456")
    antiga = cliente_sem_cookies_residuais.post(
        "/api/auth/jwt/login", data={"username": "ivo@teste.local", "password": SENHA}
    )
    assert antiga.status_code == 400


@pytest.mark.anyio
async def test_troca_de_email_exige_senha_atual(usuario_ativo_factory, cliente_sem_cookies_residuais):
    await usuario_ativo_factory(email="joana@teste.local", senha=SENHA)
    cabecalho = _token(cliente_sem_cookies_residuais, "joana@teste.local")

    sem_senha = cliente_sem_cookies_residuais.patch(
        "/api/auth/users/me", json={"email": "invasor@teste.local"}, headers=cabecalho
    )
    assert sem_senha.status_code == 400

    com_senha = cliente_sem_cookies_residuais.patch(
        "/api/auth/users/me",
        json={"email": "joana.nova@teste.local", "senha_atual": SENHA},
        headers=cabecalho,
    )
    assert com_senha.status_code == 200
    assert com_senha.json()["email"] == "joana.nova@teste.local"


@pytest.mark.anyio
async def test_troca_so_de_nome_nao_exige_senha_atual(
    usuario_ativo_factory, cliente_sem_cookies_residuais
):
    await usuario_ativo_factory(email="kaio@teste.local", senha=SENHA)
    cabecalho = _token(cliente_sem_cookies_residuais, "kaio@teste.local")

    # O React manda o e-mail junto, sem mudança: não conta como troca.
    resposta = cliente_sem_cookies_residuais.patch(
        "/api/auth/users/me",
        json={"nome": "Kaio Editado", "email": "kaio@teste.local"},
        headers=cabecalho,
    )

    assert resposta.status_code == 200
    assert resposta.json()["nome"] == "Kaio Editado"


@pytest.mark.anyio
async def test_tentativas_de_senha_atual_tem_limite(
    usuario_ativo_factory, cliente_sem_cookies_residuais, monkeypatch
):
    monkeypatch.setattr("app.core.config.settings.limite_senha_atual_por_usuario", 2)
    await usuario_ativo_factory(email="lia@teste.local", senha=SENHA)
    cabecalho = _token(cliente_sem_cookies_residuais, "lia@teste.local")

    def tentar(senha):
        return cliente_sem_cookies_residuais.patch(
            "/api/auth/users/me",
            json={"password": "NovaSenha456", "senha_atual": senha},
            headers=cabecalho,
        )

    assert tentar("Errada00001").status_code == 400
    assert tentar("Errada00002").status_code == 400
    # Passou do teto: nem a senha certa entra até a janela zerar.
    assert tentar(SENHA).status_code == 429


def test_docs_e_openapi_desligados_por_default(client):
    for caminho in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(caminho).status_code == 404


@pytest.mark.anyio
async def test_rotas_de_superusuario_do_fastapi_users_nao_existem(
    usuario_ativo_factory, async_db_session_factory, cliente_sem_cookies_residuais
):
    # O admin do criar_admin tem is_superuser=True. Com PATCH /users/{id}
    # montado, ele trocaria a própria senha/e-mail sem a senha atual
    # (update com safe=False).
    usuario = await usuario_ativo_factory(email="mara@teste.local", senha=SENHA)
    async with async_db_session_factory() as sessao:
        usuario.is_superuser = True
        sessao.add(usuario)
        await sessao.commit()
    cabecalho = _token(cliente_sem_cookies_residuais, "mara@teste.local")
    caminho = f"/api/auth/users/{usuario.id}"

    patch = cliente_sem_cookies_residuais.patch(
        caminho, json={"password": "Tomada123456"}, headers=cabecalho
    )
    assert patch.status_code in (404, 405)
    assert cliente_sem_cookies_residuais.get(caminho, headers=cabecalho).status_code in (404, 405)
    assert cliente_sem_cookies_residuais.delete(caminho, headers=cabecalho).status_code in (404, 405)
    _token(cliente_sem_cookies_residuais, "mara@teste.local")

