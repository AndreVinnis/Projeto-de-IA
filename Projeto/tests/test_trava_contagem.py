"""Trava por caso do recálculo da contagem, a task recalcular_contagem_caso e
os pontos que a disparam."""

from decimal import Decimal
from unittest.mock import MagicMock

from app.core import trava_contagem
from app.models.models import (
    ContagemItem,
    RoleUsuario,
    StatusCadastro,
    StatusRevisao,
    SugestaoNormalizacao,
    Usuario,
)
from app.workers import tasks
from app.workers.tasks import aplicar_eventos_pendentes, recalcular_contagem_caso
from tests.test_contagem_motor import _canonico, _caso, _compra

# Guardadas na importação, antes de a fixture autouse trocar as funções do módulo
# pela trava falsa de dict.
_REAIS = {n: getattr(trava_contagem, n) for n in ("adquirir", "renovar", "liberar", "marcar_sujo", "consumir_sujo",
                                                 "registrar_falha", "limpar_falha", "ultima_falha")}


class RedisFalso:
    def __init__(self):
        self.dados = {}

    def set(self, chave, valor, nx=False, ex=None):
        if nx and chave in self.dados:
            return None
        self.dados[chave] = valor
        return True

    def get(self, chave):
        return self.dados.get(chave)

    def delete(self, chave):
        return 1 if self.dados.pop(chave, None) is not None else 0

    def eval(self, script, n, chave, dono, *args):
        if self.dados.get(chave) != dono:
            return 0
        if "'del'" in script:
            del self.dados[chave]
        return 1


def test_trava_real_adquirir_renovar_liberar_e_sujo(monkeypatch):
    redis_falso = RedisFalso()
    monkeypatch.setattr(trava_contagem, "_get_redis", lambda: redis_falso)
    assert _REAIS["adquirir"](7, "t1") is True
    assert _REAIS["adquirir"](7, "t2") is False
    assert _REAIS["renovar"](7, "t1") is True
    assert _REAIS["renovar"](7, "t2") is False
    _REAIS["liberar"](7, "t2")  # não é o dono: não solta
    assert _REAIS["adquirir"](7, "t3") is False
    _REAIS["liberar"](7, "t1")
    assert _REAIS["adquirir"](7, "t3") is True

    assert _REAIS["consumir_sujo"](7) is False
    _REAIS["marcar_sujo"](7)
    assert _REAIS["consumir_sujo"](7) is True
    assert _REAIS["consumir_sujo"](7) is False  # consumida uma vez só


def test_falha_registrada_lida_e_limpa_no_redis(monkeypatch):
    redis_falso = RedisFalso()
    monkeypatch.setattr(trava_contagem, "_get_redis", lambda: redis_falso)
    assert _REAIS["ultima_falha"](7) is None
    _REAIS["registrar_falha"](7, "RuntimeError: banco fora")
    falha = _REAIS["ultima_falha"](7)
    assert falha["texto"] == "RuntimeError: banco fora" and falha["em"]
    assert "contagem:falha:7" in redis_falso.dados
    _REAIS["limpar_falha"](7)
    assert _REAIS["ultima_falha"](7) is None


def test_falha_e_fail_open_com_redis_fora_do_ar(monkeypatch):
    def quebrado():
        raise ConnectionError("sem redis")

    monkeypatch.setattr(trava_contagem, "_get_redis", quebrado)
    _REAIS["registrar_falha"](7, "x")  # não levanta
    _REAIS["limpar_falha"](7)
    assert _REAIS["ultima_falha"](7) is None


def test_task_recalcula_e_libera_a_trava(db_session_factory, trava_contagem):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal("10"))])
    resultado = recalcular_contagem_caso(caso.id)
    assert resultado["status"] == "ok" and resultado["rodadas"] == 1 and resultado["entrou"] == 1
    assert s.query(ContagemItem).count() == 1
    assert trava_contagem.donos == {} and trava_contagem.sujos == set()


def test_trava_ocupada_marca_sujo_e_nao_calcula(db_session_factory, trava_contagem):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal("10"))])
    trava_contagem.donos[caso.id] = "outra-task"

    resultado = recalcular_contagem_caso(caso.id)

    assert resultado["status"] == "ja_em_andamento"
    assert caso.id in trava_contagem.sujos
    assert trava_contagem.donos[caso.id] == "outra-task"  # não soltou a trava alheia
    assert s.query(ContagemItem).count() == 0


def test_sujo_durante_o_calculo_recalcula_de_novo(db_session_factory, trava_contagem, monkeypatch):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal("10"))])
    chamadas = []
    original = tasks.recalcular_contagem

    def com_mudanca_no_meio(db, caso_id):
        chamadas.append(caso_id)
        if len(chamadas) == 1:
            # outro disparo chega enquanto este calcula: não consegue a trava
            assert recalcular_contagem_caso(caso_id)["status"] == "ja_em_andamento"
        return original(db, caso_id)

    monkeypatch.setattr(tasks, "recalcular_contagem", com_mudanca_no_meio)

    resultado = recalcular_contagem_caso(caso.id)

    assert chamadas == [caso.id, caso.id]
    assert resultado["status"] == "ok" and resultado["rodadas"] == 2
    assert trava_contagem.donos == {} and trava_contagem.sujos == set()


def test_limite_de_rodadas_reenfileira(db_session_factory, trava_contagem, monkeypatch):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal("10"))])
    original = tasks.recalcular_contagem

    def sempre_sujo(db, caso_id):
        trava_contagem.sujos.add(caso_id)
        return original(db, caso_id)

    monkeypatch.setattr(tasks, "recalcular_contagem", sempre_sujo)
    resultado = recalcular_contagem_caso(caso.id)

    assert resultado["rodadas"] == tasks.MAX_RODADAS_CONTAGEM
    tasks.recalcular_contagem_caso.delay.assert_called_once_with(caso.id)
    assert trava_contagem.donos == {}  # soltou antes de reenfileirar


def test_erro_no_calculo_solta_a_trava(db_session_factory, trava_contagem, monkeypatch):
    s = db_session_factory()
    caso = _caso(s)

    def explode(db, caso_id):
        raise RuntimeError("banco fora")

    monkeypatch.setattr(tasks, "recalcular_contagem", explode)
    resultado = recalcular_contagem_caso(caso.id)
    assert resultado["status"] == "erro_inesperado" and "banco fora" in resultado["motivo"]
    assert trava_contagem.donos == {}


def test_redis_fora_do_ar_nao_impede_o_calculo(db_session_factory, monkeypatch):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal("10"))])

    def quebrado(*args, **kwargs):
        raise ConnectionError("sem redis")

    monkeypatch.setattr("app.core.trava_contagem.adquirir", quebrado)
    resultado = recalcular_contagem_caso(caso.id)
    assert resultado["status"] == "ok" and s.query(ContagemItem).count() == 1


def test_varredura_de_eventos_enfileira_recalculo(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    aplicar_eventos_pendentes(caso.id)
    tasks.recalcular_contagem_caso.delay.assert_called_once_with(caso.id)


# ------------------------------------------------------- disparos em routes_produtos


def _revisor(session):
    u = Usuario(nome="R", email="r@x.com", hashed_password="x", role=RoleUsuario.COMUM,
                status_cadastro=StatusCadastro.APROVADO, is_active=True)
    session.add(u)
    session.commit()
    return u


def _sugestao(session, caso, numero):
    nota = _compra(session, caso, [dict(quantidade=Decimal("10"))], numero=numero)
    canonico = _canonico(session, caso, f"Produto {numero}")
    sugestao = SugestaoNormalizacao(
        item_nota_id=nota.itens_criados[0].id, produto_canonico_sugerido_id=canonico.id,
        confianca=Decimal("0.9"), status=StatusRevisao.PENDENTE,
    )
    session.add(sugestao)
    session.commit()
    return nota.itens_criados[0], canonico, sugestao


def test_confirmar_rejeitar_e_corrigir_disparam_recalculo(client, db_session_factory, logar_usuario):
    s = db_session_factory()
    logar_usuario(_revisor(s))
    caso = _caso(s)
    _, _, s1 = _sugestao(s, caso, "1")
    _, _, s2 = _sugestao(s, caso, "2")
    _, outro, s3 = _sugestao(s, caso, "3")
    delay = tasks.recalcular_contagem_caso.delay

    assert client.post(f"/api/produtos/sugestoes/{s1.id}/confirmar").status_code == 200
    assert delay.call_count == 1
    assert client.post(f"/api/produtos/sugestoes/{s2.id}/rejeitar").status_code == 200
    assert delay.call_count == 2
    assert client.post(f"/api/produtos/sugestoes/{s3.id}/corrigir", json={"produto_canonico_id": outro.id}).status_code == 200
    assert delay.call_count == 3
    assert {c.args for c in delay.call_args_list} == {(caso.id,)}


def test_revisao_em_lote_dispara_uma_vez_por_caso(client, db_session_factory, logar_usuario):
    s = db_session_factory()
    logar_usuario(_revisor(s))
    caso = _caso(s)
    ids = [_sugestao(s, caso, str(n))[2].id for n in range(3)]
    delay = tasks.recalcular_contagem_caso.delay

    assert client.post("/api/produtos/sugestoes/lote/confirmar", json={"ids": ids}).status_code == 200
    delay.assert_called_once_with(caso.id)
    delay.reset_mock()
    assert client.post("/api/produtos/sugestoes/lote/rejeitar", json={"ids": ids}).status_code == 200
    delay.assert_called_once_with(caso.id)


def test_patch_item_e_transferir_disparam_recalculo(client, db_session_factory, logar_usuario):
    s = db_session_factory()
    logar_usuario(_revisor(s))
    caso = _caso(s)
    item, canonico, _ = _sugestao(s, caso, "1")
    destino = _canonico(s, caso, "Destino")
    delay = tasks.recalcular_contagem_caso.delay

    assert client.patch(f"/api/produtos/itens/{item.id}", json={"produto_canonico_id": canonico.id}).status_code == 200
    delay.assert_called_once_with(caso.id)
    delay.reset_mock()
    r = client.post(f"/api/produtos/canonicos/{canonico.id}/transferir", json={"destino_id": destino.id})
    assert r.status_code == 200
    delay.assert_called_once_with(caso.id)


def test_broker_fora_do_ar_nao_derruba_a_revisao(client, db_session_factory, logar_usuario, monkeypatch):
    s = db_session_factory()
    logar_usuario(_revisor(s))
    caso = _caso(s)
    _, _, sug = _sugestao(s, caso, "1")
    monkeypatch.setattr(tasks.recalcular_contagem_caso, "delay", MagicMock(side_effect=ConnectionError("broker")))
    assert client.post(f"/api/produtos/sugestoes/{sug.id}/confirmar").json() == {"status": "ok", "sugestao_id": sug.id}


def test_trava_expirada_no_meio_do_calculo_e_readquirida_e_recalcula(
    db_session_factory, trava_contagem, monkeypatch
):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal("10"))])
    original = tasks.recalcular_contagem
    chamadas = []

    def expira_na_primeira(db, caso_id):
        chamadas.append(caso_id)
        if len(chamadas) == 1:
            del trava_contagem.donos[caso_id]  # TTL estourou, ninguém pegou
        return original(db, caso_id)

    monkeypatch.setattr(tasks, "recalcular_contagem", expira_na_primeira)
    resultado = recalcular_contagem_caso(caso.id)

    assert resultado["status"] == "ok"
    assert resultado["rodadas"] == 2  # readquirida: grava e pede uma rodada fresca
    assert s.query(ContagemItem).count() == 1
    assert trava_contagem.donos == {} and trava_contagem.sujos == set()


def test_trava_tomada_por_outra_execucao_descarta_marca_sujo_e_registra_falha(
    db_session_factory, trava_contagem, monkeypatch
):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal("10"))])
    original = tasks.recalcular_contagem

    def outra_assume(db, caso_id):
        resumo = original(db, caso_id)
        trava_contagem.donos[caso_id] = "outra-task"
        return resumo

    monkeypatch.setattr(tasks, "recalcular_contagem", outra_assume)
    resultado = recalcular_contagem_caso(caso.id)

    assert resultado["status"] == "trava_perdida"
    assert s.query(ContagemItem).count() == 0  # nada gravado por cima da outra execução
    assert caso.id in trava_contagem.sujos
    assert trava_contagem.falhas[caso.id] == "trava perdida para outra execução"
    assert trava_contagem.donos[caso.id] == "outra-task"  # não soltou a trava alheia


def test_dono_que_consumiu_sujo_e_nao_readquire_devolve_a_marca(
    db_session_factory, trava_contagem, monkeypatch
):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal("10"))])
    liberar_original = trava_contagem.liberar

    def liberar_e_outra_pega(caso_id, task_id):
        liberar_original(caso_id, task_id)
        trava_contagem.sujos.add(caso_id)  # mudança chega logo após soltar
        trava_contagem.donos[caso_id] = "outra-task"  # e outra execução pega a trava

    monkeypatch.setattr("app.core.trava_contagem.liberar", liberar_e_outra_pega)
    resultado = recalcular_contagem_caso(caso.id)

    assert resultado["status"] == "ok" and resultado["rodadas"] == 1
    assert caso.id in trava_contagem.sujos  # marca devolvida para a outra execução
