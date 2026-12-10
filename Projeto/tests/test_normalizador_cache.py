"""Cache do prefixo fixo e resposta sem eco, com dados e API sintéticos."""

import json
from types import SimpleNamespace

import pytest

from app.ai import consumo, normalizador_produtos as norm


@pytest.fixture
def chamada_ia(monkeypatch):
    chamadas = []
    resposta = SimpleNamespace(
        content=[SimpleNamespace(type="tool_use", input={
            "sugestoes": [{"indice": 0, "confianca": 0.9}],
        })],
        stop_reason="tool_use",
        usage=SimpleNamespace(
            input_tokens=11, output_tokens=7,
            cache_creation_input_tokens=3, cache_read_input_tokens=2,
        ),
    )

    def _falso(client, **kwargs):
        chamadas.append(kwargs)
        return resposta

    monkeypatch.setattr(norm, "_gerar_conteudo", _falso)
    monkeypatch.setattr(norm, "_get_client", lambda: object())
    return chamadas, resposta


def _sugerir():
    return norm.sugerir_normalizacao(
        [norm.ItemParaNormalizar(0, "ITEM SINTETICO")], [],
    )


def test_system_tem_um_bloco_fixo_com_cache_ephemeral(chamada_ia):
    chamadas, _ = chamada_ia
    _sugerir()

    assert chamadas[0]["system"] == [{
        "type": "text",
        "text": norm._SYSTEM_PROMPT,
        "cache_control": {"type": "ephemeral"},
    }]


def test_schema_nao_pede_eco_e_mantem_indice_e_confianca_obrigatorios(chamada_ia):
    chamadas, _ = chamada_ia
    _sugerir()

    schema_item = chamadas[0]["tools"][0]["input_schema"]["properties"]["sugestoes"]["items"]
    assert "descricao_original" not in schema_item["properties"]
    assert schema_item["required"] == ["indice", "confianca"]


def test_prefixo_e_identico_entre_lotes_com_itens_e_catalogos_diferentes(chamada_ia):
    chamadas, _ = chamada_ia
    _sugerir()
    primeiro_prefixo = json.dumps(
        {campo: chamadas[0][campo] for campo in ("tools", "system")}, sort_keys=True,
    ).encode("utf-8")

    norm.sugerir_normalizacao(
        [norm.ItemParaNormalizar(0, "OUTRO ITEM SINTETICO")],
        [{"id": 1, "nome_canonico": "Produto sintético", "marca": None}],
    )
    segundo_prefixo = json.dumps(
        {campo: chamadas[1][campo] for campo in ("tools", "system")}, sort_keys=True,
    ).encode("utf-8")

    assert primeiro_prefixo == segundo_prefixo
    assert chamadas[0]["messages"] != chamadas[1]["messages"]
    # O catálogo estável pode ter cache próprio (_montar_blocos_usuario), mas o
    # bloco final, com os itens do lote, muda sempre e nunca é cacheado.
    assert all("cache_control" not in chamada["messages"][0]["content"][-1] for chamada in chamadas)


@pytest.mark.parametrize("eco", [None, "ITEM SINTETICO"])
def test_resposta_valida_com_e_sem_eco_da_descricao(chamada_ia, eco):
    _, resposta = chamada_ia
    if eco is not None:
        resposta.content[0].input["sugestoes"][0]["descricao_original"] = eco

    sugestoes = _sugerir()

    assert len(sugestoes) == 1
    assert sugestoes[0].indice == 0
    assert sugestoes[0].confianca == 0.9
    assert sugestoes[0].descricao_original == eco


def test_consumo_continua_somando_criacao_e_leitura_do_cache(chamada_ia):
    _, resposta = chamada_ia
    token = consumo.iniciar()
    try:
        _sugerir()
        resposta.usage = SimpleNamespace(
            input_tokens=5, output_tokens=4,
            cache_creation_input_tokens=0, cache_read_input_tokens=13,
        )
        _sugerir()

        medicao = consumo.atual()
        assert medicao.tentativas_claude == medicao.respostas_claude == 2
        assert medicao.tokens_entrada == 16
        assert medicao.tokens_saida == 11
        assert medicao.tokens_cache_criacao == 3
        assert medicao.tokens_cache_leitura == 15
    finally:
        consumo.encerrar(token)
