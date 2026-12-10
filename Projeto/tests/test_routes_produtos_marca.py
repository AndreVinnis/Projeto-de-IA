"""Fase 4 (B5): `marca` opcional em POST/PATCH de canônicos e devolvida pelo GET."""

from app.models.models import ProdutoCanonico
from tests.test_routes_produtos_canonicos import _criar_caso, _criar_usuario


def _preparar(db_session_factory, logar_usuario):
    session = db_session_factory()
    usuario = _criar_usuario(session, "marca@x.com")
    caso = _criar_caso(session)
    caso_id = caso.id
    session.close()
    logar_usuario(usuario)
    return caso_id


def test_criar_canonico_com_marca_e_listar_devolve_marca(client, db_session_factory, logar_usuario):
    caso_id = _preparar(db_session_factory, logar_usuario)

    resp = client.post(
        "/api/produtos/canonicos",
        json={"cliente_caso_id": caso_id, "nome_canonico": "Linguiça Calabresa Nutribras", "marca": " Nutribras "},
    )
    assert resp.status_code == 200
    assert resp.json()["marca"] == "Nutribras"

    lista = client.get("/api/produtos/canonicos", params={"cliente_caso_id": caso_id}).json()
    assert [(c["nome_canonico"], c["marca"]) for c in lista["itens"]] == [("Linguiça Calabresa Nutribras", "Nutribras")]


def test_criar_canonico_sem_marca_continua_valido(client, db_session_factory, logar_usuario):
    caso_id = _preparar(db_session_factory, logar_usuario)
    resp = client.post(
        "/api/produtos/canonicos", json={"cliente_caso_id": caso_id, "nome_canonico": "Presunto"}
    )
    assert resp.status_code == 200
    assert resp.json()["marca"] is None
    lista = client.get("/api/produtos/canonicos", params={"cliente_caso_id": caso_id}).json()
    assert lista["itens"][0]["marca"] is None


def test_editar_marca_define_e_limpa(client, db_session_factory, logar_usuario):
    caso_id = _preparar(db_session_factory, logar_usuario)
    criado = client.post(
        "/api/produtos/canonicos", json={"cliente_caso_id": caso_id, "nome_canonico": "Presunto"}
    ).json()

    definido = client.patch(f"/api/produtos/canonicos/{criado['id']}", json={"marca": "Sadia"})
    assert definido.status_code == 200 and definido.json()["marca"] == "Sadia"

    # só marca no corpo não mexe em nome nem categoria
    assert definido.json()["nome_canonico"] == "Presunto"

    limpo = client.patch(f"/api/produtos/canonicos/{criado['id']}", json={"marca": ""})
    assert limpo.json()["marca"] is None
    session = db_session_factory()
    assert session.get(ProdutoCanonico, criado["id"]).marca is None


def test_marca_acima_de_80_caracteres_e_recusada(client, db_session_factory, logar_usuario):
    caso_id = _preparar(db_session_factory, logar_usuario)
    resp = client.post(
        "/api/produtos/canonicos",
        json={"cliente_caso_id": caso_id, "nome_canonico": "X", "marca": "M" * 81},
    )
    assert resp.status_code == 422
