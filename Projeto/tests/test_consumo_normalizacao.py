"""Medição das APIs e auditoria por execução, com dados e respostas sintéticos."""

import json
from contextvars import Context
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.ai import consumo, embeddings, normalizador_produtos
from app.models.models import LogAuditoria, SugestaoNormalizacao
from app.workers import tasks
from tests.test_normalizacao_por_caso import _criar_caso, _criar_item_pendente


def _resposta():
    return SimpleNamespace(
        usage=SimpleNamespace(
            input_tokens=11, output_tokens=7,
            cache_creation_input_tokens=3, cache_read_input_tokens=2,
        ),
        content=[SimpleNamespace(type="tool_use", input={"sugestoes": [{
            "indice": 0, "confianca": 0.9,
            "novo_produto_canonico": {"nome_canonico": "Produto teste"},
        }]})],
    )


@pytest.fixture
def apis_mockadas(monkeypatch):
    claude = MagicMock(side_effect=lambda *args, **kwargs: _resposta())
    gemini = MagicMock(side_effect=lambda *args, **kwargs: SimpleNamespace(
        embeddings=[SimpleNamespace(values=[0.1, 0.2, 0.3]) for _ in kwargs["contents"]],
    ))
    monkeypatch.setattr(normalizador_produtos, "_get_client", lambda: object())
    monkeypatch.setattr(normalizador_produtos, "_gerar_conteudo", claude)
    monkeypatch.setattr(embeddings, "_get_client", lambda: object())
    monkeypatch.setattr(embeddings, "_embed_lote", gemini)
    # Exercita a instrumentação real; o conftest substitui esta função na task.
    monkeypatch.setattr(tasks, "gerar_embeddings", embeddings.gerar_embeddings)
    return claude, gemini


@pytest.fixture
def medicao():
    token = consumo.iniciar()
    try:
        yield consumo.atual()
    finally:
        consumo.encerrar(token)


def _sugerir():
    return normalizador_produtos.sugerir_normalizacao(
        [normalizador_produtos.ItemParaNormalizar(indice=0, descricao="ITEM SINTETICO")], [],
    )


def _caso(db_session_factory, com_item=True):
    with db_session_factory() as db:
        caso = _criar_caso(db, "Cliente sintético")
        if com_item:
            _criar_item_pendente(db, caso.id, "1" * 44, "ITEM SINTETICO")
        return caso.id


def _conferir_log(db_session_factory, caso_id, resultado, task_id=None):
    with db_session_factory() as db:
        log = db.query(LogAuditoria).filter_by(acao="normalizacao_execucao").one()
        assert log.usuario_id is None
        resumo = json.loads(log.resultado_resumo)
    assert resumo == {
        "cliente_caso_id": caso_id, "task_id": task_id,
        **{campo: valor for campo, valor in resultado.items() if campo != "motivo"},
    }
    assert "ITEM SINTETICO" not in json.dumps(resumo)
    assert "Produto teste" not in json.dumps(resumo)


def test_contextos_independentes_e_restaura_contexto_anterior():
    assert consumo.atual() is None
    externo = consumo.iniciar()
    try:
        primeiro = consumo.atual()
        primeiro.tentativas_claude = 4
        assert Context().run(consumo.atual) is None
        interno = consumo.iniciar()
        try:
            assert consumo.atual().tentativas_claude == 0
            consumo.atual().tentativas_claude = 1
        finally:
            consumo.encerrar(interno)
        assert consumo.atual() is primeiro
        assert primeiro.tentativas_claude == 4
        copia = primeiro.para_dict()
        copia["tentativas_claude"] = 99
        assert primeiro.tentativas_claude == 4
    finally:
        consumo.encerrar(externo)
    assert consumo.atual() is None


def test_claude_soma_usage_de_todas_as_respostas(apis_mockadas, medicao):
    _sugerir()
    _sugerir()
    assert medicao.para_dict() == {
        "tentativas_claude": 2, "respostas_claude": 2,
        "descricoes_enviadas_ia": 2, "tentativas_embedding": 0,
        "chamadas_embedding_consulta": 0, "textos_embedding_consulta": 0,
        "chamadas_embedding_documento": 0, "textos_embedding_documento": 0,
        "tokens_entrada": 22, "tokens_saida": 14,
        "tokens_cache_criacao": 6, "tokens_cache_leitura": 4,
        "chamadas_embedding": 0, "textos_embedding": 0, "caracteres_embedding": 0,
    }


@pytest.mark.parametrize("usage", [
    None, SimpleNamespace(),
    SimpleNamespace(input_tokens=None, output_tokens=None,
                    cache_creation_input_tokens=None, cache_read_input_tokens=None),
    SimpleNamespace(input_tokens=5, output_tokens=4),
])
def test_usage_opcional(apis_mockadas, medicao, usage):
    claude, _ = apis_mockadas
    resposta = _resposta()
    resposta.usage = usage
    claude.side_effect = [resposta]
    _sugerir()
    assert medicao.tentativas_claude == medicao.respostas_claude == 1
    assert medicao.tokens_entrada == (getattr(usage, "input_tokens", 0) or 0)
    assert medicao.tokens_saida == (getattr(usage, "output_tokens", 0) or 0)
    assert medicao.tokens_cache_criacao == medicao.tokens_cache_leitura == 0


def test_resposta_sem_usage(apis_mockadas, medicao):
    claude, _ = apis_mockadas
    resposta = _resposta()
    del resposta.usage
    claude.side_effect = [resposta]
    _sugerir()
    assert medicao.respostas_claude == 1
    assert medicao.tokens_entrada == medicao.tokens_saida == 0


def test_resposta_invalida_tambem_consumiu_tokens(apis_mockadas, medicao):
    claude, _ = apis_mockadas
    resposta = _resposta()
    resposta.content = []
    resposta.stop_reason = "end_turn"
    claude.side_effect = [resposta]
    with pytest.raises(RuntimeError, match="sem bloco tool_use"):
        _sugerir()
    assert medicao.tentativas_claude == medicao.respostas_claude == 1
    assert medicao.tokens_entrada == 11


def test_embedding_de_250_textos_conta_tres_lotes(apis_mockadas, medicao):
    _, gemini = apis_mockadas
    textos = [f"Texto sintético {i}" for i in range(250)]
    assert len(embeddings.gerar_embeddings(textos)) == 250
    assert gemini.call_count == 3
    assert medicao.chamadas_embedding == 3
    assert medicao.textos_embedding == 250
    assert medicao.caracteres_embedding == sum(len(texto) for texto in textos)


def test_embedding_com_falha_preserva_apenas_lotes_bem_sucedidos(apis_mockadas, medicao):
    _, gemini = apis_mockadas
    gemini.side_effect = [
        SimpleNamespace(embeddings=[SimpleNamespace(values=[0.1]) for _ in range(100)]),
        RuntimeError("falha sintética"),
    ]
    with pytest.raises(RuntimeError, match="falha sintética"):
        embeddings.gerar_embeddings(["á"] * 250)
    assert medicao.chamadas_embedding == 1
    assert medicao.textos_embedding == medicao.caracteres_embedding == 100


def test_chamadas_fora_da_task_nao_abrem_medicao(apis_mockadas):
    assert consumo.atual() is None
    assert len(_sugerir()) == 1
    assert len(embeddings.gerar_embeddings(["Texto sintético"])) == 1
    assert consumo.atual() is None


def test_entradas_vazias_nao_contam(apis_mockadas, medicao):
    claude, gemini = apis_mockadas
    assert normalizador_produtos.sugerir_normalizacao([], []) == []
    assert embeddings.gerar_embeddings([]) == []
    assert medicao.para_dict() == consumo.ConsumoNormalizacao().para_dict()
    claude.assert_not_called()
    gemini.assert_not_called()


@pytest.mark.parametrize("cenario,status", [
    ("sucesso", "ok"), ("vazio", "ok"),
    ("falha_lote", "falha_lote"), ("erro_inesperado", "erro_inesperado"),
])
def test_um_log_por_execucao_em_cada_status(
    cenario, status, apis_mockadas, db_session_factory, monkeypatch,
):
    claude, _ = apis_mockadas
    caso_id = _caso(db_session_factory, com_item=cenario != "vazio")
    monkeypatch.setattr(tasks.time, "perf_counter", MagicMock(side_effect=[100.0, 102.5]))
    if cenario == "falha_lote":
        claude.side_effect = RuntimeError("ITEM SINTETICO")
    elif cenario == "erro_inesperado":
        monkeypatch.setattr(tasks, "atribuir_marcas", MagicMock(side_effect=RuntimeError("ITEM SINTETICO")))

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert resultado["status"] == status
    assert resultado["duracao_segundos"] == 2.5
    assert consumo.atual() is None
    esperado = consumo.ConsumoNormalizacao().para_dict()
    if cenario == "sucesso":
        esperado.update(tentativas_claude=1, respostas_claude=1, tokens_entrada=11,
                        tokens_saida=7, tokens_cache_criacao=3, tokens_cache_leitura=2,
                        chamadas_embedding=1, textos_embedding=1, descricoes_enviadas_ia=1,
                        chamadas_embedding_documento=1, textos_embedding_documento=1,
                        caracteres_embedding=len("Produto teste"))
    elif cenario == "falha_lote":
        esperado["tentativas_claude"] = tasks.TENTATIVAS_POR_LOTE
        esperado["descricoes_enviadas_ia"] = tasks.TENTATIVAS_POR_LOTE
    assert resultado["consumo"] == esperado
    _conferir_log(db_session_factory, caso_id, resultado)


class _Interrupcao(BaseException):
    pass


def test_interrupcao_por_base_exception_registra_log_com_status(
    apis_mockadas, db_session_factory, monkeypatch,
):
    caso_id = _caso(db_session_factory)
    monkeypatch.setattr(tasks, "atribuir_marcas", MagicMock(side_effect=_Interrupcao()))

    with pytest.raises(_Interrupcao):
        tasks.normalizar_produtos_pendentes(caso_id)

    assert consumo.atual() is None
    with db_session_factory() as db:
        log = db.query(LogAuditoria).filter_by(acao="normalizacao_execucao").one()
        resumo = json.loads(log.resultado_resumo)
    assert resumo["status"] == "interrompida"
    assert resumo["consumo"] == consumo.ConsumoNormalizacao().para_dict()


def test_retry_na_task_conta_duas_tentativas_e_uma_resposta(apis_mockadas, db_session_factory):
    claude, _ = apis_mockadas
    caso_id = _caso(db_session_factory)
    claude.side_effect = [RuntimeError("falha sintética"), _resposta()]
    resultado = tasks.normalizar_produtos_pendentes(caso_id)
    assert resultado["status"] == "ok"
    assert resultado["consumo"]["tentativas_claude"] == 2
    assert resultado["consumo"]["respostas_claude"] == 1
    assert resultado["consumo"]["tokens_entrada"] == 11
    _conferir_log(db_session_factory, caso_id, resultado)


@pytest.mark.parametrize("falhar_segundo", [False, True])
def test_consumo_acumula_entre_lotes_inclusive_quando_o_ultimo_falha(
    falhar_segundo, apis_mockadas, db_session_factory, monkeypatch,
):
    claude, _ = apis_mockadas
    caso_id = _caso(db_session_factory)
    with db_session_factory() as db:
        _criar_item_pendente(db, caso_id, "2" * 44, "OUTRO ITEM SINTETICO")
    monkeypatch.setattr(tasks, "TAMANHO_LOTE_IA", 1)
    if falhar_segundo:
        claude.side_effect = [_resposta()] + [RuntimeError("ITEM SINTETICO")] * tasks.TENTATIVAS_POR_LOTE

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    respostas = 1 if falhar_segundo else 2
    assert resultado["status"] == ("falha_lote" if falhar_segundo else "ok")
    assert resultado["sugestoes_criadas"] == respostas
    assert resultado["consumo"]["tentativas_claude"] == (1 + tasks.TENTATIVAS_POR_LOTE if falhar_segundo else 2)
    assert resultado["consumo"]["respostas_claude"] == respostas
    assert resultado["consumo"]["tokens_entrada"] == 11 * respostas
    assert resultado["consumo"]["tokens_saida"] == 7 * respostas
    assert resultado["consumo"]["tokens_cache_criacao"] == 3 * respostas
    assert resultado["consumo"]["tokens_cache_leitura"] == 2 * respostas
    assert resultado["consumo"]["chamadas_embedding"] == 1
    _conferir_log(db_session_factory, caso_id, resultado)


def test_execucao_seguinte_comeca_zerada(apis_mockadas, db_session_factory):
    caso_id = _caso(db_session_factory)
    primeiro = tasks.normalizar_produtos_pendentes(caso_id)
    segundo = tasks.normalizar_produtos_pendentes(caso_id)
    assert primeiro["consumo"]["tentativas_claude"] == 1
    assert segundo["consumo"] == consumo.ConsumoNormalizacao().para_dict()
    with db_session_factory() as db:
        assert db.query(LogAuditoria).filter_by(acao="normalizacao_execucao").count() == 2
    assert consumo.atual() is None


@pytest.mark.parametrize("etapa", ["abrir", "add", "commit", "fechar"])
def test_falha_na_auditoria_nao_muda_resultado_nem_lote_salvo(
    etapa, apis_mockadas, db_session_factory, monkeypatch,
):
    caso_id = _caso(db_session_factory)
    db_log = MagicMock()
    db_log.__enter__.return_value = db_log
    erro = RuntimeError("falha sintética na auditoria")
    if etapa == "fechar":
        db_log.__exit__.side_effect = erro
    elif etapa != "abrir":
        getattr(db_log, etapa).side_effect = erro
    fabrica = MagicMock(side_effect=[db_session_factory(), erro if etapa == "abrir" else db_log])
    monkeypatch.setattr(tasks, "SessionLocal", fabrica)
    aviso = MagicMock()
    monkeypatch.setattr(tasks.logger, "warning", aviso)

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert resultado["status"] == "ok"
    assert resultado["sugestoes_criadas"] == 1
    assert resultado["consumo"]["respostas_claude"] == 1
    assert resultado["duracao_segundos"] >= 0
    assert fabrica.call_count == 2
    aviso.assert_called_once()
    assert consumo.atual() is None
    with db_session_factory() as db:
        assert db.query(SugestaoNormalizacao).count() == 1
    if etapa != "abrir":
        db_log.__exit__.assert_called_once()


def test_task_id_no_log(apis_mockadas, db_session_factory, monkeypatch):
    caso_id = _caso(db_session_factory)
    monkeypatch.setattr(tasks.normalizar_produtos_pendentes, "update_state", MagicMock())
    resultado = tasks.normalizar_produtos_pendentes.apply(args=[caso_id], task_id="task-sintetica").get()
    assert resultado["status"] == "ok"
    _conferir_log(db_session_factory, caso_id, resultado, task_id="task-sintetica")


@pytest.mark.parametrize("renovacoes", [[False], [True, False]])
def test_trava_perdida_antes_dos_lotes_tambem_registra_consumo(
    renovacoes, db_session_factory, monkeypatch,
):
    caso_id = _caso(db_session_factory)
    monkeypatch.setattr(tasks.trava_normalizacao, "renovar", MagicMock(side_effect=renovacoes))
    resultado = tasks._normalizar_produtos_pendentes(MagicMock(), caso_id, "task-sintetica")
    assert resultado["status"] == "falha_lote"
    assert resultado["consumo"] == consumo.ConsumoNormalizacao().para_dict()
    assert consumo.atual() is None
    _conferir_log(db_session_factory, caso_id, resultado, task_id="task-sintetica")


def test_ja_em_andamento_nao_cria_log_nem_medicao(db_session_factory, trava_normalizacao):
    caso_id = _caso(db_session_factory)
    trava_normalizacao.adquirir(caso_id, "outra-task")
    resultado = tasks.normalizar_produtos_pendentes.apply(args=[caso_id], task_id="task-sintetica").get()
    assert resultado["status"] == "ja_em_andamento"
    assert "consumo" not in resultado
    assert consumo.atual() is None
    with db_session_factory() as db:
        assert db.query(LogAuditoria).filter_by(acao="normalizacao_execucao").count() == 0
