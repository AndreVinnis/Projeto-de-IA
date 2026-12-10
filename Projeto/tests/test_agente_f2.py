"""Elemento de desempenho do agente (Frente 2), com dados sintéticos."""

from decimal import Decimal

import pytest

from app.agente.desempenho import DecisaoItem, avaliar
from app.agente.estado import RegraVocab
from app.agente.gerador import selecionar_para_ia
from app.agente.vocabulario import aplicar_vocabulario
from app.contagem import triagem, triagem_nucleo as nucleo
from app.models.models import StatusRevisao
from tests.test_triagem_adaptador import _base, _canonico, _item, _sugestao

NCM = "10063021"
T1 = RegraVocab(12, "T1", "TIPO 1")


# -- vocabulário ------------------------------------------------------------


def test_sem_regra_usada_devolve_o_texto_intacto():
    assert aplicar_vocabulario("Arroz  Branco, 1,5KG", [T1]) == ("Arroz  Branco, 1,5KG", ())


def test_preserva_o_texto_que_nao_substituiu():
    assert aplicar_vocabulario("Fgo. Cong, 1,5KG (cx)", [RegraVocab(1, "FGO", "FRANGO")]) == (
        "FRANGO. Cong, 1,5KG (cx)", (1,),
    )


def test_compara_sem_acento_nem_caixa():
    regra = RegraVocab(1, "PAO FR", "PAO FRANCES")
    assert aplicar_vocabulario("pão fr. 50g", [regra]) == ("PAO FRANCES. 50g", (1,))


def test_sequencia_mais_longa_primeiro():
    regras = [RegraVocab(1, "LING", "LINGUICA"), RegraVocab(2, "LING TOSC", "LINGUICA TOSCANA")]
    assert aplicar_vocabulario("LING TOSC SADIA", regras) == ("LINGUICA TOSCANA SADIA", (2,))


def test_nao_encadeia_regras():
    regras = [RegraVocab(1, "A1", "B1"), RegraVocab(2, "B1", "C1")]
    assert aplicar_vocabulario("A1 B1", regras) == ("B1 C1", (1, 2))


def test_so_palavra_inteira():
    assert aplicar_vocabulario("ARROZ T10 XT1", [T1]) == ("ARROZ T10 XT1", ())


def test_origem_repetida_vence_o_menor_id():
    regras = [RegraVocab(9, "T1", "OUTRO"), T1]
    assert aplicar_vocabulario("T1", [*regras]) == ("OUTRO", (9,))
    assert aplicar_vocabulario("T1", [*regras, RegraVocab(3, "T1", "TERCEIRO")]) == ("TERCEIRO", (3,))


@pytest.mark.parametrize("descricao", ["ARROZ T1 KG", "ARROZ T1 X 5KG"])
def test_numero_do_destino_nao_vira_embalagem(descricao):
    reescrita, _ = aplicar_vocabulario(descricao, [T1])
    chave = nucleo.chave_de_triagem(reescrita, None, *triagem.listas_do_fiscalis())
    assert "1" in chave.split()


@pytest.mark.parametrize("descricao,termo", [
    ("ARROZ TP 1 KG", ("TP", "TIPO")),  # o 1 veio do texto, não do destino
    ("ARZ TIPO 1 PCT", ("ARZ", "ARROZ")),
])
def test_numero_depois_de_tipo_nao_vira_embalagem(descricao, termo):
    reescrita, _ = aplicar_vocabulario(descricao, [RegraVocab(1, *termo)])
    chave = nucleo.chave_de_triagem(reescrita, None, *triagem.listas_do_fiscalis())
    assert chave == "ARROZ TIPO 1"


def test_peso_depois_de_abreviacao_continua_embalagem():
    assert aplicar_vocabulario("FGO 5 KG", [RegraVocab(1, "FGO", "FRANGO")])[0] == "FRANGO 5 KG"


@pytest.mark.parametrize("descricao", ["ARROZ T 1,5KG", "ARROZ T 1.5 KG"])
def test_nao_casa_com_parte_de_um_decimal(descricao):
    assert aplicar_vocabulario(descricao, [RegraVocab(1, "T 1", "TIPO 1")]) == (descricao, ())


# -- desempenho -------------------------------------------------------------


def _contexto(historico=(), canonicos=(), recusas=(), ncm=NCM):
    """historico: (descricao, canonico_id); canonicos: (id, nome)."""
    listas = triagem.listas_do_fiscalis()
    grupos = tuple(
        nucleo.GrupoHistorico(
            nucleo.normalizar(d), nucleo.chave_de_triagem(d, None, *listas), "", ncm, c, 1,
        )
        for d, c in historico
    )
    return nucleo.ContextoTriagem(
        grupos,
        tuple(
            nucleo.CanonicoTriagem(i, nome, None, frozenset({NCM[:4]}), 1) for i, nome in canonicos
        ),
        frozenset((nucleo.normalizar(d), "", c) for d, c in recusas),
        *listas,
    )


def _avaliar(descricao, contexto, regras=(T1,), ncm=NCM):
    return avaliar([nucleo.ItemTriagem(1, descricao, None, ncm)], contexto, regras)[1]


ARROZ = (7, "Arroz Branco Tipo 1")


def test_sim_exato_nao_usa_o_vocabulario():
    contexto = _contexto([("ARROZ BRANCO T1", 7)], [ARROZ])
    decisao = _avaliar("ARROZ BRANCO T1", contexto)
    assert (decisao.resolvido_por, decisao.canonico_id, decisao.confianca, decisao.regras_aplicadas) == (
        "sim_exato", 7, Decimal("0.9900"), (),
    )


def test_resolve_pelo_vocabulario():
    decisao = _avaliar("ARROZ BRANCO T1", _contexto(canonicos=[ARROZ]))
    assert (decisao.resolvido_por, decisao.classe, decisao.canonico_id) == ("vocabulario", "TALVEZ_SIM", 7)
    assert decisao.confianca == Decimal("0.9500")
    assert decisao.regras_aplicadas == (12,)
    assert decisao.motivo == "Vocabulário: T1 → TIPO 1 (regra #12); mesmo nome de produto já validado"


def test_t1_kg_nao_casa_com_o_tipo_2():
    """Sem o separador, "ARROZ TIPO 1 KG" teria a chave "ARROZ TIPO", a mesma
    do histórico do Tipo 2."""
    contexto = _contexto([("ARROZ TIPO 2 KG", 8)], [(8, "Arroz Tipo 2")])
    assert _avaliar("ARROZ T1 KG", contexto).resolvido_por is None
    contexto = _contexto([("ARROZ TIPO 2 KG", 8)], [(8, "Arroz Tipo 2"), (7, "Arroz Tipo 1")])
    assert _avaliar("ARROZ T1 KG", contexto).canonico_id == 7


def test_sem_regra_nao_ha_segunda_passada():
    """TALVEZ_SIM na descrição original continua indo para a IA."""
    decisao = _avaliar("ARROZ BRANCO TIPO 1", _contexto(canonicos=[ARROZ]), regras=())
    assert (decisao.classe, decisao.resolvido_por, decisao.canonico_id, decisao.confianca) == (
        "TALVEZ_SIM", None, None, None,
    )


@pytest.mark.parametrize("contexto", [
    # trava 4: o histórico da descrição aponta dois canônicos
    _contexto([("ARROZ BRANCO T1", 7), ("ARROZ BRANCO T1", 8)], [ARROZ, (8, "Outro")]),
    # trava 5: canônico do histórico não está no contexto
    _contexto([("ARROZ BRANCO T1", 99)], [ARROZ]),
    # trava 6: a pessoa recusou o canônico do histórico
    _contexto([("ARROZ BRANCO T1", 8)], [ARROZ, (8, "Outro")], recusas=[("ARROZ BRANCO T1", 8)]),
])
def test_conflito_humano_nao_tem_segunda_passada(contexto):
    decisao = _avaliar("ARROZ BRANCO T1", contexto)
    assert (decisao.classe, decisao.resolvido_por, decisao.canonico_id) == ("TALVEZ_NAO", None, None)


def test_recusa_da_descricao_original_vale_para_a_reescrita():
    contexto = _contexto(canonicos=[ARROZ], recusas=[("ARROZ BRANCO T1", 7)])
    assert _avaliar("ARROZ BRANCO T1", contexto).resolvido_por is None


@pytest.mark.parametrize("descricao,ncm_do_historico", [
    ("FG CG", NCM),  # descrição genérica: o núcleo para antes do histórico
    ("ARROZ BRANCO T1", "10064000"),  # mesmo grupo, outro NCM
])
def test_vinculo_humano_em_outro_canonico_pesa_mais_que_o_vocabulario(descricao, ncm_do_historico):
    contexto = _contexto([(descricao, 9)], [ARROZ, (9, "Frango")], ncm=ncm_do_historico)
    regras = (T1, RegraVocab(13, "FG CG", "ARROZ BRANCO TIPO 1"))
    assert _avaliar(descricao, contexto, regras).resolvido_por is None
    # sem o vínculo contrário, a mesma regra resolve
    assert _avaliar(descricao, _contexto(canonicos=[ARROZ]), regras).canonico_id == 7


@pytest.mark.parametrize("ncm", ["02031900", "", "00000000"])
def test_ncm_incompativel_ou_incompleto_vai_para_a_ia(ncm):
    assert _avaliar("ARROZ BRANCO T1", _contexto(canonicos=[ARROZ]), ncm=ncm).resolvido_por is None


# -- gerador ----------------------------------------------------------------


def _decisao(item_id, resolvido_por):
    return DecisaoItem(item_id, "SIM", 7, "m", None, resolvido_por, ())


def test_selecao_para_a_ia():
    itens = {"a": [1, 2], "b": [3]}
    decisoes = {1: _decisao(1, "sim_exato"), 2: _decisao(2, None), 3: _decisao(3, "vocabulario")}
    assert selecionar_para_ia(itens, decisoes, "ativo") == {"a": [2]}
    assert selecionar_para_ia(itens, decisoes, "sombra") == itens
    assert selecionar_para_ia(itens, {}, "ativo") == itens


# -- D6: o histórico não aprende com a própria regra ------------------------


@pytest.mark.parametrize("origem,status,sugeriu_o_vinculo,conta", [
    ("regra", StatusRevisao.CONFIRMADO, True, False),
    ("regra", StatusRevisao.CONFIRMADO, False, True),  # corrigida pela pessoa
    ("regra", StatusRevisao.PENDENTE, True, True),  # vínculo feito à mão
    ("ia", StatusRevisao.CONFIRMADO, True, True),
])
def test_historico_sem_o_que_a_regra_confirmou(
    db_session_factory, origem, status, sugeriu_o_vinculo, conta,
):
    with db_session_factory() as db:
        d = _base(db)
        vinculado = _canonico(db, d["a"], "Arroz Branco", None)
        outro = _canonico(db, d["a"], "Feijão Preto", None)
        item = _item(db, d["na"], "ARROZ BRANCO", ncm=NCM, canonico=vinculado)
        _sugestao(db, item, vinculado if sugeriu_o_vinculo else outro, status, origem=origem)

        contexto = triagem.carregar_contexto(db, d["a"].id)

    assert bool(contexto.historico) is conta
