import json
from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import event

from app.models.models import (
    ItemNota,
    LogAuditoria,
    Nota,
    ProdutoCanonico,
    SituacaoNota,
    StatusRevisao,
    SugestaoNormalizacao,
)
from app.workers import tasks
from tests.test_normalizacao_lotes import _sugestao_nova
from tests.test_normalizacao_por_caso import _criar_caso, _criar_item_pendente
from tests.test_routes_produtos_revisao import _criar_usuario


def _montar(db_session_factory, descricoes):
    with db_session_factory() as db:
        caso = _criar_caso(db, "Cliente sintético")
        itens = [
            _criar_item_pendente(db, caso.id, str(i + 1).rjust(44, "0"), descricao)
            for i, descricao in enumerate(descricoes)
        ]
        canonico = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Escolha humana")
        db.add(canonico)
        db.commit()
        return caso.id, [item.id for item in itens], canonico.id


def _resolver(db_session_factory, item_id, canonico_id, motivo, client=None):
    if motivo == "patch":
        resposta = client.patch(
            f"/api/produtos/itens/{item_id}", json={"produto_canonico_id": canonico_id},
        )
        assert resposta.status_code == 200
        return
    with db_session_factory() as db:
        if motivo == "cancelamento":
            item = db.get(ItemNota, item_id)
            db.get(Nota, item.nota_id).situacao = SituacaoNota.CANCELADA
        else:
            assert motivo == "sugestao"
            db.add(SugestaoNormalizacao(
                item_nota_id=item_id,
                produto_canonico_sugerido_id=canonico_id,
                confianca=Decimal("0.9"),
                status=StatusRevisao.REJEITADO,
            ))
        db.commit()


def _conferir_resolvidos_no_log(db_session_factory, esperado):
    with db_session_factory() as db:
        log = db.query(LogAuditoria).filter_by(acao="normalizacao_execucao").one()
        assert json.loads(log.resultado_resumo)["itens_ja_resolvidos"] == esperado


@pytest.mark.parametrize("status", list(StatusRevisao))
def test_filtro_preserva_regra_de_pendencia_e_isolamento_por_caso(db_session_factory, status):
    caso_id, ids, canonico_id = _montar(db_session_factory, ["LIVRE", "VINCULADO", "CANCELADO", "SUGERIDO"])
    with db_session_factory() as db:
        outro_caso = _criar_caso(db, "Outro cliente sintético")
        _criar_item_pendente(db, outro_caso.id, "9" * 44, "OUTRO CASO")
        db.get(ItemNota, ids[1]).produto_canonico_id = canonico_id
        cancelado = db.get(ItemNota, ids[2])
        db.get(Nota, cancelado.nota_id).situacao = SituacaoNota.CANCELADA
        db.add(SugestaoNormalizacao(
            item_nota_id=ids[3], produto_canonico_sugerido_id=canonico_id,
            confianca=Decimal("0.9"), status=status,
        ))
        db.commit()
        pendentes = tasks.filtrar_pendentes(db.query(ItemNota), caso_id).all()
        assert [item.id for item in pendentes] == [ids[0]]


@pytest.mark.parametrize("motivo", ["patch", "cancelamento", "sugestao"])
def test_item_resolvido_apos_consulta_inicial_sai_antes_da_ia(
    client, db_session_factory, logar_usuario, motivo,
):
    caso_id, (item_id,), canonico_id = _montar(db_session_factory, ["ITEM A"])
    with db_session_factory() as db:
        logar_usuario(_criar_usuario(db))
    processar = tasks._processar_lote_normalizacao

    def resolver_e_processar(db, *args, **kwargs):
        assert not db.new and not db.dirty and not db.deleted
        _resolver(db_session_factory, item_id, canonico_id, motivo, client)
        return processar(db, *args, **kwargs)

    with patch.object(tasks, "_processar_lote_normalizacao", side_effect=resolver_e_processar):
        with patch.object(tasks, "sugerir_normalizacao") as sugerir:
            resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert resultado["status"] == "ok"
    assert resultado["itens_ja_resolvidos"] == 1
    assert resultado["sugestoes_criadas"] == 0
    assert resultado["produtos_canonicos_criados"] == 0
    assert resultado["itens_sem_resposta"] == 0
    sugerir.assert_not_called()
    with db_session_factory() as db:
        assert db.query(SugestaoNormalizacao).count() == (1 if motivo == "sugestao" else 0)
        assert db.query(ProdutoCanonico).count() == 1
    _conferir_resolvidos_no_log(db_session_factory, 1)


def test_escrita_pendente_antes_da_releitura_falha_o_lote_em_vez_de_sumir(db_session_factory):
    caso_id, _, _ = _montar(db_session_factory, ["ITEM A"])
    processar = tasks._processar_lote_normalizacao

    def sujar_e_processar(db, *args, **kwargs):
        db.add(ProdutoCanonico(cliente_caso_id=caso_id, nome_canonico="Escrita pendente"))
        return processar(db, *args, **kwargs)

    with patch.object(tasks, "_processar_lote_normalizacao", side_effect=sujar_e_processar):
        with patch.object(tasks, "sugerir_normalizacao") as sugerir:
            resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert resultado["status"] == "falha_lote"
    sugerir.assert_not_called()
    with db_session_factory() as db:
        assert db.query(ProdutoCanonico).filter_by(nome_canonico="Escrita pendente").count() == 0


@pytest.mark.parametrize("motivo", ["patch", "cancelamento", "sugestao"])
@pytest.mark.parametrize("responder_chave_esvaziada", [False, True])
def test_releituras_somam_resolvidos_e_preservam_indices_da_resposta(
    client, db_session_factory, logar_usuario, motivo, responder_chave_esvaziada,
):
    caso_id, ids, canonico_id = _montar(db_session_factory, ["ITEM A", "ITEM A", "ITEM B"])
    with db_session_factory() as db:
        logar_usuario(_criar_usuario(db))
    processar = tasks._processar_lote_normalizacao

    def resolver_e_processar(db, *args, **kwargs):
        _resolver(db_session_factory, ids[0], canonico_id, motivo, client)
        return processar(db, *args, **kwargs)

    def sugerir(itens, candidatos):
        assert [(item.indice, item.descricao) for item in itens] == [(0, "ITEM A"), (1, "ITEM B")]
        _resolver(db_session_factory, ids[1], canonico_id, motivo, client)
        respostas = _sugestao_nova("ITEM B", "Produto restante", indice=1)
        if responder_chave_esvaziada:
            respostas += _sugestao_nova("ITEM A", "Produto que não deve nascer", indice=0)
        return respostas

    with patch.object(tasks, "_processar_lote_normalizacao", side_effect=resolver_e_processar):
        with patch.object(tasks, "sugerir_normalizacao", side_effect=sugerir) as ia:
            resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert resultado["status"] == "ok"
    assert resultado["itens_ja_resolvidos"] == 2
    assert resultado["sugestoes_criadas"] == 1
    assert resultado["itens_sem_resposta"] == 0
    assert resultado["produtos_canonicos_criados"] == 1
    assert ia.call_count == 1
    with db_session_factory() as db:
        sugestoes = db.query(SugestaoNormalizacao).filter_by(status=StatusRevisao.PENDENTE).all()
        assert [s.item_nota_id for s in sugestoes] == [ids[2]]
        assert db.get(ProdutoCanonico, sugestoes[0].produto_canonico_sugerido_id).nome_canonico == "Produto restante"
        assert db.get(ItemNota, ids[2]).produto_canonico_id is None
        assert db.query(ProdutoCanonico).count() == 2
    _conferir_resolvidos_no_log(db_session_factory, 2)


def test_releitura_pos_ia_preserva_restante_da_mesma_chave(db_session_factory):
    caso_id, ids, canonico_id = _montar(db_session_factory, ["ITEM A", "ITEM A"])

    def sugerir(itens, candidatos):
        assert len(itens) == 1
        _resolver(db_session_factory, ids[0], canonico_id, "cancelamento")
        return _sugestao_nova("ITEM A", "Produto restante")

    with patch.object(tasks, "sugerir_normalizacao", side_effect=sugerir):
        resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert resultado["status"] == "ok"
    assert resultado["itens_ja_resolvidos"] == 1
    assert resultado["sugestoes_criadas"] == 1
    with db_session_factory() as db:
        assert db.query(SugestaoNormalizacao).one().item_nota_id == ids[1]
        assert db.get(ItemNota, ids[1]).produto_canonico_id is None


def test_rollbacks_antecedem_releituras_sem_escritas_pendentes(db_session_factory, monkeypatch):
    caso_id, _, _ = _montar(db_session_factory, ["ITEM A"])
    db = db_session_factory()
    db_log = db_session_factory()
    monkeypatch.setattr(tasks, "SessionLocal", MagicMock(side_effect=[db, db_log]))
    passos = []
    filtrar = tasks.filtrar_pendentes
    rollback = db.rollback
    consultas_iniciais = []
    engine = db_session_factory.kw["bind"]

    def registrar_sql(conn, cursor, statement, parameters, context, executemany):
        if "LEFT OUTER JOIN sugestoes_normalizacao" in statement and "notas.emitente_nome" in statement:
            consultas_iniciais.append(statement)

    def consultar(query, cliente_caso_id):
        passos.append("consulta")
        return filtrar(query, cliente_caso_id)

    def renovar_snapshot():
        assert not db.new and not db.dirty and not db.deleted
        passos.append("rollback")
        return rollback()

    def sugerir(itens, candidatos):
        passos.append("ia")
        return _sugestao_nova("ITEM A", "Produto restante")

    monkeypatch.setattr(tasks, "filtrar_pendentes", consultar)
    monkeypatch.setattr(tasks, "sugerir_normalizacao", sugerir)
    with patch.object(db, "rollback", side_effect=renovar_snapshot) as renovar:
        event.listen(engine, "before_cursor_execute", registrar_sql)
        try:
            resultado = tasks.normalizar_produtos_pendentes(caso_id)
        finally:
            event.remove(engine, "before_cursor_execute", registrar_sql)

    assert resultado["status"] == "ok"
    assert renovar.call_count == 2
    assert passos == ["consulta", "rollback", "consulta", "ia", "rollback", "consulta"]
    assert len(consultas_iniciais) == 1
    assert "ORDER BY itens_nota.id" in consultas_iniciais[0]
    assert resultado["itens_ja_resolvidos"] == 0


def test_retentativa_de_commit_efetivado_nao_duplica_e_conta_resolvidos(
    db_session_factory, monkeypatch,
):
    caso_id, ids, _ = _montar(db_session_factory, ["ITEM A"])
    db = db_session_factory()
    db_log = db_session_factory()
    monkeypatch.setattr(tasks, "SessionLocal", MagicMock(side_effect=[db, db_log]))
    commit = db.commit
    falhou = False

    def commit_ambiguo():
        nonlocal falhou
        salvando_sugestoes = any(isinstance(objeto, SugestaoNormalizacao) for objeto in db.new)
        commit()
        if salvando_sugestoes and not falhou:
            falhou = True
            raise RuntimeError("Conexão perdida depois de efetivar o commit")

    monkeypatch.setattr(db, "commit", commit_ambiguo)
    with patch.object(tasks, "sugerir_normalizacao", return_value=_sugestao_nova("ITEM A", "Produto restante")) as ia:
        resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert falhou
    assert resultado["status"] == "ok"
    assert resultado["itens_ja_resolvidos"] == 1
    assert resultado["sugestoes_criadas"] == 0
    assert ia.call_count == 1
    with db_session_factory() as conferir:
        assert conferir.query(SugestaoNormalizacao).one().item_nota_id == ids[0]
        assert conferir.query(ProdutoCanonico).count() == 2
    _conferir_resolvidos_no_log(db_session_factory, 1)


@pytest.mark.parametrize("falhar_ultimo", [False, True])
def test_contador_acumula_entre_lotes_no_resultado_e_log_sem_entrar_no_progresso(
    db_session_factory, monkeypatch, trava_normalizacao, falhar_ultimo,
):
    caso_id, ids, canonico_id = _montar(db_session_factory, ["ITEM A", "ITEM B", "ITEM C"])
    monkeypatch.setattr(tasks, "TAMANHO_LOTE_IA", 1)
    progresso = MagicMock()
    monkeypatch.setattr(tasks.normalizar_produtos_pendentes, "update_state", progresso)
    trava_normalizacao.adquirir(caso_id, "task-r2d")

    def sugerir(itens, candidatos):
        descricao = itens[0].descricao
        if descricao == "ITEM C":
            if falhar_ultimo:
                raise RuntimeError("Falha sintética da IA")
            return _sugestao_nova(descricao, "Produto restante")
        indice = 0 if descricao == "ITEM A" else 1
        _resolver(db_session_factory, ids[indice], canonico_id, "cancelamento")
        return []

    with patch.object(tasks, "sugerir_normalizacao", side_effect=sugerir):
        resultado = tasks.normalizar_produtos_pendentes.apply(args=[caso_id], task_id="task-r2d").get()

    assert resultado["status"] == ("falha_lote" if falhar_ultimo else "ok")
    assert resultado["itens_ja_resolvidos"] == 2
    assert resultado["itens_sem_resposta"] == 0
    assert resultado["sugestoes_criadas"] == (0 if falhar_ultimo else 1)
    metas = [chamada.kwargs["meta"] for chamada in progresso.call_args_list]
    assert metas
    assert all("itens_ja_resolvidos" not in meta for meta in metas)
    _conferir_resolvidos_no_log(db_session_factory, 2)
