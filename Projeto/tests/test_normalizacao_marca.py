"""
Fase 4 (B3/B5) na normalização: casamento resposta -> item por ÍNDICE, marca
determinística (fixa, vinda do sistema), deduplicação por (descrição, marca),
canônico novo com a marca do item e guarda contra canônico de outra marca.
"""

from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from app.ai import normalizador_produtos as norm
from app.ai.normalizador_produtos import ItemParaNormalizar, SugestaoIA
from app.models.models import ItemNota, Nota, ProdutoCanonico, SugestaoNormalizacao, TipoNota
from app.workers.tasks import normalizar_produtos_pendentes
from tests.fixtures.auditoria.gerar import gtin13
from tests.test_normalizacao_por_caso import _criar_caso, _criar_item_pendente

GTIN_FRANGO = gtin13("789123400010")
DESC_CHURRASCO = "LINGUICA DE CARNE SUINA - AURORA - 5KG - CHURRASCO"


@pytest.fixture
def logger_mock(monkeypatch):
    mock = MagicMock()
    monkeypatch.setattr("app.workers.tasks.logger", mock)
    return mock


def _nova(indice, nome, eco=None, confianca=0.9):
    return SugestaoIA(
        indice=indice,
        descricao_original=eco,
        confianca=confianca,
        novo_produto_canonico={"nome_canonico": nome},
    )


def _compra(session, caso_id, chave, descricao, cean="SEM GTIN", emitente="COOPERATIVA CENTRAL AURORA"):
    nota = Nota(
        chave_acesso=chave, tipo=TipoNota.ENTRADA, tp_nf=1, fin_nfe=1, numero=chave[-4:].lstrip("0") or "1",
        emitente_nome=emitente, cliente_caso_id=caso_id,
    )
    session.add(nota)
    session.commit()
    item = ItemNota(
        nota_id=nota.id, numero_item=1, descricao_original=descricao, cfop="5102", cean=cean,
        ncm="16010000", unidade="PCT", quantidade=Decimal("1"),
    )
    session.add(item)
    session.commit()
    return item.id


# ----------------------------------------------------------- casamento por índice


@patch("app.workers.tasks.sugerir_normalizacao")
def test_eco_da_descricao_alterado_ainda_casa_pelo_indice(mock_sugerir, db_session_factory):
    """O caso 'LINGUICA DE CARNE SUINA - AURORA - 5KG - CHURRASCO': a IA devolve
    a descrição com hífen trocado e acento. Pelo texto o item era descartado
    em silêncio; pelo índice, casa."""
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Índice")
    item = _criar_item_pendente(s, caso.id, "1" * 44, DESC_CHURRASCO)
    item_id = item.id
    s.close()

    mock_sugerir.return_value = [
        _nova(0, "Linguiça de Carne Suína Churrasco Aurora", eco="LINGUIÇA DE CARNE SUÍNA – AURORA – 5KG – CHURRASCO")
    ]
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["sugestoes_criadas"] == 1
    assert resultado["itens_sem_resposta"] == 0
    s = db_session_factory()
    sugestao = s.query(SugestaoNormalizacao).one()
    assert sugestao.item_nota_id == item_id


@patch("app.workers.tasks.sugerir_normalizacao")
def test_indice_ausente_conta_item_sem_resposta_e_loga(mock_sugerir, db_session_factory, logger_mock):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Sem Resposta")
    _criar_item_pendente(s, caso.id, "2" * 44, "ITEM A")
    _criar_item_pendente(s, caso.id, "3" * 44, "ITEM B")
    s.close()

    mock_sugerir.return_value = [_nova(0, "Item A")]  # o índice 1 não veio
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["status"] == "ok"
    assert resultado["sugestoes_criadas"] == 1
    assert resultado["itens_sem_resposta"] == 1
    avisos = [c for c in logger_mock.warning.call_args_list if "sem sugestão aproveitável" in c.args[0]]
    assert len(avisos) == 1 and "ITEM B" in avisos[0].args


@patch("app.workers.tasks.sugerir_normalizacao")
def test_indice_duplicado_e_fora_da_faixa_sao_descartados_e_logados(mock_sugerir, db_session_factory, logger_mock):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Índice Inválido")
    _criar_item_pendente(s, caso.id, "4" * 44, "ITEM A")
    _criar_item_pendente(s, caso.id, "5" * 44, "ITEM B")
    s.close()

    mock_sugerir.return_value = [
        _nova(0, "Item A1"),
        _nova(0, "Item A2"),  # índice repetido: nenhuma das duas vale
        _nova(1, "Item B"),
        _nova(7, "Fantasma"),  # fora da faixa 0..1
    ]
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["sugestoes_criadas"] == 1
    assert resultado["itens_sem_resposta"] == 1
    s = db_session_factory()
    assert [c.nome_canonico for c in s.query(ProdutoCanonico).all()] == ["Item B"]
    mensagens = " ".join(c.args[0] for c in logger_mock.warning.call_args_list)
    assert "repetido" in mensagens and "fora da faixa" in mensagens


@patch("app.workers.tasks.sugerir_normalizacao")
def test_item_recebe_marca_ncm_unidade_e_emitente_estruturados(mock_sugerir, db_session_factory):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Estruturado")
    _compra(s, caso.id, "6" * 44, DESC_CHURRASCO, emitente="COOPERATIVA CENTRAL AURORA")
    _compra(s, caso.id, "7" * 44, "LINGUICA TIPO CALABRESA CX.15KG", emitente="FRIGORIFICO NUTRIBRAS SA")
    s.close()

    mock_sugerir.return_value = [_nova(0, "A"), _nova(1, "B")]
    normalizar_produtos_pendentes(caso.id)

    itens, _ = mock_sugerir.call_args[0]
    assert all(isinstance(i, ItemParaNormalizar) for i in itens)
    assert [i.indice for i in itens] == [0, 1]
    por_desc = {i.descricao: i for i in itens}
    churrasco = por_desc[DESC_CHURRASCO]
    assert (churrasco.marca, churrasco.ncm, churrasco.unidade, churrasco.emitente) == (
        "Aurora", "16010000", "PCT", "COOPERATIVA CENTRAL AURORA")
    # a Nutribras sem GTIN fica indeterminada (None), nunca por emitente
    assert por_desc["LINGUICA TIPO CALABRESA CX.15KG"].marca is None


# ------------------------------------------------------------------- marca


@patch("app.workers.tasks.sugerir_normalizacao")
def test_novo_canonico_recebe_a_marca_do_item(mock_sugerir, db_session_factory):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Marca Nova")
    _compra(s, caso.id, "8" * 44, DESC_CHURRASCO)
    _compra(s, caso.id, "9" * 44, "LINGUICA TIPO CALABRESA CX.15KG", emitente="FRIGORIFICO NUTRIBRAS SA")
    s.close()

    # o modelo põe a marca que quiser no nome; a marca GRAVADA é a do sistema
    def _sugerir(itens, candidatos):
        return [
            _nova(i.indice, "Linguiça Churrasco Aurora" if i.marca else "Linguiça Calabresa")
            for i in itens
        ]

    mock_sugerir.side_effect = _sugerir
    normalizar_produtos_pendentes(caso.id)

    s = db_session_factory()
    canonicos = {c.nome_canonico: c.marca for c in s.query(ProdutoCanonico).all()}
    assert canonicos == {"Linguiça Churrasco Aurora": "Aurora", "Linguiça Calabresa": None}


@patch("app.workers.tasks.sugerir_normalizacao")
def test_sugestao_para_canonico_de_outra_marca_e_descartada(mock_sugerir, db_session_factory, logger_mock):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Guarda")
    sadia = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Linguiça Toscana Sadia", marca="Sadia")
    s.add(sadia)
    s.commit()
    sadia_id = sadia.id
    _compra(s, caso.id, "a" * 44, "LINGUICA TOSCANA AURORA 5KG")
    s.close()

    mock_sugerir.return_value = [
        SugestaoIA(indice=0, confianca=0.99, produto_canonico_id=sadia_id)
    ]
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["sugestoes_criadas"] == 0
    assert resultado["sugestoes_descartadas_marca"] == 1
    s = db_session_factory()
    assert s.query(SugestaoNormalizacao).count() == 0
    assert any("marca diferente" in c.args[0] for c in logger_mock.warning.call_args_list)


@pytest.mark.parametrize(
    "marca_canonico, descricao, deve_aceitar",
    [
        ("Aurora", "LINGUICA TOSCANA AURORA 5KG", True),
        ("aurora", "LINGUICA TOSCANA AURORA 5KG", True),  # comparação normalizada
        (None, "LINGUICA TOSCANA AURORA 5KG", False),  # item com marca, canônico sem
        ("Aurora", "LINGUICA TOSCANA 5KG", False),  # item indeterminado, canônico com marca
        (None, "LINGUICA TOSCANA 5KG", True),  # ambos sem marca
    ],
)
@patch("app.workers.tasks.sugerir_normalizacao")
def test_guarda_de_marca_cobre_os_casos_com_e_sem_marca(
    mock_sugerir, db_session_factory, marca_canonico, descricao, deve_aceitar
):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Guarda Param")
    canonico = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Linguiça Toscana", marca=marca_canonico)
    s.add(canonico)
    s.commit()
    canonico_id = canonico.id
    _compra(s, caso.id, "b" * 44, descricao)
    s.close()

    mock_sugerir.return_value = [SugestaoIA(indice=0, confianca=0.9, produto_canonico_id=canonico_id)]
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["sugestoes_criadas"] == (1 if deve_aceitar else 0)
    assert resultado["sugestoes_descartadas_marca"] == (0 if deve_aceitar else 1)


@patch("app.workers.tasks.sugerir_normalizacao")
def test_nome_novo_que_colide_com_canonico_de_outra_marca_cria_o_canonico_sufixado(
    mock_sugerir, db_session_factory
):
    """A IA 'cria' um canônico cujo nome já existe com outra marca: o
    reaproveitamento por nome não contorna a guarda de marca, e o item não
    fica preso: nasce "<nome> <Marca>" com a marca do item."""
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Colisão")
    s.add(ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Linguiça Toscana", marca="Sadia"))
    s.commit()
    _compra(s, caso.id, "c" * 44, "LINGUICA TOSCANA AURORA 5KG")
    s.close()

    mock_sugerir.return_value = [_nova(0, "Linguiça Toscana")]
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["sugestoes_criadas"] == 1
    assert resultado["sugestoes_descartadas_marca"] == 0
    s = db_session_factory()
    novo = s.query(ProdutoCanonico).filter_by(nome_canonico="Linguiça Toscana Aurora").one()
    assert novo.marca == "Aurora"
    assert s.query(SugestaoNormalizacao).one().produto_canonico_sugerido_id == novo.id


@patch("app.workers.tasks.sugerir_normalizacao")
def test_colisao_com_item_sem_marca_cria_canonico_sem_marca_sufixado(mock_sugerir, db_session_factory):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Colisão Sem Marca")
    s.add(ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Linguiça Toscana", marca="Sadia"))
    s.commit()
    _compra(s, caso.id, "c" * 44, "LINGUICA TOSCANA 5KG")
    s.close()

    mock_sugerir.return_value = [_nova(0, "Linguiça Toscana")]
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["sugestoes_criadas"] == 1
    s = db_session_factory()
    novo = s.query(ProdutoCanonico).filter_by(nome_canonico="Linguiça Toscana (sem marca)").one()
    assert novo.marca is None


@patch("app.workers.tasks.sugerir_normalizacao")
def test_colisao_do_nome_sufixado_com_outra_marca_descarta_e_conta(mock_sugerir, db_session_factory):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Colisão Dupla")
    s.add(ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Linguiça Toscana", marca="Sadia"))
    s.add(ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Linguiça Toscana Aurora", marca="Perdigão"))
    s.commit()
    _compra(s, caso.id, "c" * 44, "LINGUICA TOSCANA AURORA 5KG")
    s.close()

    mock_sugerir.return_value = [_nova(0, "Linguiça Toscana")]
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["sugestoes_criadas"] == 0
    assert resultado["sugestoes_descartadas_marca"] == 1


@patch("app.workers.tasks.sugerir_normalizacao")
def test_colisao_reaproveita_o_canonico_sufixado_ja_existente_da_mesma_marca(
    mock_sugerir, db_session_factory
):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Colisão Reuso")
    s.add(ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Linguiça Toscana", marca="Sadia"))
    aurora = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Linguiça Toscana Aurora", marca="Aurora")
    s.add(aurora)
    s.commit()
    aurora_id = aurora.id
    _compra(s, caso.id, "c" * 44, "LINGUICA TOSCANA AURORA 5KG")
    s.close()

    mock_sugerir.return_value = [_nova(0, "Linguiça Toscana")]
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["sugestoes_criadas"] == 1 and resultado["produtos_canonicos_criados"] == 0
    s = db_session_factory()
    assert s.query(SugestaoNormalizacao).one().produto_canonico_sugerido_id == aurora_id


@pytest.mark.parametrize(
    "nome, marca, esperado",
    [
        ("Linguiça Toscana", "Aurora", "Linguiça Toscana Aurora"),
        ("Linguiça Toscana Aurora", "Aurora", "Linguiça Toscana Aurora (Aurora)"),
        ("Linguiça Toscana", None, "Linguiça Toscana (sem marca)"),
    ],
)
def test_nome_sufixado_e_deterministico(nome, marca, esperado):
    from app.workers.tasks import _nome_com_marca

    assert _nome_com_marca(nome, marca) == esperado


# ------------------------------------------ IA escolhendo a marca pelo nome


@patch("app.workers.tasks.sugerir_normalizacao")
def test_item_indeterminado_com_nome_novo_que_escreve_marca_e_recusado(
    mock_sugerir, db_session_factory, logger_mock
):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Marca Pelo Nome")
    _compra(s, caso.id, "1" * 44, "LINGUICA CALABRESA 5KG")  # sem marca na descrição nem GTIN
    s.close()

    mock_sugerir.return_value = [_nova(0, "Linguiça Calabresa Perdigão")]
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["sugestoes_criadas"] == 0
    assert resultado["sugestoes_descartadas_marca"] == 1
    s = db_session_factory()
    assert s.query(ProdutoCanonico).count() == 0  # nem o canônico foi criado
    assert any("recusado" in c.args[0] for c in logger_mock.warning.call_args_list)


@patch("app.workers.tasks.sugerir_normalizacao")
def test_nome_novo_com_outra_marca_que_a_do_item_e_recusado(mock_sugerir, db_session_factory):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Outra Marca")
    _compra(s, caso.id, "1" * 44, "LINGUICA CALABRESA AURORA 5KG")
    s.close()

    mock_sugerir.return_value = [_nova(0, "Linguiça Calabresa Perdigão")]
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["sugestoes_criadas"] == 0 and resultado["sugestoes_descartadas_marca"] == 1


@patch("app.workers.tasks.sugerir_normalizacao")
def test_canonico_legado_com_marca_no_nome_e_marca_nula_vale_pela_marca_do_nome(
    mock_sugerir, db_session_factory
):
    """'Carré Suíno Sadia 20kg' (marca NULL, legado) é Sadia: recusado para item
    Perdigão, aceito para item Sadia."""
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Legado")
    legado = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Carré Suíno Sadia 20kg", marca=None)
    s.add(legado)
    s.commit()
    legado_id = legado.id
    _compra(s, caso.id, "1" * 44, "CARRE SUINO PERDIGAO CX 20KG")
    _compra(s, caso.id, "2" * 44, "CARRE SUINO SADIA CX C/20 KG")
    s.close()

    def _sugerir(itens, candidatos):
        return [SugestaoIA(indice=i.indice, confianca=0.9, produto_canonico_id=legado_id) for i in itens]

    mock_sugerir.side_effect = _sugerir
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["sugestoes_criadas"] == 1
    assert resultado["sugestoes_descartadas_marca"] == 1
    s = db_session_factory()
    sugestao = s.query(SugestaoNormalizacao).one()
    item = s.get(ItemNota, sugestao.item_nota_id)
    assert item.marca == "Sadia" and sugestao.produto_canonico_sugerido_id == legado_id


# --------------------------------------------------------------- deduplicação


@patch("app.workers.tasks.sugerir_normalizacao")
def test_dedupe_por_descricao_e_marca(mock_sugerir, db_session_factory):
    """Mesma descrição 'FRG IND LINGUICA 5 KG': um item tem o GTIN de um item
    Aurora (marca Aurora), o outro não (indeterminada). São dois itens para a
    IA; os itens repetidos da mesma marca continuam colapsando em um."""
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Dedupe")
    _compra(s, caso.id, "d" * 44, "LINGUICA DE FRANGO AURORA 5KG", cean=GTIN_FRANGO)
    _compra(s, caso.id, "c" * 44, "LINGUICA DE FRANGO AURORA 5KG", cean=GTIN_FRANGO)  # 2ª nota de compra com a marca
    _compra(s, caso.id, "e" * 44, "FRG IND LINGUICA 5 KG", cean=GTIN_FRANGO)
    _compra(s, caso.id, "f" * 44, "frg ind linguica 5 kg ", cean=GTIN_FRANGO)  # mesma descrição normalizada e marca
    _compra(s, caso.id, "0" * 43 + "1", "FRG IND LINGUICA 5 KG", cean="SEM GTIN")
    s.close()

    mock_sugerir.side_effect = lambda itens, cands: [_nova(i.indice, f"Produto {i.indice}") for i in itens]
    resultado = normalizar_produtos_pendentes(caso.id)

    itens, _ = mock_sugerir.call_args[0]
    chaves = sorted(((i.descricao.strip().upper(), i.marca) for i in itens), key=lambda t: (t[0], t[1] or ""))
    assert chaves == [
        ("FRG IND LINGUICA 5 KG", None),
        ("FRG IND LINGUICA 5 KG", "Aurora"),
        ("LINGUICA DE FRANGO AURORA 5KG", "Aurora"),
    ]
    assert resultado["descricoes_unicas"] == 3
    assert resultado["itens_pendentes"] == 5
    assert resultado["sugestoes_criadas"] == 5  # um canônico por grupo, uma sugestão por item


# ----------------------------------------------- prompt, schema e mensagem à IA


def test_schema_exige_indice_e_prompt_nao_separa_por_embalagem():
    exigidos = norm._TOOL_SUGESTOES["input_schema"]["properties"]["sugestoes"]["items"]["required"]
    assert "indice" in exigidos and "descricao_original" not in exigidos

    prompt = norm._SYSTEM_PROMPT
    assert "peito de frango 1kg" not in prompt
    assert "Quantidade, peso ou volume" not in prompt
    assert "FIXA" in prompt and "Linguiça Calabresa Nutribras" in prompt
    assert "SEM marca" in prompt and "LINGUI A" in prompt


def test_sugestao_ia_exige_indice_e_nao_negativo():
    with pytest.raises(ValueError):
        SugestaoIA(confianca=0.5)
    with pytest.raises(ValueError):
        SugestaoIA(indice=-1, confianca=0.5)


def test_mensagem_enviada_a_ia_traz_indice_marca_e_marca_dos_canonicos(monkeypatch):
    capturado = {}

    def _falso(client, **kwargs):
        capturado.update(kwargs)
        bloco = SimpleNamespace(type="tool_use", input={"sugestoes": [{"indice": 1, "confianca": 0.9}]})
        return SimpleNamespace(content=[bloco], stop_reason="tool_use")

    monkeypatch.setattr(norm, "_gerar_conteudo", _falso)
    monkeypatch.setattr(norm, "_get_client", lambda: object())

    itens = [
        ItemParaNormalizar(0, "FRG IND LINGUICA 5 KG", "Aurora", "16010000", "PCT", "COOP AURORA"),
        ItemParaNormalizar(1, "LINGUICA TIPO CALABRESA CX.15KG", None, "16010000", "CX", "NUTRIBRAS SA"),
    ]
    canonicos = [
        {"id": 1, "nome_canonico": "Linguiça de Frango Aurora", "categoria": None, "marca": "Aurora"},
        {"id": 2, "nome_canonico": "Presunto", "categoria": "Frios", "marca": None},
    ]
    sugestoes = norm.sugerir_normalizacao(itens, canonicos)

    assert [s.indice for s in sugestoes] == [1]
    mensagem = "".join(b["text"] for b in capturado["messages"][0]["content"])
    assert "indice=0 | descrição: FRG IND LINGUICA 5 KG | marca: Aurora | NCM: 16010000 | unidade: PCT | emitente: COOP AURORA" in mensagem
    assert "indice=1 | descrição: LINGUICA TIPO CALABRESA CX.15KG | marca: indeterminada" in mensagem
    assert "id=1: Linguiça de Frango Aurora (marca: Aurora)" in mensagem
    assert "id=2: Presunto (marca: sem marca; categoria: Frios)" in mensagem
    assert capturado["thinking"] == {"type": "disabled"}
    assert capturado["tool_choice"] == {"type": "tool", "name": "registrar_sugestoes_normalizacao"}


# --------------------------------- nome canônico sem conservação e embalagem


def _carre(s, caso_id, chave, descricao):
    return _compra(s, caso_id, chave, descricao, emitente="BRF S.A.")


@patch("app.workers.tasks.sugerir_normalizacao")
def test_novo_congelado_vai_para_o_canonico_que_ja_existe(mock_sugerir, db_session_factory):
    """A IA propõe "Carré Suíno Congelado Sadia" como novo, mas já existe
    "Carré Suíno Sadia": a trava determinística vincula ao existente."""
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Carré")
    existente = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Carré Suíno Sadia", marca="Sadia")
    s.add(existente)
    s.commit()
    existente_id = existente.id
    _carre(s, caso.id, "1" * 44, "CARRE SUINO CONGELADO SADIA")
    _carre(s, caso.id, "2" * 44, "CARRE SUI CONG SADIA IWP")
    s.close()

    mock_sugerir.side_effect = lambda itens, candidatos: [
        _nova(i.indice, "Carré Suíno Congelado Sadia" if i.indice == 0 else "CARRE SUI CONG SADIA IWP")
        for i in itens
    ]
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["produtos_canonicos_criados"] == 0 and resultado["sugestoes_criadas"] == 2
    s = db_session_factory()
    assert s.query(ProdutoCanonico).count() == 1
    assert {sg.produto_canonico_sugerido_id for sg in s.query(SugestaoNormalizacao)} == {existente_id}


@patch("app.workers.tasks.sugerir_normalizacao")
def test_defumado_e_bisteca_criam_canonico_proprio(mock_sugerir, db_session_factory):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Defumado")
    s.add(ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Carré Suíno Sadia", marca="Sadia"))
    s.commit()
    _carre(s, caso.id, "3" * 44, "CARRE SUINO DEFUMADO SADIA")
    _carre(s, caso.id, "4" * 44, "BISTECA SUINA SADIA")
    s.close()

    nomes = {0: "Carré Suíno Defumado Sadia", 1: "Bisteca Suína Sadia"}
    mock_sugerir.side_effect = lambda itens, candidatos: [_nova(i.indice, nomes[i.indice]) for i in itens]
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["produtos_canonicos_criados"] == 2
    s = db_session_factory()
    assert {c.nome_canonico for c in s.query(ProdutoCanonico)} == {
        "Carré Suíno Sadia", "Carré Suíno Defumado Sadia", "Bisteca Suína Sadia",
    }


@patch("app.workers.tasks.sugerir_normalizacao")
def test_mesmo_lote_congelado_e_resfriado_viram_um_canonico_de_nome_limpo(mock_sugerir, db_session_factory):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Mesmo Lote")
    _carre(s, caso.id, "5" * 44, "CARRE SUINO CONGELADO SADIA")
    _carre(s, caso.id, "6" * 44, "CARRE SUINO RESF SADIA")
    s.close()

    nomes = {0: "Carré Suíno Congelado Sadia", 1: "Carré Suíno Resf Sadia"}
    mock_sugerir.side_effect = lambda itens, candidatos: [_nova(i.indice, nomes[i.indice]) for i in itens]
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["produtos_canonicos_criados"] == 1 and resultado["sugestoes_criadas"] == 2
    s = db_session_factory()
    canonico = s.query(ProdutoCanonico).one()
    assert (canonico.nome_canonico, canonico.marca) == ("Carré Suíno Sadia", "Sadia")


@patch("app.workers.tasks.sugerir_normalizacao")
def test_congelado_de_outra_marca_nao_vai_para_o_canonico_sadia(mock_sugerir, db_session_factory):
    s = db_session_factory()
    caso = _criar_caso(s, "Cliente Outra Marca")
    s.add(ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Carré Suíno Sadia", marca="Sadia"))
    s.commit()
    _carre(s, caso.id, "7" * 44, "CARRE SUINO CONGELADO SEARA")
    s.close()

    mock_sugerir.return_value = [_nova(0, "Carré Suíno Congelado Seara")]
    resultado = normalizar_produtos_pendentes(caso.id)

    assert resultado["produtos_canonicos_criados"] == 1
    s = db_session_factory()
    novo = s.query(ProdutoCanonico).filter(ProdutoCanonico.marca == "Seara").one()
    assert novo.nome_canonico == "Carré Suíno Seara"
