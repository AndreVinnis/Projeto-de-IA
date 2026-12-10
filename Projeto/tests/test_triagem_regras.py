"""Expectativas literais do contrato, independentes do gerador do JSON."""

from dataclasses import asdict, replace
from decimal import Decimal

from app.contagem import triagem_nucleo as nucleo
from tests.test_triagem_nucleo import CASOS, contexto_do_json


# Número, nome, classe, canônico, trava, itens históricos, motivo literal.
REGRAS = (
    (1, "sim_exato", "SIM", 1, None, 3,
     'Mesma descrição, marca e NCM 02031900 já vinculados por você a "Carré Suíno Sadia" em 3 itens.'),
    (2, "marca_diferente", "TALVEZ_SIM", 1, None, 0, "mesmo nome de produto já validado"),
    (3, "com_marca_x_sem_marca", "TALVEZ_SIM", 6, None, 0, "mesmo nome de produto já validado"),
    (4, "ncm_diferente", "TALVEZ_SIM", 1, None, 0, "mesmo nome de produto já validado"),
    (5, "ncm_ausente", "TALVEZ_NAO", None, 1, 0, "sem NCM completo"),
    (6, "ncm_zeros", "TALVEZ_NAO", None, 1, 0, "sem NCM completo"),
    (7, "ncm_nao_ascii", "TALVEZ_NAO", None, 1, 0, "sem NCM completo"),
    (8, "so_marca", "TALVEZ_NAO", None, 2, 0, "descrição genérica"),
    (9, "carne_suina", "TALVEZ_NAO", None, 2, 0, "descrição genérica"),
    (10, "historico_dividido", "TALVEZ_NAO", None, 4, 2, "vinculada a canônicos diferentes"),
    (11, "canonico_apagado", "TALVEZ_NAO", 99, 5, 2, "canônico inexistente no caso"),
    (12, "canonico_outra_marca", "TALVEZ_NAO", 2, 5, 1, "canônico de outra marca"),
    (13, "canonico_recusado", "TALVEZ_NAO", 10, 6, 1,
     'você rejeitou ou corrigiu "Filé de Peito Sadia" para esta descrição'),
    (14, "sim_linguica_defumada", "SIM", 3, None, 2,
     'Mesma descrição, marca e NCM 16010000 já vinculados por você a "Linguiça Defumada Sadia" em 2 itens.'),
    (15, "talvez_sim_tamanho", "TALVEZ_SIM", 1, None, 0, "mesmo nome de produto já validado"),
    (16, "talvez_sim_conservacao", "TALVEZ_SIM", 1, None, 0, "mesmo nome de produto já validado"),
    (17, "coxa_x_sobrecoxa", "TALVEZ_NAO", None, None, 0, "palavra em comum com produto validado"),
    (18, "carre_x_lombo", "NAO", None, None, 0, "sem precedente"),
    (19, "coxa_x_coxao", "NAO", None, None, 0, "sem precedente"),
    (20, "carre_x_temperado", "TALVEZ_NAO", None, None, 0, "palavra em comum com produto validado"),
    (21, "divergentes_no_historico", "TALVEZ_NAO", None, None, 0, "candidatos divergentes"),
    (22, "divergentes_historico_x_nome", "TALVEZ_NAO", None, None, 0, "candidatos divergentes"),
    (23, "candidato_outro_ncm", "TALVEZ_NAO", 1, None, 0,
     "candidato sem a mesma marca, recusado ou de outro NCM"),
    (24, "candidato_recusado", "TALVEZ_NAO", 10, None, 0,
     "candidato sem a mesma marca, recusado ou de outro NCM"),
    (25, "marca_fora_da_lista", "NAO", None, None, 0, "sem precedente"),
    (26, "marcas_em_conflito", "TALVEZ_NAO", None, 2, 0, "descrição genérica"),
    (27, "codigos_sem_letras", "TALVEZ_NAO", None, 2, 0, "descrição genérica"),
    (28, "carre_x_bisteca", "TALVEZ_SIM", 5, None, 0, "mesmo nome de produto já validado"),
    (29, "sim_marca_propria", "SIM", 2, None, 1,
     'Mesma descrição, marca e NCM 02031900 já vinculados por você a "Carré Suíno Seara" em 1 item.'),
    (30, "sim_um_item", "SIM", 4, None, 1,
     'Mesma descrição, marca e NCM 02071400 já vinculados por você a "Coxa de Frango Sadia" em 1 item.'),
    (31, "talvez_sim_so_historico", "TALVEZ_SIM", 4, None, 0, "mesmo nome de produto já validado"),
)


def test_regras_e_json_conferem_com_contrato_literal():
    contexto = contexto_do_json(CASOS["triar"]["contextos"]["padrao"])
    assert len(REGRAS) == len(CASOS["triar"]["casos"]) == 31
    for numero, nome, classe, canonico_id, trava, itens, motivo in REGRAS:
        caso = CASOS["triar"]["casos"][numero - 1]
        assert caso["nome"] == nome
        assert caso["item"]["id"] == 100 + numero
        resultado = nucleo.triar(nucleo.ItemTriagem(**caso["item"]), contexto)
        esperado = {
            "classe": classe, "canonico_id": canonico_id, "trava": trava,
            "itens_historico": itens, "motivo": motivo,
            "confianca": "0.9900" if classe == "SIM" else None,
        }
        if classe == "SIM":
            assert isinstance(resultado.confianca, Decimal)
            assert resultado.confianca == Decimal("0.9900")
        else:
            assert resultado.confianca is None
        obtido = {**asdict(resultado), "confianca":
                  str(resultado.confianca) if resultado.confianca is not None else None}
        assert obtido == esperado, nome
        assert caso["esperado"] == esperado, nome


def test_ncm_exige_oito_digitos_ascii_e_nao_zeros():
    for ncm in (None, "", "00000000", "0203190", "020319000", "02031900\n", " 02031900", "０２０３１９００"):
        assert not nucleo.ncm_completo(ncm), ncm
    assert nucleo.ncm_completo("02031900")


def test_motivos_sim_e_recusa_limitados_a_500_caracteres():
    contexto = contexto_do_json(CASOS["triar"]["contextos"]["padrao"])
    canonicos = tuple(replace(c, nome="Produto Sintético " * 60) for c in contexto.canonicos)
    longo = replace(contexto, canonicos=canonicos)
    for numero in (1, 13):
        item = nucleo.ItemTriagem(**CASOS["triar"]["casos"][numero - 1]["item"])
        resultado = nucleo.triar(item, longo)
        assert len(resultado.motivo) == 500
        assert resultado.classe == ("SIM" if numero == 1 else "TALVEZ_NAO")
