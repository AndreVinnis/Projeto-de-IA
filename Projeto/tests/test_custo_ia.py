"""
Redução do custo das chamadas ao Claude: cache de prompt, registro de uso,
pré-filtro dos canônicos no NL→SQL, marcação dos itens sem sugestão e memória
da resposta entre as tentativas de um lote.
"""

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.ai import consulta_nl_sql
from app.ai import normalizador_produtos as norm
from app.ai.embeddings import serializar_embedding
from app.ai.normalizador_produtos import ItemParaNormalizar, SugestaoIA
from app.ai.uso_anthropic import registrar_uso
from app.api import routes_consulta
from app.core.config import settings
from app.models.models import ItemNota, ProdutoCanonico, StatusRevisao, SugestaoNormalizacao
from app.workers.tasks import TENTATIVAS_POR_LOTE, normalizar_produtos_pendentes
from tests.test_normalizacao_por_caso import _criar_caso, _criar_item_pendente


# ----------------------------------------------------------------- helpers


def _resposta(tool_input, **extra):
    return SimpleNamespace(
        content=[SimpleNamespace(type="tool_use", input=tool_input)], stop_reason="tool_use", **extra
    )


def _canonicos(n):
    return [
        {"id": i, "nome_canonico": f"Produto {i}", "categoria": None, "marca": None}
        for i in range(1, n + 1)
    ]


def _texto(blocos):
    return "".join(b["text"] for b in blocos)


def _nova(indice, nome):
    return SugestaoIA(indice=indice, confianca=0.9, novo_produto_canonico={"nome_canonico": nome})


@pytest.fixture
def lote_de_um(monkeypatch):
    monkeypatch.setattr("app.workers.tasks.TAMANHO_LOTE_IA", 1)


# ------------------------------------------------- cache de prompt (1 e 2a)


def test_normalizacao_cacheia_system_e_bloco_de_canonicos(monkeypatch):
    capturado = {}

    def _falso(client, **kwargs):
        capturado.update(kwargs)
        return _resposta({"sugestoes": []})

    monkeypatch.setattr(norm, "_gerar_conteudo", _falso)
    monkeypatch.setattr(norm, "_get_client", lambda: object())

    norm.sugerir_normalizacao([ItemParaNormalizar(0, "ITEM A")], _canonicos(2))

    assert capturado["system"] == [
        {"type": "text", "text": norm._SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}
    ]
    blocos = capturado["messages"][0]["content"]
    assert blocos[0]["cache_control"] == {"type": "ephemeral"}
    assert "id=1: Produto 1" in blocos[0]["text"] and "Itens a normalizar" not in blocos[0]["text"]
    assert "cache_control" not in blocos[-1] and "Itens a normalizar" in blocos[-1]["text"]
    assert capturado["thinking"] == {"type": "disabled"}


def test_normalizacao_sem_prefixo_estavel_nao_cacheia_canonicos(monkeypatch):
    capturado = {}
    monkeypatch.setattr(norm, "_gerar_conteudo", lambda c, **kw: capturado.update(kw) or _resposta({"sugestoes": []}))
    monkeypatch.setattr(norm, "_get_client", lambda: object())

    norm.sugerir_normalizacao([ItemParaNormalizar(0, "A")], _canonicos(2), quantos_estaveis=0)

    blocos = capturado["messages"][0]["content"]
    assert len(blocos) == 1 and "cache_control" not in blocos[0]
    assert "Produtos canônicos existentes:" in blocos[0]["text"] and "id=2: Produto 2" in blocos[0]["text"]
    assert capturado["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_normalizacao_canonicos_novos_ficam_fora_do_bloco_cacheado(monkeypatch):
    capturado = []
    monkeypatch.setattr(norm, "_gerar_conteudo", lambda c, **kw: capturado.append(kw) or _resposta({"sugestoes": []}))
    monkeypatch.setattr(norm, "_get_client", lambda: object())

    norm.sugerir_normalizacao([ItemParaNormalizar(0, "A")], _canonicos(2), quantos_estaveis=2)
    norm.sugerir_normalizacao([ItemParaNormalizar(0, "B")], _canonicos(3), quantos_estaveis=2)

    primeiro, segundo = (c["messages"][0]["content"] for c in capturado)
    assert primeiro[0] == segundo[0]  # byte-idêntico, com cache_control
    assert "Produto 3" not in segundo[0]["text"]
    assert "criados nesta execução" in segundo[1]["text"] and "id=3: Produto 3" in segundo[1]["text"]


def test_bloco_de_canonicos_e_identico_entre_o_lote_1_e_o_lote_2(
    monkeypatch, db_session_factory, lote_de_um
):
    """O lote 1 cria "Item A"; o lote 2 vê o novo canônico, mas só depois do
    prefixo cacheado, que não pode mudar."""
    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Cache")
    session.add(ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Arroz Existente"))
    session.commit()
    _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "ITEM A")
    _criar_item_pendente(session, caso.id, "2".rjust(44, "0"), "ITEM B")
    session.close()

    chamadas = []

    def _falso(client, **kwargs):
        chamadas.append(kwargs)
        nome = "Item A" if len(chamadas) == 1 else "Item B"
        return _resposta(
            {"sugestoes": [{"indice": 0, "confianca": 0.9, "novo_produto_canonico": {"nome_canonico": nome}}]}
        )

    monkeypatch.setattr(norm, "_gerar_conteudo", _falso)
    monkeypatch.setattr(norm, "_get_client", lambda: object())

    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["status"] == "ok" and len(chamadas) == 2
    lote1, lote2 = (c["messages"][0]["content"] for c in chamadas)
    assert lote1[0]["cache_control"] == {"type": "ephemeral"}
    assert lote1[0] == lote2[0]
    assert "Arroz Existente" in lote1[0]["text"] and "Item A" not in lote1[0]["text"]
    assert "Item A" in lote2[1]["text"] and "criados nesta execução" in lote2[1]["text"]


def test_consulta_cacheia_system_e_bloco_de_canonicos(monkeypatch):
    cliente = MagicMock()
    cliente.messages.create.return_value = _resposta(
        {"consultas": [{"finalidade": "listagem", "sql": "SELECT 1"}]}
    )
    monkeypatch.setattr(consulta_nl_sql, "_get_client", lambda: cliente)

    consulta_nl_sql.gerar_plano_consulta("Quanto de X?", _canonicos(2))
    consulta_nl_sql.gerar_plano_consulta("Quanto de Y?", _canonicos(2), cachear_catalogo=False)

    primeira, segunda = (c.kwargs for c in cliente.messages.create.call_args_list)
    assert primeira["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert primeira["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert "Pergunta: Quanto de X?" in primeira["messages"][0]["content"][1]["text"]
    assert "cache_control" not in primeira["messages"][0]["content"][1]
    # O bloco dos canônicos é o mesmo entre perguntas do mesmo caso.
    assert primeira["messages"][0]["content"][0]["text"] == segunda["messages"][0]["content"][0]["text"]
    assert "cache_control" not in segunda["messages"][0]["content"][0]
    assert segunda["system"][0]["cache_control"] == {"type": "ephemeral"}


def test_schema_da_tool_nao_pede_mais_o_eco_da_descricao():
    propriedades = norm._TOOL_SUGESTOES["input_schema"]["properties"]["sugestoes"]["items"]["properties"]
    assert "descricao_original" not in propriedades
    # O Pydantic continua tolerando o campo, opcional.
    assert SugestaoIA(indice=0, confianca=0.5).descricao_original is None
    assert SugestaoIA(indice=0, confianca=0.5, descricao_original="x").descricao_original == "x"


# ------------------------------------------------------------ registrar_uso


def test_registrar_uso_com_mock_sem_usage_nao_quebra(caplog):
    with caplog.at_level(logging.INFO, logger="app.ai.uso_anthropic"):
        registrar_uso("teste", MagicMock(spec=[]))
        registrar_uso("teste", SimpleNamespace(content=[]))
    assert sum("Uso Anthropic [teste]" in r.getMessage() for r in caplog.records) == 2


def test_registrar_uso_loga_tokens_e_avisa_max_tokens(caplog):
    resposta = SimpleNamespace(
        model="claude-sonnet-5",
        stop_reason="max_tokens",
        usage=SimpleNamespace(
            input_tokens=11, output_tokens=22, cache_creation_input_tokens=33, cache_read_input_tokens=44
        ),
    )
    with caplog.at_level(logging.INFO, logger="app.ai.uso_anthropic"):
        registrar_uso("normalizacao", resposta)
    mensagens = [r.getMessage() for r in caplog.records]
    uso = next(m for m in mensagens if "Uso Anthropic" in m)
    for trecho in ("input_tokens=11", "output_tokens=22", "cache_creation_input_tokens=33",
                   "cache_read_input_tokens=44", "claude-sonnet-5"):
        assert trecho in uso
    assert any(r.levelno == logging.WARNING and "max_tokens" in r.getMessage() for r in caplog.records)


# ------------------------------------------------ pré-filtro do NL→SQL (2)


def _orm(canonicos, vetores, modelo=None):
    modelo = modelo or settings.gemini_embedding_model
    return [
        SimpleNamespace(
            id=c["id"],
            embedding=serializar_embedding(vetores[c["id"]]) if c["id"] in vetores else None,
            embedding_modelo=modelo,
        )
        for c in canonicos
    ]


def _catalogo_grande(n=320):
    # Nomes só com letras, para o nome limpo de cada um ser único.
    def palavra(i):
        letras = ""
        while True:
            letras = chr(97 + i % 26) + letras
            i //= 26
            if i == 0:
                return letras

    canonicos = [
        {"id": i, "nome_canonico": f"Produto {palavra(i)}", "categoria": None, "marca": None}
        for i in range(1, n + 1)
    ]
    # Ids 1 e n são o mesmo produto (grupo): só o 1 fica perto da pergunta.
    canonicos[0]["nome_canonico"] = "Frango X"
    canonicos[-1]["nome_canonico"] = "Frango X 5KG"
    vetores = {c["id"]: [1.0, 0.01 * c["id"]] for c in canonicos}
    vetores[n] = [-1.0, 0.0]
    return canonicos, vetores


@pytest.fixture
def limiar_baixo(monkeypatch):
    monkeypatch.setattr(routes_consulta, "LIMIAR_FILTRO_CONSULTA", 300)


def test_prefiltro_abaixo_do_limiar_envia_tudo_sem_embedding(monkeypatch):
    gerar = MagicMock()
    monkeypatch.setattr(routes_consulta, "gerar_embedding_pergunta", gerar)
    canonicos = _canonicos(consulta_nl_sql.LIMIAR_FILTRO_CONSULTA)

    enviados, filtrado = routes_consulta._canonicos_para_o_modelo("pergunta", _orm(canonicos, {}), canonicos)

    assert enviados is canonicos and filtrado is False
    gerar.assert_not_called()


def test_limiar_e_top_k_novos():
    assert consulta_nl_sql.LIMIAR_FILTRO_CONSULTA == 300 and consulta_nl_sql.TOP_K_CONSULTA == 80
    assert not hasattr(consulta_nl_sql, "MAX_CANDIDATOS_CONSULTA")


def test_prefiltro_acima_do_limiar_filtra_e_fecha_o_grupo(monkeypatch, limiar_baixo):
    canonicos, vetores = _catalogo_grande()
    gerar = MagicMock(return_value=[1.0, 0.0])
    monkeypatch.setattr(routes_consulta, "gerar_embedding_pergunta", gerar)
    monkeypatch.setattr(routes_consulta, "TOP_K_CONSULTA", 3)

    enviados, filtrado = routes_consulta._canonicos_para_o_modelo(
        "frango", _orm(canonicos, vetores), canonicos
    )

    assert filtrado is True
    ids = [c["id"] for c in enviados]
    assert ids == [1, 2, 3, len(canonicos)]  # top 3 por similaridade + o resto do grupo do id 1
    gerar.assert_called_once_with("frango")


def test_prefiltro_sempre_inclui_canonico_sem_embedding(monkeypatch, limiar_baixo, caplog):
    canonicos, vetores = _catalogo_grande()
    del vetores[150], vetores[151]  # sem embedding
    monkeypatch.setattr(routes_consulta, "gerar_embedding_pergunta", MagicMock(return_value=[1.0, 0.0]))
    monkeypatch.setattr(routes_consulta, "TOP_K_CONSULTA", 3)

    with caplog.at_level(logging.INFO, logger="app.api.routes_consulta"):
        enviados, filtrado = routes_consulta._canonicos_para_o_modelo(
            "frango", _orm(canonicos, vetores), canonicos
        )

    assert filtrado is True
    assert [c["id"] for c in enviados] == [1, 2, 3, 150, 151, len(canonicos)]
    assert any("2 canônicos sem embedding" in r.getMessage() for r in caplog.records)


def test_prefiltro_ignora_embedding_de_outro_modelo_e_cai_no_catalogo_completo(
    monkeypatch, caplog, limiar_baixo
):
    canonicos, vetores = _catalogo_grande()
    gerar = MagicMock(return_value=[1.0, 0.0])
    monkeypatch.setattr(routes_consulta, "gerar_embedding_pergunta", gerar)

    with caplog.at_level(logging.WARNING, logger="app.api.routes_consulta"):
        enviados, filtrado = routes_consulta._canonicos_para_o_modelo(
            "x", _orm(canonicos, vetores, modelo="modelo-antigo"), canonicos
        )

    assert enviados is canonicos and filtrado is False
    gerar.assert_not_called()
    assert any("backfill" in r.getMessage() for r in caplog.records)


def test_prefiltro_com_falha_ou_timeout_no_embedding_cai_no_catalogo_completo(
    monkeypatch, caplog, limiar_baixo
):
    canonicos, vetores = _catalogo_grande()
    monkeypatch.setattr(
        routes_consulta, "gerar_embedding_pergunta", MagicMock(side_effect=TimeoutError("5s"))
    )

    with caplog.at_level(logging.WARNING, logger="app.api.routes_consulta"):
        enviados, filtrado = routes_consulta._canonicos_para_o_modelo(
            "x", _orm(canonicos, vetores), canonicos
        )

    assert enviados is canonicos and filtrado is False
    assert any("catálogo completo" in r.getMessage() for r in caplog.records)


def test_embedding_da_pergunta_usa_cliente_proprio_com_timeout(monkeypatch):
    from app.ai import embeddings

    criados = []

    class _Cliente:
        def __init__(self, **kwargs):
            criados.append(kwargs)
            self.models = SimpleNamespace(
                embed_content=lambda **kw: SimpleNamespace(embeddings=[SimpleNamespace(values=[0.5])])
            )

    monkeypatch.setattr(embeddings, "_client_pergunta", None)
    monkeypatch.setattr(embeddings.genai, "Client", _Cliente)

    assert embeddings.gerar_embedding_pergunta("x") == [0.5]
    assert criados[0]["http_options"].timeout == 5000


def test_texto_ao_modelo_diz_que_a_lista_e_parcial_quando_filtrada(monkeypatch):
    cliente = MagicMock()
    cliente.messages.create.return_value = _resposta(
        {"consultas": [{"finalidade": "listagem", "sql": "SELECT 1"}]}
    )
    monkeypatch.setattr(consulta_nl_sql, "_get_client", lambda: cliente)

    consulta_nl_sql.gerar_plano_consulta(
        "Quanto de frango?", _canonicos(2), cachear_catalogo=False, total_catalogo=1500
    )

    kw = cliente.messages.create.call_args.kwargs
    texto = kw["messages"][0]["content"][0]["text"]
    assert "PARCIAL" in texto and "os 2 mais parecidos com a pergunta, de 1500" in texto
    assert "LIKE" in texto and "já cadastrados neste caso" not in texto
    assert kw["system"][0]["text"] == consulta_nl_sql._SYSTEM_PROMPT  # prompt de sistema intacto


# --------------------------------------------- rota de consulta de verdade


def _rota_com_catalogo(db_session_factory, logar_usuario):
    from tests.test_routes_consulta import _criar_usuario, _montar_nota_com_item

    session = db_session_factory()
    usuario = _criar_usuario(session)
    caso, _, _ = _montar_nota_com_item(session, "1" * 44)  # canônico "Arroz 5kg", sem embedding
    for nome, vetor in (("Perto", [1.0, 0.0]), ("Longe", [0.0, 1.0])):
        session.add(
            ProdutoCanonico(
                cliente_caso_id=caso.id,
                nome_canonico=nome,
                embedding=serializar_embedding(vetor),
                embedding_modelo=settings.gemini_embedding_model,
            )
        )
    session.commit()
    caso_id = caso.id
    session.close()
    logar_usuario(usuario)
    return caso_id


_SQL_ROTA = (
    "SELECT n.id AS nota_id FROM notas n "
    "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA'"
)


def _plano_rota():
    return consulta_nl_sql.PlanoConsulta(
        consultas=[consulta_nl_sql.ConsultaPlanejada(finalidade="listagem", sql=_SQL_ROTA)],
        resposta_modelo=None,
    )


def test_rota_filtrada_passa_cachear_false_total_e_devolve_aviso(
    client, db_session_factory, logar_usuario, monkeypatch
):
    caso_id = _rota_com_catalogo(db_session_factory, logar_usuario)
    monkeypatch.setattr(routes_consulta, "LIMIAR_FILTRO_CONSULTA", 2)
    monkeypatch.setattr(routes_consulta, "TOP_K_CONSULTA", 1)
    monkeypatch.setattr(routes_consulta, "gerar_embedding_pergunta", lambda texto: [1.0, 0.0])
    gerar = MagicMock(return_value=_plano_rota())
    monkeypatch.setattr(routes_consulta, "gerar_plano_consulta", gerar)

    resp = client.post("/api/consulta", json={"pergunta": "quanto de perto?", "cliente_caso_id": caso_id})

    assert resp.status_code == 200
    args, kwargs = gerar.call_args
    nomes = [c["nome_canonico"] for c in args[1]]
    assert nomes == ["Arroz 5kg", "Perto"]  # o sem embedding sempre entra; "Longe" fica de fora
    assert kwargs == {"cachear_catalogo": False, "total_catalogo": 3}
    assert resp.json()["aviso_catalogo"] == (
        "Catálogo reduzido a 2 de 3 produtos por semelhança com a pergunta; "
        "em totais amplos, confira o resultado."
    )


def test_rota_nao_filtrada_chama_sem_kwarg_extra_e_sem_aviso(
    client, db_session_factory, logar_usuario, monkeypatch
):
    caso_id = _rota_com_catalogo(db_session_factory, logar_usuario)
    gerar = MagicMock(return_value=_plano_rota())
    monkeypatch.setattr(routes_consulta, "gerar_plano_consulta", gerar)

    resp = client.post("/api/consulta", json={"pergunta": "quanto?", "cliente_caso_id": caso_id})

    assert resp.status_code == 200
    args, kwargs = gerar.call_args
    assert len(args[1]) == 3 and kwargs == {}
    assert resp.json()["aviso_catalogo"] is None


# ---- normalização: itens I, K, L, M, N, H, P


@patch("app.workers.tasks.sugerir_normalizacao")
def test_ramo_com_filtro_de_embedding_repassa_quantos_estaveis_zero(mock_sugerir, db_session_factory, monkeypatch):
    monkeypatch.setattr("app.workers.tasks.LIMIAR_FILTRO_EMBEDDING", 0)
    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Filtro")
    session.add(ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Qualquer"))
    _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "ITEM A")
    session.close()
    mock_sugerir.return_value = [_nova(0, "Item A")]

    normalizar_produtos_pendentes(caso.id)

    assert mock_sugerir.call_args.kwargs == {"quantos_estaveis": 0}


@patch("app.workers.tasks.sugerir_normalizacao")
def test_commit_ambiguo_nao_reenvia_item_ja_marcado(mock_sugerir, db_session_factory, monkeypatch):
    from datetime import datetime

    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Ambiguo")
    _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "ITEM A")
    item_b = _criar_item_pendente(session, caso.id, "2".rjust(44, "0"), "ITEM B")
    item_b_id = item_b.id
    session.close()
    mock_sugerir.side_effect = lambda itens, candidatos, **kw: [_nova(i.indice, i.descricao.title()) for i in itens]
    chamadas = {"n": 0}

    def _embedding(textos, *args, **kwargs):
        chamadas["n"] += 1
        if chamadas["n"] == 1:
            outra = db_session_factory()
            item = outra.get(ItemNota, item_b_id)
            item.ia_sem_sugestao_em = datetime.utcnow()
            item.ia_sem_sugestao_motivo = "sem_resposta"
            outra.commit()
            outra.close()
            raise RuntimeError("Gemini fora do ar")
        return [[0.1, 0.2, 0.3] for _ in textos]

    monkeypatch.setattr("app.workers.tasks.gerar_embeddings", _embedding)

    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["status"] == "ok"
    assert [i.descricao for i in mock_sugerir.call_args_list[1].args[0]] == ["ITEM A"]


@patch("app.workers.tasks.sugerir_normalizacao")
def test_canonico_renomeado_entre_tentativas_invalida_a_memoria(mock_sugerir, db_session_factory, monkeypatch):
    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Renomeado")
    canonico = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Nome Antigo")
    session.add(canonico)
    session.commit()
    canonico_id = canonico.id
    _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "ITEM A")
    session.close()
    mock_sugerir.side_effect = lambda itens, candidatos, **kw: [_nova(0, "Item A")]
    chamadas = {"n": 0}

    def _embedding(textos, *args, **kwargs):
        chamadas["n"] += 1
        if chamadas["n"] == 1:
            outra = db_session_factory()
            outra.get(ProdutoCanonico, canonico_id).nome_canonico = "Nome Novo"
            outra.commit()
            outra.close()
            raise RuntimeError("Gemini fora do ar")
        return [[0.1, 0.2, 0.3] for _ in textos]

    monkeypatch.setattr("app.workers.tasks.gerar_embeddings", _embedding)

    normalizar_produtos_pendentes(caso.id)

    assert mock_sugerir.call_count == 2
    assert mock_sugerir.call_args_list[1].args[1][0]["nome_canonico"] == "Nome Novo"


def test_max_tokens_levanta_e_nao_vira_sem_resposta(monkeypatch):
    resposta = SimpleNamespace(
        content=[SimpleNamespace(type="tool_use", input={"sugestoes": []})], stop_reason="max_tokens"
    )
    monkeypatch.setattr(norm, "_gerar_conteudo", lambda c, **kw: resposta)
    monkeypatch.setattr(norm, "_get_client", lambda: object())

    with pytest.raises(RuntimeError, match="max_tokens"):
        norm.sugerir_normalizacao([ItemParaNormalizar(0, "A")], [])


@patch("app.workers.tasks.sugerir_normalizacao")
def test_max_tokens_no_lote_nao_marca_itens(mock_sugerir, db_session_factory):
    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Cortado")
    _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "ITEM A")
    session.close()
    mock_sugerir.side_effect = RuntimeError("Resposta da IA cortada por max_tokens")

    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["status"] == "falha_lote"
    assert _itens(db_session_factory)["ITEM A"] == (None, None)


def test_limites_de_tamanho_do_canonico_na_validacao():
    with pytest.raises(ValueError):
        norm.NovoProdutoCanonicoIA(nome_canonico="x" * 256)
    with pytest.raises(ValueError):
        norm.NovoProdutoCanonicoIA(nome_canonico="ok", categoria="c" * 121)
    norm.NovoProdutoCanonicoIA(nome_canonico="x" * 255, categoria="c" * 120)


def test_mudanca_de_marca_limpa_a_marcacao_sem_sugestao(db_session_factory):
    from datetime import datetime

    from app.contagem.motor import atribuir_marcas

    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Marca")
    item = _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "LINGUICA SADIA 5KG")
    item.marca = "Outra"
    item.marca_origem = "descricao"
    item.marca_evidencia = "x"
    item.ia_sem_sugestao_em = datetime.utcnow()
    item.ia_sem_sugestao_motivo = "sem_resposta"
    session.commit()
    item_id = item.id

    atribuir_marcas(session, caso.id)
    session.commit()

    session.expire_all()
    item = session.get(ItemNota, item_id)
    assert item.marca != "Outra"
    assert (item.ia_sem_sugestao_em, item.ia_sem_sugestao_motivo) == (None, None)
    session.close()


def test_marca_inalterada_preserva_a_marcacao(db_session_factory):
    from datetime import datetime

    from app.contagem.motor import atribuir_marcas

    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Marca 2")
    item = _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "PRODUTO SEM MARCA NENHUMA")
    item.ia_sem_sugestao_em = datetime.utcnow()
    item.ia_sem_sugestao_motivo = "sem_resposta"
    session.commit()
    item_id = item.id

    atribuir_marcas(session, caso.id)
    session.commit()
    atribuir_marcas(session, caso.id)  # idempotente: a decisão não mudou
    session.commit()

    session.expire_all()
    assert session.get(ItemNota, item_id).ia_sem_sugestao_motivo == "sem_resposta"
    session.close()


def test_rota_sem_repetir_manda_so_o_caso_no_args(client, logar_usuario):
    from tests.test_normalizacao_lotes import _usuario

    logar_usuario(_usuario())
    with patch("app.api.routes_produtos.normalizar_produtos_pendentes") as mock_task:
        client.post("/api/produtos/normalizar", json={"cliente_caso_id": 7})
    assert mock_task.apply_async.call_args.kwargs["args"] == [7]


# ----------------------------- itens sem sugestão (3) e memória da resposta (4)


def _itens(db_session_factory):
    session = db_session_factory()
    try:
        return {i.descricao_original: (i.ia_sem_sugestao_em, i.ia_sem_sugestao_motivo)
                for i in session.query(ItemNota).all()}
    finally:
        session.close()


@patch("app.workers.tasks.sugerir_normalizacao")
def test_item_sem_resposta_fica_marcado_nao_volta_e_volta_com_repetir(mock_sugerir, db_session_factory):
    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Marca")
    _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "ITEM A")
    session.close()

    mock_sugerir.return_value = []  # a IA não devolve o índice 0
    primeiro = normalizar_produtos_pendentes(caso.id)
    assert primeiro["status"] == "ok" and primeiro["itens_sem_resposta"] == 1
    assert primeiro["itens_marcados_sem_sugestao"] == 1
    em, motivo = _itens(db_session_factory)["ITEM A"]
    assert em is not None and motivo == "sem_resposta"

    mock_sugerir.reset_mock()
    segundo = normalizar_produtos_pendentes(caso.id)
    assert segundo["descricoes_unicas"] == 0
    mock_sugerir.assert_not_called()

    mock_sugerir.return_value = [_nova(0, "Item A")]
    terceiro = normalizar_produtos_pendentes(caso.id, repetir_sem_sugestao=True)
    assert terceiro["status"] == "ok" and terceiro["sugestoes_criadas"] == 1
    mock_sugerir.assert_called_once()
    assert _itens(db_session_factory)["ITEM A"] == (None, None)


@patch("app.workers.tasks.sugerir_normalizacao")
def test_cada_ponto_de_descarte_grava_seu_motivo(mock_sugerir, db_session_factory):
    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Motivos")
    _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "ITEM SEM CANONICO")
    _criar_item_pendente(session, caso.id, "2".rjust(44, "0"), "ITEM MARCA NO NOME")
    session.close()
    mock_sugerir.return_value = [
        SugestaoIA(indice=0, confianca=0.5),  # sem canônico nem novo
        _nova(1, "Presunto Sadia"),  # a marca do item é indeterminada
    ]

    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["itens_marcados_sem_sugestao"] == 2
    motivos = {d: m for d, (_, m) in _itens(db_session_factory).items()}
    assert motivos == {"ITEM SEM CANONICO": "sem_canonico_nem_novo", "ITEM MARCA NO NOME": "marca_no_nome"}


@patch("app.workers.tasks.sugerir_normalizacao")
def test_marcacao_nao_atinge_item_que_ganhou_sugestao(mock_sugerir, db_session_factory):
    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Misto")
    _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "ITEM A")
    _criar_item_pendente(session, caso.id, "2".rjust(44, "0"), "ITEM B")
    session.close()
    mock_sugerir.return_value = [_nova(0, "Item A")]  # o índice 1 fica sem resposta

    normalizar_produtos_pendentes(caso.id)

    marcas = _itens(db_session_factory)
    assert marcas["ITEM A"] == (None, None)
    assert marcas["ITEM B"][1] == "sem_resposta"


@patch("app.workers.tasks.sugerir_normalizacao")
def test_rollback_do_lote_desfaz_a_marcacao_e_o_claude_e_chamado_uma_vez(
    mock_sugerir, db_session_factory, monkeypatch
):
    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Rollback")
    _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "ITEM A")
    _criar_item_pendente(session, caso.id, "2".rjust(44, "0"), "ITEM B")
    session.close()
    # O índice 0 (ITEM A) fica sem resposta e é marcado; o ITEM B cria
    # canônico e o embedding falha sempre: o lote esgota as tentativas.
    mock_sugerir.return_value = [_nova(1, "Item B")]
    monkeypatch.setattr(
        "app.workers.tasks.gerar_embeddings", MagicMock(side_effect=RuntimeError("Gemini fora do ar"))
    )

    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["status"] == "falha_lote"
    assert _itens(db_session_factory) == {"ITEM A": (None, None), "ITEM B": (None, None)}
    # A falha foi depois da resposta do Claude: ela é paga uma vez só.
    assert mock_sugerir.call_count == 1


@patch("app.workers.tasks.sugerir_normalizacao")
def test_falha_do_embedding_na_1a_tentativa_chama_o_claude_uma_vez(
    mock_sugerir, db_session_factory, monkeypatch
):
    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Embedding")
    _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "ITEM A")
    session.close()
    mock_sugerir.return_value = [_nova(0, "Item A")]
    chamadas = {"n": 0}

    def _embedding(textos, *args, **kwargs):
        chamadas["n"] += 1
        if chamadas["n"] == 1:
            raise RuntimeError("Gemini fora do ar")
        return [[0.1, 0.2, 0.3] for _ in textos]

    monkeypatch.setattr("app.workers.tasks.gerar_embeddings", _embedding)

    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["status"] == "ok" and resultado["sugestoes_criadas"] == 1
    assert mock_sugerir.call_count == 1


@patch("app.workers.tasks.sugerir_normalizacao")
def test_lote_alterado_entre_as_tentativas_chama_o_claude_de_novo(
    mock_sugerir, db_session_factory, monkeypatch
):
    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Lote Alterado")
    canonico = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Qualquer")
    session.add(canonico)
    session.commit()
    _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "ITEM A")
    item_b = _criar_item_pendente(session, caso.id, "2".rjust(44, "0"), "ITEM B")
    item_b_id, canonico_id = item_b.id, canonico.id
    session.close()
    mock_sugerir.side_effect = lambda itens, candidatos, **kw: [
        _nova(i.indice, i.descricao.title()) for i in itens
    ]
    chamadas = {"n": 0}

    def _embedding(textos, *args, **kwargs):
        chamadas["n"] += 1
        if chamadas["n"] == 1:
            # Commit ambíguo simulado: o ITEM B ganha sugestão por fora antes
            # de a 1ª tentativa falhar, e o lote da 2ª tentativa encolhe.
            outra = db_session_factory()
            outra.add(
                SugestaoNormalizacao(
                    item_nota_id=item_b_id,
                    produto_canonico_sugerido_id=canonico_id,
                    confianca=0.9,
                    status=StatusRevisao.PENDENTE,
                )
            )
            outra.commit()
            outra.close()
            raise RuntimeError("Gemini fora do ar")
        return [[0.1, 0.2, 0.3] for _ in textos]

    monkeypatch.setattr("app.workers.tasks.gerar_embeddings", _embedding)

    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["status"] == "ok"
    assert mock_sugerir.call_count == 2
    assert [i.descricao for i in mock_sugerir.call_args_list[0].args[0]] == ["ITEM A", "ITEM B"]
    assert [i.descricao for i in mock_sugerir.call_args_list[1].args[0]] == ["ITEM A"]


@patch("app.workers.tasks.sugerir_normalizacao")
def test_falha_da_propria_chamada_continua_chamando_de_novo(mock_sugerir, db_session_factory):
    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Chamada")
    _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "ITEM A")
    session.close()
    mock_sugerir.side_effect = [RuntimeError("API fora do ar")] * (TENTATIVAS_POR_LOTE - 1) + [
        [_nova(0, "Item A")]
    ]

    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["status"] == "ok"
    assert mock_sugerir.call_count == TENTATIVAS_POR_LOTE


# ------------------------------------------------------- rota e vinculação


def test_rota_normalizar_repassa_repetir_sem_sugestao(client, logar_usuario):
    from tests.test_normalizacao_lotes import _usuario

    logar_usuario(_usuario())
    with patch("app.api.routes_produtos.normalizar_produtos_pendentes") as mock_task:
        resposta = client.post(
            "/api/produtos/normalizar", json={"cliente_caso_id": 7, "repetir_sem_sugestao": True}
        )
    assert resposta.status_code == 200
    assert mock_task.apply_async.call_args.kwargs["args"] == [7, True]


def test_contagem_de_marcados_e_limpeza_ao_vincular(client, logar_usuario, db_session_factory):
    from tests.test_normalizacao_lotes import _usuario

    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Contagem")
    canonico = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Produto Z")
    session.add(canonico)
    session.commit()
    item_a = _criar_item_pendente(session, caso.id, "1".rjust(44, "0"), "ITEM A")
    item_b = _criar_item_pendente(session, caso.id, "2".rjust(44, "0"), "ITEM B")
    from datetime import datetime

    for item in (item_a, item_b):
        item.ia_sem_sugestao_em = datetime.utcnow()
        item.ia_sem_sugestao_motivo = "sem_resposta"
    session.commit()
    caso_id, a_id, canonico_id = caso.id, item_a.id, canonico.id
    session.close()
    logar_usuario(_usuario())

    contagem = client.get("/api/produtos/normalizar/sem-sugestao", params={"cliente_caso_id": caso_id})
    assert contagem.json() == {"itens_marcados_sem_sugestao": 2}

    vinculo = client.patch(f"/api/produtos/itens/{a_id}", json={"produto_canonico_id": canonico_id})
    assert vinculo.status_code == 200
    assert _itens(db_session_factory)["ITEM A"] == (None, None)
    contagem = client.get("/api/produtos/normalizar/sem-sugestao", params={"cliente_caso_id": caso_id})
    assert contagem.json() == {"itens_marcados_sem_sugestao": 1}
