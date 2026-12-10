"""Filtro por nome antes da normalização: task e rotas."""
import json
from decimal import Decimal
from unittest.mock import patch

import pytest

from app.ai.normalizador_produtos import SugestaoIA
from app.core.config import settings
from app.models.models import (
    AprovacaoFiltroNormalizacao,
    ItemNota,
    LogAuditoria,
    Nota,
    SituacaoNota,
    SugestaoNormalizacao,
)
from app.workers import tasks
from app.workers.tasks import normalizar_produtos_pendentes
from tests.test_normalizacao_lotes import _usuario
from tests.test_normalizacao_por_caso import _criar_caso, _criar_item_pendente
from tests.test_routes_auditoria import _criar_admin, _criar_log


def _responder_tudo(itens, candidatos, **_):
    return [
        SugestaoIA(indice=item.indice, confianca=0.9, novo_produto_canonico={"nome_canonico": f"Produto {item.descricao}"})
        for item in itens
    ]


def _montar(db_session_factory, descricoes):
    with db_session_factory() as db:
        caso = _criar_caso(db, "Cliente filtro")
        ids = [
            _criar_item_pendente(db, caso.id, str(i + 1).rjust(44, "0"), descricao).id
            for i, descricao in enumerate(descricoes)
        ]
        return caso.id, ids


def _enviadas(mock_sugerir):
    return sorted(item.descricao for chamada in mock_sugerir.call_args_list for item in chamada.args[0])


DESCRICOES = [
    "PARAFUSO SEXTAVADO 10 MM",
    "PARAF SEXT ZINC 10MM",
    "Cabo flexivel 2.5 mm",
    "ARROZ TIPO 1 5KG",
    "FEIJAO CARIOCA 1KG",
]


@patch("app.workers.tasks.sugerir_normalizacao", side_effect=_responder_tudo)
def test_sem_nomes_comportamento_atual_sem_log_de_filtro(mock_sugerir, db_session_factory):
    caso_id, _ = _montar(db_session_factory, DESCRICOES)

    resultado = normalizar_produtos_pendentes(caso_id)

    assert resultado["status"] == "ok"
    assert _enviadas(mock_sugerir) == sorted(DESCRICOES)
    assert "itens_aprovados_filtro" not in resultado
    with db_session_factory() as db:
        assert db.query(LogAuditoria).filter_by(acao="normalizacao_filtro").count() == 0
        assert db.query(AprovacaoFiltroNormalizacao).count() == 0


@patch("app.workers.tasks.sugerir_normalizacao", side_effect=_responder_tudo)
def test_com_nomes_so_aprovados_vao_para_ia_e_reprovados_ficam_intocados(mock_sugerir, db_session_factory):
    caso_id, ids = _montar(db_session_factory, DESCRICOES)

    resultado = normalizar_produtos_pendentes(
        caso_id, nomes=["Parafuso Sextavado 10mm", "Cabo Flexível 2,5mm"], usuario_id=None
    )

    assert resultado["status"] == "ok"
    assert _enviadas(mock_sugerir) == sorted(DESCRICOES[:3])
    assert resultado["itens_aprovados_filtro"] == 3
    assert resultado["itens_retidos_filtro"] == 2
    assert resultado["descricoes_aprovadas_filtro"] == 3
    assert resultado["sugestoes_criadas"] == 3

    with db_session_factory() as db:
        for item_id in ids[3:]:
            item = db.get(ItemNota, item_id)
            assert item.produto_canonico_id is None
            assert item.ia_sem_sugestao_em is None and item.ia_sem_sugestao_motivo is None
            assert db.query(SugestaoNormalizacao).filter_by(item_nota_id=item_id).count() == 0
        # retidos continuam pendentes
        pendentes = {i.id for i in tasks.filtrar_pendentes(db.query(ItemNota), caso_id).all()}
        assert pendentes == set(ids[3:])

        # o log de consumo também leva os contadores
        consumo = json.loads(db.query(LogAuditoria).filter_by(acao="normalizacao_execucao").one().resultado_resumo)
        assert consumo["itens_aprovados_filtro"] == 3 and consumo["itens_retidos_filtro"] == 2


@patch("app.workers.tasks.sugerir_normalizacao", side_effect=_responder_tudo)
def test_auditoria_uma_linha_por_item_aprovado(mock_sugerir, db_session_factory):
    caso_id, ids = _montar(db_session_factory, DESCRICOES + ["parafuso sextavado 10mm"])
    with db_session_factory() as db:
        usuario = _criar_admin(db)
        usuario_id = usuario.id

    normalizar_produtos_pendentes(caso_id, nomes=["Parafuso Sextavado 10mm", "parafuso sextavado 10 MM"], usuario_id=usuario_id)

    with db_session_factory() as db:
        log = db.query(LogAuditoria).filter_by(acao="normalizacao_filtro").one()
        assert log.usuario_id == usuario_id
        resumo = json.loads(log.resultado_resumo)
        assert resumo["nomes"] == ["Parafuso Sextavado 10mm"]  # deduplicado
        assert resumo["limiar"] == settings.normalizacao_filtro_limiar
        assert resumo["versao_filtro"] == "1"
        assert resumo["cliente_caso_id"] == caso_id
        assert resumo["itens_pendentes"] == 6
        assert resumo["itens_aprovados_filtro"] == 3

        aprovacoes = db.query(AprovacaoFiltroNormalizacao).order_by(AprovacaoFiltroNormalizacao.item_nota_id).all()
        assert [a.item_nota_id for a in aprovacoes] == [ids[0], ids[1], ids[5]]
        # cada item com a própria descrição, mesmo quando a chave junta grafias
        assert [a.descricao_original for a in aprovacoes] == [
            "PARAFUSO SEXTAVADO 10 MM", "PARAF SEXT ZINC 10MM", "parafuso sextavado 10mm",
        ]
        assert all(a.log_auditoria_id == log.id and a.cliente_caso_id == caso_id for a in aprovacoes)
        assert all(a.termo_correspondente == "Parafuso Sextavado 10mm" for a in aprovacoes)
        assert all(Decimal(str(a.similaridade)) >= Decimal("0.65") for a in aprovacoes)


@patch("app.workers.tasks.sugerir_normalizacao", side_effect=_responder_tudo)
def test_nenhum_aprovado_nao_chama_ia_mas_registra_auditoria(mock_sugerir, db_session_factory):
    caso_id, ids = _montar(db_session_factory, DESCRICOES)

    resultado = normalizar_produtos_pendentes(caso_id, nomes=["Tubo PVC 100mm"])

    mock_sugerir.assert_not_called()
    assert resultado["status"] == "ok"
    assert resultado["sugestoes_criadas"] == 0
    assert resultado["itens_aprovados_filtro"] == 0
    assert resultado["itens_retidos_filtro"] == len(ids)
    with db_session_factory() as db:
        assert db.query(LogAuditoria).filter_by(acao="normalizacao_filtro").count() == 1
        assert db.query(AprovacaoFiltroNormalizacao).count() == 0


@patch("app.workers.tasks.sugerir_normalizacao", side_effect=_responder_tudo)
def test_falha_na_auditoria_impede_a_chamada_a_ia(mock_sugerir, db_session_factory):
    caso_id, _ = _montar(db_session_factory, DESCRICOES)

    with patch("app.workers.tasks.insert", side_effect=RuntimeError("banco fora")):
        resultado = normalizar_produtos_pendentes(caso_id, nomes=["Parafuso Sextavado 10mm"])

    mock_sugerir.assert_not_called()
    assert resultado["status"] == "falha_filtro"
    assert "itens_aprovados_filtro" not in resultado
    with db_session_factory() as db:
        assert db.query(LogAuditoria).filter_by(acao="normalizacao_filtro").count() == 0
        assert db.query(SugestaoNormalizacao).count() == 0


@patch("app.workers.tasks.sugerir_normalizacao", side_effect=_responder_tudo)
def test_lista_vazia_na_task_falha_em_vez_de_normalizar_tudo(mock_sugerir, db_session_factory):
    caso_id, _ = _montar(db_session_factory, DESCRICOES)

    resultado = normalizar_produtos_pendentes(caso_id, nomes=[])

    assert resultado["status"] == "falha_filtro"
    mock_sugerir.assert_not_called()


@patch("app.workers.tasks.sugerir_normalizacao", side_effect=_responder_tudo)
def test_trava_perdida_no_filtro_desfaz_auditoria_e_nao_chama_ia(mock_sugerir, db_session_factory):
    from app.core import trava_normalizacao

    caso_id, _ = _montar(db_session_factory, DESCRICOES)
    filtrar_original = tasks._filtrar_por_nome

    def filtrar_e_perder_a_trava(*args, **kwargs):
        retorno = filtrar_original(*args, **kwargs)
        trava_normalizacao.liberar(caso_id, "task-filtro")
        trava_normalizacao.adquirir(caso_id, "outra-task")
        return retorno

    with patch("app.workers.tasks._filtrar_por_nome", side_effect=filtrar_e_perder_a_trava):
        resultado = normalizar_produtos_pendentes.apply(
            args=[caso_id], kwargs={"nomes": ["Parafuso Sextavado 10mm"]}, task_id="task-filtro"
        ).get()

    assert resultado["status"] == "falha_lote"
    assert "itens_aprovados_filtro" not in resultado
    mock_sugerir.assert_not_called()
    with db_session_factory() as db:
        assert db.query(LogAuditoria).filter_by(acao="normalizacao_filtro").count() == 0
        assert db.query(AprovacaoFiltroNormalizacao).count() == 0


@patch("app.workers.tasks.sugerir_normalizacao", side_effect=_responder_tudo)
def test_limiar_vem_da_configuracao(mock_sugerir, db_session_factory, monkeypatch):
    caso_id, _ = _montar(db_session_factory, ["CABO FLEXIVEL 4MM", "CABO FLEXIVEL 2,5MM"])
    monkeypatch.setattr(settings, "normalizacao_filtro_limiar", 0.9)

    normalizar_produtos_pendentes(caso_id, nomes=["Cabo Flexível 2,5mm"])

    assert _enviadas(mock_sugerir) == ["CABO FLEXIVEL 2,5MM"]


@patch("app.workers.tasks.sugerir_normalizacao", side_effect=_responder_tudo)
def test_item_de_nota_cancelada_nem_entra_no_filtro(mock_sugerir, db_session_factory):
    caso_id, ids = _montar(db_session_factory, ["PARAFUSO SEXTAVADO 10MM", "PARAFUSO SEXTAVADO 10 MM"])
    with db_session_factory() as db:
        db.get(Nota, db.get(ItemNota, ids[1]).nota_id).situacao = SituacaoNota.CANCELADA
        db.commit()

    resultado = normalizar_produtos_pendentes(caso_id, nomes=["Parafuso Sextavado"])

    assert resultado["itens_aprovados_filtro"] == 1
    assert resultado["itens_retidos_filtro"] == 0


# ------------------------------------------------------------------- rotas


def test_rota_com_nomes_manda_kwargs_deduplicados(client, logar_usuario):
    logar_usuario(_usuario())
    with patch("app.api.routes_produtos.normalizar_produtos_pendentes") as mock_task:
        resposta = client.post(
            "/api/produtos/normalizar",
            json={"cliente_caso_id": 7, "nomes": ["Cabo 2,5mm", "CABO 2.5 MM", "Tubo PVC"]},
        )
    assert resposta.status_code == 200
    chamada = mock_task.apply_async.call_args.kwargs
    assert chamada["args"] == [7]
    assert chamada["kwargs"] == {"nomes": ["Cabo 2,5mm", "Tubo PVC"], "usuario_id": 1}


def test_rota_sem_nomes_nao_manda_kwargs(client, logar_usuario):
    logar_usuario(_usuario())
    with patch("app.api.routes_produtos.normalizar_produtos_pendentes") as mock_task:
        client.post("/api/produtos/normalizar", json={"cliente_caso_id": 7, "nomes": None})
    assert "kwargs" not in mock_task.apply_async.call_args.kwargs


@pytest.mark.parametrize(
    "corpo",
    [
        {"cliente_caso_id": 7, "nomes": []},
        {"cliente_caso_id": 7, "nomes": ["de"]},
        {"cliente_caso_id": 7, "nomes": ["x" * 201]},
        {"cliente_caso_id": 7, "nomes": [f"p{i}" for i in range(51)]},
        {"cliente_caso_id": 7, "nomes": ["Cabo"] * 201},
        {"cliente_caso_id": 7, "nomes": ["Cabo"], "repetir_sem_sugestao": True},
    ],
)
def test_rota_recusa_nomes_invalidos_sem_pegar_a_trava(client, logar_usuario, corpo):
    logar_usuario(_usuario())
    with patch("app.api.routes_produtos.normalizar_produtos_pendentes") as mock_task:
        resposta = client.post("/api/produtos/normalizar", json=corpo)
    assert resposta.status_code == 422
    mock_task.apply_async.assert_not_called()
    # a trava não ficou presa: um disparo válido logo depois passa
    with patch("app.api.routes_produtos.normalizar_produtos_pendentes"):
        assert client.post("/api/produtos/normalizar", json={"cliente_caso_id": 7}).status_code == 200


def test_rota_de_aprovacoes_do_log(client, db_session_factory, logar_usuario):
    from datetime import datetime

    with db_session_factory() as db:
        admin = _criar_admin(db)
        log = _criar_log(db, admin.id, "normalizacao_filtro", datetime(2026, 10, 31, 10, 0))
        outro = _criar_log(db, admin.id, "login", datetime(2026, 10, 31, 10, 0))
        for i in range(3):
            db.add(AprovacaoFiltroNormalizacao(
                log_auditoria_id=log.id, cliente_caso_id=None, item_nota_id=None,
                descricao_original=f"ITEM {i}", termo_correspondente="Item",
                similaridade=Decimal("0.9123"), criado_em=datetime(2026, 10, 31, 10, 0),
            ))
        db.commit()
        log_id, outro_id = log.id, outro.id
    logar_usuario(admin)

    resposta = client.get(f"/api/logs-auditoria/{log_id}/aprovacoes-filtro", params={"limit": 2})
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["total"] == 3
    assert [i["descricao_original"] for i in corpo["itens"]] == ["ITEM 0", "ITEM 1"]
    assert all(isinstance(i["id"], int) for i in corpo["itens"])
    assert corpo["itens"][0]["similaridade"] == "0.9123"
    assert corpo["itens"][0]["termo_correspondente"] == "Item"

    assert client.get(f"/api/logs-auditoria/{outro_id}/aprovacoes-filtro").status_code == 404
    assert client.get("/api/logs-auditoria/999999/aprovacoes-filtro").status_code == 404


def test_rota_de_aprovacoes_exige_admin(client, db_session_factory, logar_usuario):
    logar_usuario(_usuario())
    assert client.get("/api/logs-auditoria/1/aprovacoes-filtro").status_code == 403
