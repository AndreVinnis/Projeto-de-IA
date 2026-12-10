from decimal import Decimal
from unittest.mock import call, patch

import pytest
from sqlalchemy import event

from app.api import routes_produtos
from app.models.models import ItemNota, LogAuditoria, Nota, StatusRevisao, SugestaoNormalizacao
from tests.test_routes_produtos_revisao import (
    _criar_canonico_no_caso,
    _criar_usuario,
    _montar_sugestao_pendente,
)


def _erro_vinculo(sugestao_id):
    return {
        "status": "erro",
        "sugestao_id": sugestao_id,
        "motivo": "o item já está vinculado a outro produto canônico; use Escolher produto para trocar",
    }


def _outra_sugestao(db, item_id, canonico_id):
    sugestao = SugestaoNormalizacao(
        item_nota_id=item_id,
        produto_canonico_sugerido_id=canonico_id,
        confianca=Decimal("0.9"),
        status=StatusRevisao.PENDENTE,
    )
    db.add(sugestao)
    db.commit()
    return sugestao


@pytest.mark.parametrize("origem", ["correcao_rejeitada", "patch"])
@pytest.mark.parametrize("em_lote", [False, True])
def test_confirmacao_preserva_vinculo_humano_e_pendente_sem_revisao(
    client, db_session_factory, logar_usuario, origem, em_lote,
):
    with db_session_factory() as db:
        usuario = _criar_usuario(db)
        sugestao, item = _montar_sugestao_pendente(db, "1" * 44)
        escolhido = _criar_canonico_no_caso(db, item, "Escolha humana")
        pendente = (
            _outra_sugestao(db, item.id, sugestao.produto_canonico_sugerido_id)
            if origem == "correcao_rejeitada" else sugestao
        )
    logar_usuario(usuario)

    if origem == "correcao_rejeitada":
        assert client.post(f"/api/produtos/sugestoes/{sugestao.id}/rejeitar").json()["status"] == "ok"
        resposta = client.post(
            f"/api/produtos/sugestoes/{sugestao.id}/corrigir",
            json={"produto_canonico_id": escolhido.id},
        )
        assert resposta.json()["status"] == "ok"
    else:
        resposta = client.patch(
            f"/api/produtos/itens/{item.id}", json={"produto_canonico_id": escolhido.id},
        )
    assert resposta.status_code == 200

    if em_lote:
        resposta = client.post("/api/produtos/sugestoes/lote/confirmar", json={"ids": [pendente.id]})
        assert resposta.json() == {"resultados": [_erro_vinculo(pendente.id)]}
    else:
        resposta = client.post(f"/api/produtos/sugestoes/{pendente.id}/confirmar")
        assert resposta.json() == _erro_vinculo(pendente.id)
    assert resposta.status_code == 200

    with db_session_factory() as db:
        atual = db.get(SugestaoNormalizacao, pendente.id)
        assert atual.status == StatusRevisao.PENDENTE
        assert atual.revisado_por_usuario_id is None
        assert atual.revisado_em is None
        assert atual.produto_canonico_sugerido_id == pendente.produto_canonico_sugerido_id
        assert db.get(ItemNota, item.id).produto_canonico_id == escolhido.id
        assert db.query(LogAuditoria).filter_by(acao="confirmacao_sugestao_normalizacao").count() == 0


def test_confirmacao_no_mesmo_canonico_nao_atualiza_item(
    client, db_session_factory, logar_usuario,
):
    with db_session_factory() as db:
        usuario = _criar_usuario(db)
        sugestao, item = _montar_sugestao_pendente(db, "1" * 44)
        item.produto_canonico_id = sugestao.produto_canonico_sugerido_id
        db.commit()
    logar_usuario(usuario)
    comandos = []
    engine = db_session_factory.kw["bind"]

    def registrar(conn, cursor, statement, parameters, context, executemany):
        comandos.append(statement.lower())

    event.listen(engine, "before_cursor_execute", registrar)
    try:
        resposta = client.post(f"/api/produtos/sugestoes/{sugestao.id}/confirmar")
    finally:
        event.remove(engine, "before_cursor_execute", registrar)

    assert resposta.json() == {"status": "ok", "sugestao_id": sugestao.id}
    assert any(comando.startswith("update sugestoes_normalizacao ") for comando in comandos)
    assert not any(comando.startswith("update itens_nota ") for comando in comandos)
    with db_session_factory() as db:
        assert db.get(SugestaoNormalizacao, sugestao.id).status == StatusRevisao.CONFIRMADO
        assert db.get(ItemNota, item.id).produto_canonico_id == sugestao.produto_canonico_sugerido_id


def test_lote_confirma_menor_id_do_item_e_preserva_pendente_conflitante(
    client, db_session_factory, logar_usuario,
):
    with db_session_factory() as db:
        usuario = _criar_usuario(db)
        primeira, item = _montar_sugestao_pendente(db, "1" * 44)
        outro = _criar_canonico_no_caso(db, item, "Outro produto")
        segunda = _outra_sugestao(db, item.id, outro.id)
        livre, item_livre = _montar_sugestao_pendente(db, "2" * 44)
    logar_usuario(usuario)

    resposta = client.post(
        "/api/produtos/sugestoes/lote/confirmar", json={"ids": [livre.id, segunda.id, primeira.id]},
    )

    assert resposta.json() == {"resultados": [
        {"status": "ok", "sugestao_id": primeira.id},
        _erro_vinculo(segunda.id),
        {"status": "ok", "sugestao_id": livre.id},
    ]}
    with db_session_factory() as db:
        assert db.get(ItemNota, item.id).produto_canonico_id == primeira.produto_canonico_sugerido_id
        assert db.get(ItemNota, item_livre.id).produto_canonico_id == livre.produto_canonico_sugerido_id
        assert db.get(SugestaoNormalizacao, primeira.id).status == StatusRevisao.CONFIRMADO
        bloqueada = db.get(SugestaoNormalizacao, segunda.id)
        assert bloqueada.status == StatusRevisao.PENDENTE
        assert bloqueada.revisado_em is None
        assert bloqueada.revisado_por_usuario_id is None
        assert db.query(LogAuditoria).filter_by(acao="confirmacao_sugestao_normalizacao").count() == 2


@pytest.mark.parametrize("acao", ["confirmar", "rejeitar"])
@pytest.mark.parametrize("ids", [list(range(201)), [1] * 201])
def test_lote_recusa_201_ids_antes_de_abrir_sessao(
    client, db_session_factory, logar_usuario, acao, ids,
):
    with db_session_factory() as db:
        usuario = _criar_usuario(db)
    logar_usuario(usuario)
    with patch.object(routes_produtos, "SessionLocal") as sessao:
        resposta = client.post(f"/api/produtos/sugestoes/lote/{acao}", json={"ids": ids})
    assert resposta.status_code == 422
    assert resposta.json() == {"detail": "No máximo 200 sugestões por lote."}
    sessao.assert_not_called()


@pytest.mark.parametrize("acao", ["confirmar", "rejeitar"])
def test_lote_aceita_exatamente_200_ids(client, db_session_factory, logar_usuario, acao):
    with db_session_factory() as db:
        usuario = _criar_usuario(db)
    logar_usuario(usuario)
    resposta = client.post(
        f"/api/produtos/sugestoes/lote/{acao}", json={"ids": list(range(9000, 9200))},
    )
    assert resposta.status_code == 200
    assert len(resposta.json()["resultados"]) == 200


def test_patch_trava_e_renova_o_item(client, db_session_factory, logar_usuario):
    with db_session_factory() as db:
        usuario = _criar_usuario(db)
        _, item = _montar_sugestao_pendente(db, "1" * 44)
        escolhido = _criar_canonico_no_caso(db, item, "Escolha humana")
    logar_usuario(usuario)
    sessao = db_session_factory()
    with patch.object(routes_produtos, "SessionLocal", return_value=sessao), \
            patch.object(sessao, "get", wraps=sessao.get) as obter:
        resposta = client.patch(
            f"/api/produtos/itens/{item.id}", json={"produto_canonico_id": escolhido.id},
        )
    assert resposta.status_code == 200
    assert obter.call_args_list[0] == call(
        ItemNota, item.id, with_for_update=True, populate_existing=True,
    )


def test_revisao_some_entre_as_leituras_devolve_nao_encontrada(db_session_factory):
    with db_session_factory() as db:
        usuario = _criar_usuario(db)
        sugestao, _ = _montar_sugestao_pendente(db, "1" * 44)
        obter_real = db.get

        def obter(modelo, ident, **kwargs):
            if kwargs.get("with_for_update") and modelo is SugestaoNormalizacao:
                return None  # apagada por outra transação (exclusão do caso)
            return obter_real(modelo, ident, **kwargs)

        with patch.object(db, "get", side_effect=obter):
            resultado = routes_produtos._revisar(db, sugestao.id, usuario.id, confirmado=True)
        assert resultado == {"status": "erro", "motivo": "sugestão não encontrada"}
        assert not db.new and not db.dirty and not db.deleted


@pytest.mark.parametrize("acao", ["confirmar", "rejeitar"])
def test_lote_deduplica_e_ordena_por_item_sugestao_e_inexistentes(
    client, db_session_factory, logar_usuario, acao,
):
    with db_session_factory() as db:
        usuario = _criar_usuario(db)
        primeira, item = _montar_sugestao_pendente(db, "1" * 44)
        outro_item, _ = _montar_sugestao_pendente(db, "2" * 44)
        mesmo_item = _outra_sugestao(db, item.id, primeira.produto_canonico_sugerido_id)
    logar_usuario(usuario)
    ids = [9002, outro_item.id, mesmo_item.id, 9001, primeira.id, outro_item.id, 9002]
    with patch.object(routes_produtos, "_revisar", wraps=routes_produtos._revisar) as revisar:
        resposta = client.post(f"/api/produtos/sugestoes/lote/{acao}", json={"ids": ids})

    assert [chamada.args[1] for chamada in revisar.call_args_list] == [
        primeira.id, mesmo_item.id, outro_item.id, 9002, 9001,
    ]
    assert resposta.json() == {"resultados": [
        {"status": "ok", "sugestao_id": primeira.id},
        {"status": "ok", "sugestao_id": mesmo_item.id},
        {"status": "ok", "sugestao_id": outro_item.id},
        {"status": "erro", "motivo": "sugestão não encontrada"},
        {"status": "erro", "motivo": "sugestão não encontrada"},
    ]}
    with db_session_factory() as db:
        assert db.query(LogAuditoria).count() == 3
        esperado = StatusRevisao.CONFIRMADO if acao == "confirmar" else StatusRevisao.REJEITADO
        assert {s.status for s in db.query(SugestaoNormalizacao)} == {esperado}


@pytest.mark.parametrize("alteracao", ["vinculo", "status", "sugerido"])
def test_revisao_renova_objetos_precarregados_antes_das_guardas(db_session_factory, alteracao):
    with db_session_factory() as db:
        usuario = _criar_usuario(db)
        sugestao, item = _montar_sugestao_pendente(db, "1" * 44)
        escolhido = _criar_canonico_no_caso(db, item, "Escolha humana")
        with db_session_factory() as concorrente:
            concorrente.query(ItemNota).filter_by(id=item.id).update(
                {"produto_canonico_id": escolhido.id}, synchronize_session=False,
            )
            if alteracao == "status":
                concorrente.query(SugestaoNormalizacao).filter_by(id=sugestao.id).update(
                    {"status": StatusRevisao.REJEITADO}, synchronize_session=False,
                )
            elif alteracao == "sugerido":
                concorrente.query(SugestaoNormalizacao).filter_by(id=sugestao.id).update(
                    {"produto_canonico_sugerido_id": escolhido.id}, synchronize_session=False,
                )
            concorrente.commit()
        assert item.produto_canonico_id is None
        assert sugestao.status == StatusRevisao.PENDENTE
        with patch.object(db, "get", wraps=db.get) as obter:
            resultado = routes_produtos._revisar(db, sugestao.id, usuario.id, confirmado=True)
        assert obter.call_args_list == [
            call(SugestaoNormalizacao, sugestao.id),
            call(ItemNota, item.id, with_for_update=True, populate_existing=True),
            call(SugestaoNormalizacao, sugestao.id, with_for_update=True, populate_existing=True),
        ]
        if alteracao == "sugerido":
            assert resultado == {"status": "ok", "sugestao_id": sugestao.id}
            assert sugestao.status == StatusRevisao.CONFIRMADO
        else:
            esperado = (
                {"status": "erro", "motivo": "sugestão não está pendente"}
                if alteracao == "status" else _erro_vinculo(sugestao.id)
            )
            assert resultado == esperado
            assert not db.new and not db.dirty and not db.deleted
        assert item.produto_canonico_id == escolhido.id


@pytest.mark.parametrize("acao", ["rejeitar", "corrigir"])
def test_escolha_explicita_e_rejeicao_permitidas_com_vinculo_divergente(
    client, db_session_factory, logar_usuario, acao,
):
    with db_session_factory() as db:
        usuario = _criar_usuario(db)
        sugestao, item = _montar_sugestao_pendente(db, "1" * 44)
        escolhido = _criar_canonico_no_caso(db, item, "Escolha anterior")
        item.produto_canonico_id = escolhido.id
        db.commit()
    logar_usuario(usuario)
    kwargs = {"json": {"produto_canonico_id": sugestao.produto_canonico_sugerido_id}} if acao == "corrigir" else {}
    resposta = client.post(f"/api/produtos/sugestoes/{sugestao.id}/{acao}", **kwargs)
    assert resposta.json() == {"status": "ok", "sugestao_id": sugestao.id}
    with db_session_factory() as db:
        esperado = sugestao.produto_canonico_sugerido_id if acao == "corrigir" else escolhido.id
        assert db.get(ItemNota, item.id).produto_canonico_id == esperado
        status = StatusRevisao.CONFIRMADO if acao == "corrigir" else StatusRevisao.REJEITADO
        assert db.get(SugestaoNormalizacao, sugestao.id).status == status


@pytest.mark.parametrize("status", list(StatusRevisao))
@pytest.mark.parametrize("vinculo", ["nenhum", "sugerido", "outro"])
def test_lista_sinaliza_somente_pendente_com_vinculo_divergente(
    client, db_session_factory, logar_usuario, status, vinculo,
):
    with db_session_factory() as db:
        usuario = _criar_usuario(db)
        sugestao, item = _montar_sugestao_pendente(db, "1" * 44)
        outro = _criar_canonico_no_caso(db, item, "Outro produto")
        caso_id = db.get(Nota, item.nota_id).cliente_caso_id
        sugestao.status = status
        item.produto_canonico_id = {
            "nenhum": None, "sugerido": sugestao.produto_canonico_sugerido_id, "outro": outro.id,
        }[vinculo]
        db.commit()
    logar_usuario(usuario)
    resposta = client.get(
        "/api/produtos/sugestoes", params={"cliente_caso_id": caso_id, "status": "todos"},
    )
    assert resposta.status_code == 200
    (linha,) = resposta.json()["itens"]
    assert linha["item_ja_vinculado"] is (status == StatusRevisao.PENDENTE and vinculo == "outro")
