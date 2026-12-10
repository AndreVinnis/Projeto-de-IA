"""
Fase 4 (B3): `atribuir_marcas` grava marca, origem e evidência em cada item do
caso, de forma determinística e idempotente. O índice GTIN -> marca só aprende
com itens de COMPRA de notas não canceladas; emitente e prefixo GS1 nunca
decidem a marca.
"""

from datetime import datetime
from decimal import Decimal

from app.contagem.motor import atribuir_marcas, recalcular_contagem
from tests.fixtures.auditoria.gerar import gtin13
from tests.test_contagem_motor import (
    OUTRO_FORNECEDOR,
    _caso,
    _compra,
    _devolucao,
)

GTIN_FRANGO = gtin13("789123400010")
# mesmo prefixo GS1 (78912340) e outro produto: não pode herdar a marca do GTIN_FRANGO
GTIN_PREFIXO_PARECIDO = gtin13("789123400027")


def _item(descricao, cean="SEM GTIN", **extra):
    return dict(descricao_original=descricao, quantidade=Decimal("10"), cean=cean, **extra)


def _marca(session, nota):
    session.expire_all()
    i = nota.itens_criados[0]
    session.refresh(i)
    return i.marca, i.marca_origem, i.marca_evidencia


def test_frango_sem_marca_herda_aurora_pelo_gtin_completo(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    escreve = _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 5KG", GTIN_FRANGO)], numero="90001",
                      emitente=OUTRO_FORNECEDOR)
    outra = _compra(s, caso, [_item("LINGUICA FRANGO AURORA 5KG", GTIN_FRANGO)], numero="90002",
                    emitente=OUTRO_FORNECEDOR)
    sem_marca = _compra(s, caso, [_item("FRG IND LINGUICA 5 KG", GTIN_FRANGO)], numero="80001")
    atribuir_marcas(s, caso.id)
    s.commit()

    assert _marca(s, escreve)[:2] == ("Aurora", "descricao")
    assert _marca(s, outra)[:2] == ("Aurora", "descricao")
    marca, origem, evidencia = _marca(s, sem_marca)
    assert (marca, origem) == ("Aurora", "gtin")
    assert evidencia.startswith(f"GTIN {GTIN_FRANGO} igual ao de 2 notas de compra que escrevem a marca (ex.: ")
    assert f"NF 90001 item 1 (chave {escreve.chave_acesso})" in evidencia


def test_nutribras_fica_indeterminada_mesmo_com_gtin_de_prefixo_parecido(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [_item("LINGUICA CALABRESA PERDIGAO CX 18KG", GTIN_FRANGO)], numero="1")
    nutribras = _compra(s, caso, [_item("LINGUICA TIPO CALABRESA CX.15KG", GTIN_PREFIXO_PARECIDO)],
                        numero="2", emitente=OUTRO_FORNECEDOR)
    atribuir_marcas(s, caso.id)
    s.commit()
    marca, origem, _ = _marca(s, nutribras)
    assert (marca, origem) == (None, "indeterminada")


def test_nota_cancelada_nao_alimenta_o_indice(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 5KG", GTIN_FRANGO)], numero="1", cancelada=True)
    sem_marca = _compra(s, caso, [_item("FRG IND LINGUICA 5 KG", GTIN_FRANGO)], numero="2")
    atribuir_marcas(s, caso.id)
    s.commit()
    assert _marca(s, sem_marca)[:2] == (None, "indeterminada")


def test_devolucao_nao_alimenta_o_indice(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [_item("FRG IND LINGUICA 5 KG", GTIN_FRANGO)], numero="1")
    _devolucao(s, caso, [_item("LINGUICA DE FRANGO AURORA 5KG", GTIN_FRANGO)], refs=[compra.chave_acesso],
               numero="2")
    atribuir_marcas(s, caso.id)
    s.commit()
    assert _marca(s, compra)[:2] == (None, "indeterminada")


def test_emitente_nao_decide_a_marca_aurora_vendendo_nobre(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    # emitente fictício "da Aurora"; a descrição escreve Nobre
    nota = _compra(s, caso, [_item("LINGUICA TOSCANA NOBRE 5KG")], numero="1")
    atribuir_marcas(s, caso.id)
    s.commit()
    assert _marca(s, nota)[:2] == ("Nobre", "descricao")


def test_atribuir_marcas_e_idempotente_e_so_toca_no_que_mudou(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 5KG", GTIN_FRANGO)], numero="1")
    _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 1KG", GTIN_FRANGO)], numero="1b")
    _compra(s, caso, [_item("FRG IND LINGUICA 5 KG", GTIN_FRANGO)], numero="2")
    _compra(s, caso, [_item("PRESUNTO")], numero="3")
    primeiro = atribuir_marcas(s, caso.id)
    s.commit()
    segundo = atribuir_marcas(s, caso.id)
    assert primeiro["alterados"] == 4 and segundo["alterados"] == 0
    assert (segundo["descricao"], segundo["gtin"], segundo["indeterminada"]) == (2, 1, 1)


def test_evidencia_e_cortada_em_500_caracteres(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    muitos_codigos = " ".join(f"X{n}" for n in range(300))
    nota = _compra(s, caso, [_item("PRESUNTO", f"{muitos_codigos}")], numero="1")
    atribuir_marcas(s, caso.id)
    s.commit()
    _, _, evidencia = _marca(s, nota)
    assert len(evidencia) == 500


def test_recalcular_contagem_atribui_as_marcas_no_inicio(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    nota = _compra(s, caso, [_item("LINGUICA CALABRESA SADIA")], numero="1",
                   data=datetime(2021, 8, 1))
    assert nota.itens_criados[0].marca_origem is None
    recalcular_contagem(s, caso.id)
    s.commit()
    assert _marca(s, nota)[:2] == ("Sadia", "descricao")


# ------------------------------------------- mínimo de notas, conflito e NOBRE


def test_uma_unica_nota_de_compra_nao_ensina_a_marca(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 5KG", GTIN_FRANGO),
                      _item("LINGUICA DE FRANGO AURORA 1KG", GTIN_FRANGO)], numero="1")  # 2 itens, 1 nota
    sem_marca = _compra(s, caso, [_item("FRG IND LINGUICA 5 KG", GTIN_FRANGO)], numero="2")
    atribuir_marcas(s, caso.id)
    s.commit()
    assert _marca(s, sem_marca)[:2] == (None, "indeterminada")


def _alertas_do(session, nota):
    from tests.test_contagem_motor import _alertas, _contagem

    return _alertas(_contagem(session, nota.itens_criados[0]))


def test_conflito_vindo_de_nota_que_nao_e_compra_gera_alerta_e_nao_anula(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 5KG", GTIN_FRANGO)], numero="1")
    _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 1KG", GTIN_FRANGO)], numero="2")
    sem_marca = _compra(s, caso, [_item("FRG IND LINGUICA 5 KG", GTIN_FRANGO)], numero="3")
    # devolução (não é compra) escrevendo OUTRA marca no mesmo GTIN
    divergente = _devolucao(s, caso, [_item("LINGUICA DE FRANGO SEARA 5KG", GTIN_FRANGO)],
                            refs=["9" * 44], numero="4")
    recalcular_contagem(s, caso.id)
    s.commit()

    # não anulou a dedução: o item sem marca continua Aurora pelo GTIN
    assert _marca(s, sem_marca)[:2] == ("Aurora", "gtin")
    # o item divergente mantém a marca da própria descrição e ganha o alerta
    assert _marca(s, divergente)[:2] == ("Seara", "descricao")
    assert (
        f"GTIN {GTIN_FRANGO} aparece como Aurora em 2 notas de compra, mas a descrição escreve Seara"
        in _alertas_do(s, divergente)
    )
    # quem não diverge não ganha alerta
    assert not any("aparece como" in a for a in _alertas_do(s, sem_marca))


def test_duas_compras_com_marcas_diferentes_anulam_a_deducao(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 5KG", GTIN_FRANGO)], numero="1")
    _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 1KG", GTIN_FRANGO)], numero="2")
    _compra(s, caso, [_item("LINGUICA DE FRANGO SEARA 5KG", GTIN_FRANGO)], numero="3")
    sem_marca = _compra(s, caso, [_item("FRG IND LINGUICA 5 KG", GTIN_FRANGO)], numero="4")
    atribuir_marcas(s, caso.id)
    s.commit()
    assert _marca(s, sem_marca)[:2] == (None, "indeterminada")


def test_casos_nobre_e_mortadela_da_aurora_nao_vira_aurora(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    mortadela = _compra(s, caso, [_item("MORTADELA NOBRE")], numero="1")  # emitida pelo fornecedor padrão
    corte = _compra(s, caso, [_item("CORTE NOBRE")], numero="2")
    carnes = _compra(s, caso, [_item("CARNES NOBRES")], numero="3")
    atribuir_marcas(s, caso.id)
    s.commit()
    assert _marca(s, mortadela)[:2] == ("Nobre", "descricao")
    assert _marca(s, corte)[:2] == (None, "indeterminada")
    assert _marca(s, carnes)[:2] == (None, "indeterminada")


def test_gtin_14_de_caixa_ensina_a_marca_ao_gtin_13_da_unidade(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [_item("CARRE SUINO SADIA CX", "27893000018772")], numero="1")
    _compra(s, caso, [_item("CARRE SUINO SADIA CX", "17893000018775")], numero="2")
    unidade = _compra(s, caso, [_item("CARRE SUI CONG IWP PVAR SD", "7893000018778")], numero="3")
    atribuir_marcas(s, caso.id)
    s.commit()
    marca, origem, evidencia = _marca(s, unidade)
    assert (marca, origem) == ("Sadia", "gtin")
    assert "abreviação 'SD' confirmada pelo GTIN" in evidencia


# ------------------------------------------------ operação negada não ensina marca


def _negar(s, caso, nota, tipo="210240", **extra):
    from app.models.models import EventoNFe

    s.add(EventoNFe(cliente_caso_id=caso.id, chave_acesso=nota.chave_acesso, tipo_evento=tipo,
                    protocolo="1", cstat="135", tp_amb="1", **extra))
    s.commit()


def test_compra_negada_nao_ensina_a_marca_pelo_gtin(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 5KG", GTIN_FRANGO)], numero="1")
    negada = _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 1KG", GTIN_FRANGO)], numero="2")
    sem_marca = _compra(s, caso, [_item("FRG IND LINGUICA 5 KG", GTIN_FRANGO)], numero="3")
    _negar(s, caso, negada)

    # caminho da normalização (sem índice): só 1 nota válida, não basta
    atribuir_marcas(s, caso.id)
    s.commit()
    assert _marca(s, sem_marca)[:2] == (None, "indeterminada")
    # caminho do recálculo: mesmo resultado
    recalcular_contagem(s, caso.id)
    s.commit()
    assert _marca(s, sem_marca)[:2] == (None, "indeterminada")


def test_compra_negada_que_nao_e_registrada_continua_ensinando(db_session_factory):
    from app.models.models import EventoNFe

    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 5KG", GTIN_FRANGO)], numero="1")
    pedido = _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 1KG", GTIN_FRANGO)], numero="2")
    sem_marca = _compra(s, caso, [_item("FRG IND LINGUICA 5 KG", GTIN_FRANGO)], numero="3")
    s.add(EventoNFe(cliente_caso_id=caso.id, chave_acesso=pedido.chave_acesso, tipo_evento="210240",
                    protocolo="1", cstat="", tp_amb="1"))
    s.commit()
    atribuir_marcas(s, caso.id)
    s.commit()
    assert _marca(s, sem_marca)[:2] == ("Aurora", "gtin")


def test_nota_210220_com_outra_marca_nao_anula_a_deducao_legitima(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 5KG", GTIN_FRANGO)], numero="1")
    _compra(s, caso, [_item("LINGUICA DE FRANGO AURORA 1KG", GTIN_FRANGO)], numero="2")
    negada = _compra(s, caso, [_item("LINGUICA DE FRANGO SEARA 5KG", GTIN_FRANGO)], numero="3")
    sem_marca = _compra(s, caso, [_item("FRG IND LINGUICA 5 KG", GTIN_FRANGO)], numero="4")
    _negar(s, caso, negada, tipo="210220")

    atribuir_marcas(s, caso.id)
    s.commit()
    assert _marca(s, sem_marca)[:2] == ("Aurora", "gtin")
    recalcular_contagem(s, caso.id)
    s.commit()
    assert _marca(s, sem_marca)[:2] == ("Aurora", "gtin")
