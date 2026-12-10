"""Compara as funções com a referência capturada antes da extração do núcleo."""

import json
from itertools import product
from pathlib import Path

import pytest

from app.contagem.marca import normalizar_texto
from app.contagem.nome_canonico import (
    agrupar_canonicos,
    chave_nome_canonico,
    chave_sem_duvida,
    limpar_nome_canonico,
    limpar_nome_embalagem,
    termos_em_duvida,
)
from tests.gerar_golden_nome_canonico import CORPUS, MARCAS


GOLDEN = json.loads(
    (Path(__file__).parent / "fixtures" / "nome_canonico_golden.json").read_text(encoding="utf-8")
)


def test_golden_cobre_corpus_e_produto_cartesiano():
    assert [caso["nome"] for caso in GOLDEN["nomes"]] == list(CORPUS)
    assert [(caso["nome"], caso["marca"]) for caso in GOLDEN["chaves"]] == list(product(CORPUS, MARCAS))


def test_corpus_preserva_literais_obrigatorios_do_plan():
    literais = (
        "12 X 500 G", "5,5 KG", "C/20", "C/ OSSO", "CARRE SUI CONG SADIA IWP",
        "CORTE NOBRE", "LINGUICA NOBRE", "PIF PAF", "Nº 1", "½ KG", "SADIA",
        "CONG IWP 20KG", "CARNE SUINA SADIA", "PIFPAF", "LINHA NOBRE",
        "PECA NOBRE FRANGO", "Linguiça Toscana (sem marca)", "carré suíno 5kg", "Marca Teste",
    )
    assert set(literais) <= set(CORPUS)


@pytest.mark.parametrize("caso", GOLDEN["nomes"], ids=lambda caso: repr(caso["nome"]))
def test_normalizacao_e_limpeza_conferem_com_golden(caso):
    nome = caso["nome"]
    assert normalizar_texto(nome) == caso["normalizar_texto"]
    assert limpar_nome_embalagem(nome) == caso["limpar_nome_embalagem"]
    assert limpar_nome_canonico(nome) == caso["limpar_nome_canonico"]
    termos = termos_em_duvida(nome)
    assert isinstance(termos, set)
    assert sorted(termos) == caso["termos_em_duvida"]


@pytest.mark.parametrize(
    "caso", GOLDEN["chaves"], ids=lambda caso: repr((caso["nome"], caso["marca"]))
)
def test_chaves_conferem_com_golden(caso):
    assert chave_nome_canonico(caso["nome"], caso["marca"]) == tuple(caso["chave_nome_canonico"])
    assert chave_sem_duvida(caso["nome"], caso["marca"]) == tuple(caso["chave_sem_duvida"])


def test_agrupamento_confere_com_golden():
    canonicos = [
        {"id": i, "nome_canonico": caso["nome"], "marca": caso["marca"]}
        for i, caso in enumerate(GOLDEN["chaves"], start=1)
    ]
    grupos = agrupar_canonicos(canonicos)
    assert all(isinstance(grupo, list) for grupo in grupos)
    assert grupos == GOLDEN["agrupar_canonicos"]


def test_normalizar_none_confere_com_golden():
    assert normalizar_texto(None) == GOLDEN["bordas"]["normalizar_texto_none"]


def test_marca_vazia_confere_com_golden():
    caso = GOLDEN["bordas"]["chave_marca_vazia"]
    assert caso["marca"] == ""
    assert chave_nome_canonico(caso["nome"], caso["marca"]) == tuple(caso["chave_nome_canonico"])
    assert chave_sem_duvida(caso["nome"], caso["marca"]) == tuple(caso["chave_sem_duvida"])


def test_agrupamento_sem_campo_marca_confere_com_golden():
    bordas = GOLDEN["bordas"]
    assert any("marca" not in canonico for canonico in bordas["canonicos_sem_marca"])
    grupos = agrupar_canonicos(bordas["canonicos_sem_marca"])
    assert all(isinstance(grupo, list) for grupo in grupos)
    assert grupos == bordas["agrupar_canonicos_sem_marca"]
