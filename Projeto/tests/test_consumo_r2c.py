"""Contadores R2c nas chamadas reais, usando apenas respostas sintéticas."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
import tenacity

from app.ai import consumo, embeddings, normalizador_produtos


@pytest.fixture
def medicao():
    token = consumo.iniciar()
    try:
        yield consumo.atual()
    finally:
        consumo.encerrar(token)


@pytest.fixture
def gemini(monkeypatch):
    client = MagicMock()
    client.models.embed_content.side_effect = lambda **kwargs: SimpleNamespace(
        embeddings=[SimpleNamespace(values=[0.1, 0.2]) for _ in kwargs["contents"]],
    )
    monkeypatch.setattr(embeddings, "_get_client", lambda: client)
    monkeypatch.setattr(embeddings._embed_lote.retry, "wait", tenacity.wait_none())
    return client.models.embed_content


def test_retry_gemini_conta_tentativas_e_apenas_um_lote_concluido(gemini, medicao):
    gemini.side_effect = [
        TimeoutError("falha sintética transitória"),
        SimpleNamespace(embeddings=[SimpleNamespace(values=[0.1, 0.2])]),
    ]
    assert embeddings.gerar_embeddings(["ITEM SINTETICO"], "RETRIEVAL_QUERY") == [[0.1, 0.2]]
    assert medicao.tentativas_embedding == gemini.call_count == 2
    assert medicao.chamadas_embedding == medicao.chamadas_embedding_consulta == 1
    assert medicao.textos_embedding == medicao.textos_embedding_consulta == 1
    assert medicao.caracteres_embedding == len("ITEM SINTETICO")
    assert medicao.chamadas_embedding_documento == medicao.textos_embedding_documento == 0


@pytest.mark.parametrize("task_type", ["RETRIEVAL_DOCUMENT", "SEMANTIC_SIMILARITY"])
def test_finalidades_separadas_inclusive_em_multiplos_lotes(task_type, gemini, medicao):
    embeddings.gerar_embeddings(["CONSULTA SINTETICA"] * 101, "RETRIEVAL_QUERY")
    embeddings.gerar_embeddings(["DOCUMENTO SINTETICO"] * 3, task_type)
    assert medicao.tentativas_embedding == medicao.chamadas_embedding == 3
    assert medicao.chamadas_embedding_consulta == 2
    assert medicao.textos_embedding_consulta == 101
    assert medicao.chamadas_embedding_documento == 1
    assert medicao.textos_embedding_documento == 3
    assert medicao.textos_embedding == 104
    assert all(type(valor) is int for valor in medicao.para_dict().values())


def test_falha_definitiva_conta_todas_as_tentativas_sem_sucesso(gemini, medicao):
    gemini.side_effect = TimeoutError("falha sintética persistente")
    with pytest.raises(TimeoutError, match="falha sintética persistente"):
        embeddings.gerar_embeddings(["ITEM SINTETICO"])
    assert medicao.tentativas_embedding == gemini.call_count == 3
    assert medicao.chamadas_embedding == medicao.textos_embedding == 0
    assert medicao.chamadas_embedding_documento == medicao.textos_embedding_documento == 0


def test_embedding_vazio_e_chamada_sem_contexto(gemini):
    assert consumo.atual() is None
    assert embeddings.gerar_embeddings([]) == []
    gemini.assert_not_called()
    assert embeddings.gerar_embeddings(["ITEM SINTETICO"]) == [[0.1, 0.2]]
    assert consumo.atual() is None


def test_duas_tentativas_de_50_itens_contam_100_descricoes(monkeypatch, medicao):
    resposta = SimpleNamespace(
        usage=SimpleNamespace(input_tokens=11, output_tokens=7),
        content=[SimpleNamespace(type="tool_use", input={"sugestoes": []})],
    )
    chamar = MagicMock(side_effect=[RuntimeError("falha sintética"), resposta])
    monkeypatch.setattr(normalizador_produtos, "_get_client", lambda: object())
    monkeypatch.setattr(normalizador_produtos, "_gerar_conteudo", chamar)
    itens = [
        normalizador_produtos.ItemParaNormalizar(indice=i, descricao=f"ITEM SINTETICO {i}")
        for i in range(50)
    ]
    with pytest.raises(RuntimeError, match="falha sintética"):
        normalizador_produtos.sugerir_normalizacao(itens, [])
    assert normalizador_produtos.sugerir_normalizacao(itens, []) == []
    assert medicao.descricoes_enviadas_ia == 100
    assert medicao.tentativas_claude == chamar.call_count == 2
    assert medicao.respostas_claude == 1
    assert medicao.tokens_entrada == 11
    assert medicao.tokens_saida == 7
