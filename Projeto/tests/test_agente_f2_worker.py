"""Triagem do agente ligada à normalização (R2-F2), sem chamar IA de verdade."""

import json
from dataclasses import replace
from decimal import Decimal

import pytest

from app.agente import atuadores, desempenho, ganchos
from app.core.config import settings
from app.models.models import (
    CicloAgente, ItemNota, RegraVocabulario, StatusRevisao, SugestaoNormalizacao,
)
from app.workers import tasks
from tests.test_consumo_normalizacao import apis_mockadas  # noqa: F401
from tests.test_triagem_adaptador import _base, _canonico, _item

NCM = "10063021"


def _cenario(fabrica, *pendentes, regra=True):
    """Um canônico com um vínculo humano, a regra T1 e os itens pendentes,
    cada um como (descrição, ncm)."""
    with fabrica() as db:
        d = _base(db)
        canonico = _canonico(db, d["a"], "Arroz Branco Tipo 1", None)
        _item(db, d["na"], "ARROZ BRANCO TIPO 1", ncm=NCM, canonico=canonico)
        regra_id = None
        if regra:
            linha = RegraVocabulario(
                cliente_caso_id=d["a"].id, termo_origem="T1", termo_destino="TIPO 1", status="ativa",
            )
            db.add(linha)
            db.flush()
            regra_id = linha.id
        ids = [_item(db, d["na"], descricao, ncm=ncm).id for descricao, ncm in pendentes]
        db.commit()
        return d["a"].id, canonico.id, regra_id, ids


def _sugestoes(fabrica):
    with fabrica() as db:
        return db.query(SugestaoNormalizacao).order_by(SugestaoNormalizacao.item_nota_id).all()


@pytest.fixture
def modo(monkeypatch):
    def _definir(valor):
        monkeypatch.setattr(settings, "agente_modo", valor)

    _definir("ativo")
    return _definir


def test_ativo_resolve_por_regra_sem_chamar_a_ia(
    apis_mockadas, db_session_factory, modo,  # noqa: F811
):
    claude, _ = apis_mockadas
    caso_id, canonico_id, regra_id, ids = _cenario(
        db_session_factory, ("ARROZ BRANCO TIPO 1", NCM), ("ARROZ BRANCO T1", NCM),
    )

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    claude.assert_not_called()
    assert (resultado["status"], resultado["total_lotes"], resultado["sugestoes_regra"]) == ("ok", 0, 2)
    exata, por_vocabulario = _sugestoes(db_session_factory)
    for sugestao in (exata, por_vocabulario):
        assert (sugestao.origem, sugestao.status, sugestao.produto_canonico_sugerido_id) == (
            "regra", StatusRevisao.PENDENTE, canonico_id,
        )
        assert sugestao.ciclo_id == resultado["ciclo_id"]
        assert sugestao.canonico_previsto_id is None
    assert (exata.confianca, exata.regras_aplicadas) == (Decimal("0.9900"), None)
    assert por_vocabulario.confianca == Decimal("0.9500")
    assert json.loads(por_vocabulario.regras_aplicadas) == [regra_id]
    assert por_vocabulario.motivo_triagem.startswith("Vocabulário: T1 → TIPO 1")
    with db_session_factory() as db:
        # a regra nunca grava o vínculo
        assert {i.produto_canonico_id for i in db.query(ItemNota).filter(ItemNota.id.in_(ids))} == {None}
        assert db.get(RegraVocabulario, regra_id).vezes_usada == 1
        ciclo = db.query(CicloAgente).one()
        assert (
            ciclo.chaves_pendentes, ciclo.resolvidas_sim_exato, ciclo.resolvidas_vocabulario,
            ciclo.sugestoes_regra, ciclo.enviadas_ia, ciclo.chamadas_ia,
        ) == (2, 1, 1, 2, 0, 0)


def test_chave_com_um_item_sem_regra_vai_para_a_ia_so_com_ele(
    apis_mockadas, db_session_factory, modo, monkeypatch,  # noqa: F811
):
    """Mesma descrição, NCM diferente: a decisão é por item."""
    claude, _ = apis_mockadas
    caso_id, _, _, (resolvido, outro) = _cenario(
        db_session_factory, ("ARROZ BRANCO TIPO 1", NCM), ("ARROZ BRANCO TIPO 1", "02031900"),
    )
    enviados = []
    sugerir = tasks.sugerir_normalizacao

    def _espiar(itens, *args, **kwargs):
        enviados.extend(itens)
        return sugerir(itens, *args, **kwargs)

    monkeypatch.setattr(tasks, "sugerir_normalizacao", _espiar)

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert claude.call_count == 1
    assert [i.ncm for i in enviados] == ["02031900"]  # o NCM do item que foi à IA
    origens = {s.item_nota_id: s.origem for s in _sugestoes(db_session_factory)}
    assert origens == {resolvido: "regra", outro: "ia"}
    assert (resultado["resolvidas_sim_exato"], resultado["enviadas_ia"]) == (0, 1)


def test_sombra_manda_tudo_a_ia_e_grava_a_previsao(
    apis_mockadas, db_session_factory, modo,  # noqa: F811
):
    modo("sombra")
    claude, _ = apis_mockadas
    caso_id, canonico_id, regra_id, _ = _cenario(db_session_factory, ("ARROZ BRANCO T1", NCM))

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert claude.call_count == 1
    (sugestao,) = _sugestoes(db_session_factory)
    assert (sugestao.origem, sugestao.classe_triagem, sugestao.canonico_previsto_id) == (
        "ia", "SIM", canonico_id,
    )
    assert json.loads(sugestao.regras_aplicadas) == [regra_id]
    assert (resultado["resolvidas_vocabulario"], resultado["sugestoes_regra"], resultado["enviadas_ia"]) == (1, 0, 1)
    with db_session_factory() as db:
        assert db.get(RegraVocabulario, regra_id).vezes_usada == 0


def test_desligado_nao_faz_triagem(apis_mockadas, db_session_factory, modo):  # noqa: F811
    modo("desligado")
    claude, _ = apis_mockadas
    caso_id, *_ = _cenario(db_session_factory, ("ARROZ BRANCO TIPO 1", NCM))

    tasks.normalizar_produtos_pendentes(caso_id)

    assert claude.call_count == 1
    (sugestao,) = _sugestoes(db_session_factory)
    assert (sugestao.origem, sugestao.classe_triagem, sugestao.ciclo_id) == ("ia", None, None)


def test_reexecucao_nao_duplica(apis_mockadas, db_session_factory, modo):  # noqa: F811
    caso_id, *_ = _cenario(db_session_factory, ("ARROZ BRANCO TIPO 1", NCM))

    tasks.normalizar_produtos_pendentes(caso_id)
    tasks.normalizar_produtos_pendentes(caso_id)

    assert len(_sugestoes(db_session_factory)) == 1


def test_item_vinculado_durante_a_triagem_e_ignorado(
    apis_mockadas, db_session_factory, modo, monkeypatch,  # noqa: F811
):
    claude, _ = apis_mockadas
    caso_id, canonico_id, _, (item_id,) = _cenario(db_session_factory, ("ARROZ BRANCO TIPO 1", NCM))
    avaliar = desempenho.avaliar

    def _vincular_no_meio(*args):
        decisoes = avaliar(*args)
        with db_session_factory() as db:
            db.get(ItemNota, item_id).produto_canonico_id = canonico_id
            db.commit()
        return decisoes

    monkeypatch.setattr(desempenho, "avaliar", _vincular_no_meio)

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert _sugestoes(db_session_factory) == []
    assert resultado["sugestoes_regra"] == 0
    claude.assert_not_called()


def test_falha_na_gravacao_manda_tudo_a_ia(
    apis_mockadas, db_session_factory, modo, monkeypatch,  # noqa: F811
):
    claude, _ = apis_mockadas
    caso_id, *_ = _cenario(db_session_factory, ("ARROZ BRANCO TIPO 1", NCM))
    executar = atuadores.executar

    def _grava_e_quebra(db, acoes):
        executar(db, acoes)
        db.flush()
        raise RuntimeError("falha no meio da gravação")

    monkeypatch.setattr(atuadores, "executar", _grava_e_quebra)

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert resultado["status"] == "ok"
    assert claude.call_count == 1
    assert [s.origem for s in _sugestoes(db_session_factory)] == ["ia"]


def test_trava_perdida_nao_grava_sugestao_da_regra(db_session_factory, modo):
    caso_id, _, _, ids = _cenario(db_session_factory, ("ARROZ BRANCO TIPO 1", NCM))

    def _perdida():
        raise tasks._TravaPerdida()

    with db_session_factory() as db, pytest.raises(tasks._TravaPerdida):
        ganchos.triar_pendentes(db, caso_id, None, {"k": ids}, {}, _perdida)

    assert _sugestoes(db_session_factory) == []


def test_erro_do_redis_na_conferencia_da_trava_nao_para_a_normalizacao(db_session_factory, modo):
    caso_id, _, _, ids = _cenario(db_session_factory, ("ARROZ BRANCO TIPO 1", NCM))

    def _redis_fora():
        raise ConnectionError("redis")

    with db_session_factory() as db:
        resultado = ganchos.triar_pendentes(db, caso_id, None, {"k": ids}, {}, _redis_fora)

    assert resultado.itens_por_chave == {"k": ids}
    assert resultado.contadores == {}
    assert _sugestoes(db_session_factory) == []


def test_canonico_apagado_durante_a_triagem_nao_derruba_os_outros(
    apis_mockadas, db_session_factory, modo, monkeypatch,  # noqa: F811
):
    claude, _ = apis_mockadas
    caso_id, canonico_id, _, (fica, sai) = _cenario(
        db_session_factory, ("ARROZ BRANCO TIPO 1", NCM), ("ARROZ BRANCO T1", NCM),
    )
    avaliar = desempenho.avaliar

    def _com_canonico_sumido(*args):
        decisoes = avaliar(*args)
        decisoes[sai] = replace(decisoes[sai], canonico_id=canonico_id + 999)
        return decisoes

    monkeypatch.setattr(desempenho, "avaliar", _com_canonico_sumido)

    tasks.normalizar_produtos_pendentes(caso_id)

    assert claude.call_count == 1
    origens = {s.item_nota_id: s.origem for s in _sugestoes(db_session_factory)}
    assert origens == {fica: "regra", sai: "ia"}
