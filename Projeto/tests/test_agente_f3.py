"""Aprendizagem de mapeamentos enviados pela IA, sem chamadas externas."""

import json
from types import SimpleNamespace

import pytest

from app.agente import aprendizagem, ganchos
from app.ai import normalizador_produtos as norm
from app.core.config import settings
from app.models.models import SugestaoNormalizacao
from app.workers import tasks
from tests.test_consumo_normalizacao import _caso, apis_mockadas  # noqa: F401


def _resposta(mapeamentos=...):
    sugestao = {
        "indice": 0,
        "confianca": 0.9,
        "novo_produto_canonico": {"nome_canonico": "Arroz Tipo 1"},
    }
    if mapeamentos is not ...:
        sugestao["mapeamentos"] = mapeamentos
    return SimpleNamespace(
        content=[SimpleNamespace(type="tool_use", input={"sugestoes": [sugestao]})],
        stop_reason="tool_use",
    )


@pytest.fixture
def chamada(monkeypatch):
    chamadas = []

    def gerar(client, **kwargs):
        chamadas.append(kwargs)
        return _resposta([{"de": "T1", "para": "TIPO 1"}])

    monkeypatch.setattr(norm, "_gerar_conteudo", gerar)
    monkeypatch.setattr(norm, "_get_client", lambda: object())
    return chamadas


@pytest.mark.parametrize("modo", ["desligado", "sombra", "ativo"])
def test_argumentos_da_ia_por_modo(monkeypatch, chamada, modo):
    monkeypatch.setattr(settings, "agente_modo", modo)
    sugestoes = norm.sugerir_normalizacao([norm.ItemParaNormalizar(0, "ARROZ T1")], [])
    args = chamada[0]
    if modo == "desligado":
        assert args["max_tokens"] == 8000
        assert args["system"][0]["text"] == norm._SYSTEM_PROMPT
        assert args["tools"] == [norm._TOOL_SUGESTOES]
        assert "mapeamentos" not in args["tools"][0]["input_schema"]["properties"]["sugestoes"]["items"]["properties"]
        assert sugestoes[0].mapeamentos == [{"de": "T1", "para": "TIPO 1"}]
    else:
        assert args["max_tokens"] == 12000
        assert "MAPEAMENTOS" in args["system"][0]["text"]
        props = args["tools"][0]["input_schema"]["properties"]["sugestoes"]["items"]["properties"]
        assert props["mapeamentos"]["type"] == "array"
        assert "unidade" in args["system"][0]["text"]


@pytest.mark.parametrize("valor", ["texto", None, ["lixo", {"de": 3, "para": "TIPO"}], ...])
def test_mapeamentos_invalidos_nao_reprovam_resposta(monkeypatch, valor):
    monkeypatch.setattr(settings, "agente_modo", "ativo")
    monkeypatch.setattr(norm, "_get_client", lambda: object())
    monkeypatch.setattr(norm, "_gerar_conteudo", lambda client, **kw: _resposta(valor))
    sugestoes = norm.sugerir_normalizacao([norm.ItemParaNormalizar(0, "ARROZ T1")], [])
    assert len(sugestoes) == 1


def test_ler_mapeamentos_normaliza_descarta_deduplica_e_limita():
    bruto = [
        {"de": " t1 ", "para": "tipo-1"},
        {"de": "T1", "para": "TIPO 1"},
        None,
        {"de": 1, "para": "TIPO"},
        {"de": " ", "para": "TIPO"},
        {"de": "X" * 121, "para": "Y"},
        *({"de": f"A{i}", "para": f"B{i}"} for i in range(6)),
    ]
    lidos = aprendizagem.ler_mapeamentos(bruto)
    assert [(m.de, m.para) for m in lidos] == [
        ("T1", "TIPO 1"), ("A0", "B0"), ("A1", "B1"), ("A2", "B2"), ("A3", "B3"),
    ]
    assert aprendizagem.ler_mapeamentos("não é lista") == []


@pytest.mark.parametrize(
    ("de", "para", "marcas", "motivo"),
    [
        ("", "TIPO", [], "termo vazio"),
        ("T" * 121, "TIPO", [], "termo excede 120 caracteres"),
        ("TIPO", "tipo", [], "termos iguais"),
        ("2000ML", "PESO", [], "termo de origem contém apenas número e unidade"),
        ("KG", "PESO", [], "termo de origem contém apenas número e unidade"),
        ("1 5KG", "PESO", [], "termo de origem contém apenas número e unidade"),
        ("10", "DEZ", [], "termo de origem contém apenas número e unidade"),
        ("1,5", "PESO", [], "termo de origem contém apenas número e unidade"),
        ("12X500G", "PESO", [], "termo de origem contém apenas número e unidade"),
        ("12 X 500 G", "PESO", [], "termo de origem contém apenas número e unidade"),
        ("ARROZ", "ARROZ SADIA", ["Sadia"], "termo contém marca"),
        ("NUTRIBRAS", "ARROZ", ["NUTRIBRAS"], "termo contém marca"),
    ],
)
def test_motivo_de_recusa(de, para, marcas, motivo):
    assert aprendizagem.motivo_de_recusa(de, para, marcas) == motivo


@pytest.mark.parametrize("de", ["T1", "X", "TIPO 1", "3 CORACOES"])
def test_motivo_de_recusa_aceita_termo_com_palavra(de):
    assert aprendizagem.motivo_de_recusa(de, "OUTRO", []) is None


def test_filtrar_candidatas_aceita_arroz_t1_e_aplica_regras():
    candidata = aprendizagem.Mapeamento("T1", "TIPO 1")
    duplicada = aprendizagem.Mapeamento("t1", "tipo-1")
    resultado = aprendizagem.filtrar_candidatas(
        [candidata, duplicada, aprendizagem.Mapeamento("2000ML", "TIPO")],
        "ARROZ T1", "Arroz Tipo 1", set(), {"SADIA"},
    )
    assert resultado == [aprendizagem.RegraCandidata("T1", "TIPO 1")]
    assert aprendizagem.filtrar_candidatas([candidata], "ARROZ T10", "Arroz Tipo 1", set(), set()) == []
    assert aprendizagem.filtrar_candidatas([candidata], "ARROZ T1", "Arroz Tipo 1", {("T1", "TIPO 1")}, set()) == []


def test_campos_da_resposta_serializa_mapeamentos(monkeypatch):
    monkeypatch.setattr(settings, "agente_modo", "ativo")
    sugestao = SimpleNamespace(mapeamentos=[{"de": "t1", "para": "tipo 1"}])
    assert ganchos.campos_da_resposta(sugestao) == {
        "mapeamentos_ia": [{"de": "T1", "para": "TIPO 1"}],
    }
    assert ganchos.campos_da_resposta(SimpleNamespace(mapeamentos="lixo")) == {}


def test_normalizacao_simulada_grava_mapeamentos_na_sugestao(
    apis_mockadas, db_session_factory, monkeypatch,
):
    claude, _ = apis_mockadas
    claude.side_effect = lambda *args, **kwargs: _resposta([{"de": "T1", "para": "TIPO 1"}])
    monkeypatch.setattr(settings, "agente_modo", "ativo")
    caso_id = _caso(db_session_factory)

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert resultado["status"] == "ok"
    with db_session_factory() as db:
        sugestao = db.query(SugestaoNormalizacao).one()
        assert json.loads(sugestao.mapeamentos_ia) == [{"de": "T1", "para": "TIPO 1"}]
