"""Contrato portátil do núcleo: casos sintéticos, versão, hash e imports."""

import ast
import builtins
import hashlib
import json
import os
import runpy
import sys
import subprocess
import unicodedata
from dataclasses import asdict, replace
from decimal import Decimal
from pathlib import Path

from app.contagem import triagem_nucleo as nucleo
from tests import gerar_triagem_nucleo_casos as gerador


CASOS = json.loads(
    (Path(__file__).parent / "fixtures" / "triagem_nucleo_casos.json").read_text(encoding="utf-8")
)
ARQUIVO_NUCLEO = Path(nucleo.__file__)


def test_versao_e_hash_conferem_com_json():
    assert nucleo.VERSAO_NUCLEO == CASOS["versao_nucleo"]
    conteudo = ARQUIVO_NUCLEO.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(conteudo).hexdigest() == CASOS["sha256_nucleo"]


def test_constantes_conferem_com_json():
    for nome, esperado in CASOS["constantes"].items():
        resultado = getattr(nucleo, nome)
        assert isinstance(resultado, set), nome
        assert resultado == set(esperado), nome
    assert nucleo.ABREVIACOES == CASOS["abreviacoes"]


def test_normalizar_confere_com_json():
    for caso in CASOS["normalizar"]:
        assert nucleo.normalizar(caso["entrada"]) == caso["esperado"], caso


def test_tokens_conferem_com_json():
    for caso in CASOS["tokens"]:
        assert nucleo.tokens(caso["entrada"]) == caso["esperado"], caso


def test_contem_sequencia_confere_com_json():
    for caso in CASOS["contem_sequencia"]:
        resultado = nucleo.contem_sequencia(caso["descricao"], caso["trecho"])
        assert resultado is caso["esperado"], caso


def test_limpeza_e_duvidas_conferem_com_json():
    for caso in CASOS["nomes"]:
        nome = caso["nome"]
        assert nucleo.limpar_nome_embalagem(nome) == caso["limpar_nome_embalagem"], caso
        assert nucleo.limpar_nome(nome) == caso["limpar_nome"], caso
        termos = nucleo.termos_em_duvida(nome)
        assert isinstance(termos, set), caso
        assert termos == set(caso["termos_em_duvida"]), caso


def test_sequencias_da_marca_aceitam_iteraveis_e_aliases_congelados():
    for caso in CASOS["sequencias_da_marca"]:
        pares = tuple((marca, tuple(aliases)) for marca, aliases in caso["aliases_por_marca"])
        esperado = [tuple(seq) for seq in caso["esperado"]]
        for entrada in (dict(pares).items(), pares, iter(pares)):
            resultado = nucleo.sequencias_da_marca(caso["marca"], entrada)
            assert isinstance(resultado, list), caso
            assert resultado == esperado, caso


def test_chave_aceita_sequencias_e_colecoes_sem_modifica_las():
    for caso in CASOS["chave"]:
        parametros = caso["entrada"]
        for congeladas in (False, True):
            entrada = dict(parametros)
            sequencias = [tuple(seq) for seq in parametros["sequencias_marca"]]
            entrada["sequencias_marca"] = tuple(sequencias) if congeladas else sequencias
            colecao = frozenset if congeladas else set
            entrada["palavras_comuns"] = colecao(parametros["palavras_comuns"])
            entrada["antes_de_palavra_comum"] = colecao(parametros["antes_de_palavra_comum"])
            assert nucleo.chave(**entrada) == caso["esperado"], caso
            assert list(entrada["sequencias_marca"]) == [
                tuple(seq) for seq in parametros["sequencias_marca"]
            ], caso
            assert entrada["palavras_comuns"] == set(parametros["palavras_comuns"]), caso
            assert entrada["antes_de_palavra_comum"] == set(parametros["antes_de_palavra_comum"]), caso


def _violacoes_do_nucleo(codigo: str) -> list[str]:
    permitidos = {"re", "unicodedata", "collections", "dataclasses", "decimal"}
    nomes_proibidos = {
        "__import__", "exec", "eval", "compile", "open", "input", "breakpoint",
        "globals", "locals", "vars", "getattr", "setattr", "delattr", "__builtins__",
    }
    violacoes = []
    for no in ast.walk(ast.parse(codigo)):
        if isinstance(no, ast.Import):
            violacoes.extend(a.name for a in no.names if a.name.split(".")[0] not in permitidos)
        elif isinstance(no, ast.ImportFrom):
            if no.level or (no.module or "").split(".")[0] not in permitidos:
                violacoes.append("." * no.level + (no.module or ""))
        elif isinstance(no, ast.Name) and no.id in nomes_proibidos:
            violacoes.append(no.id)
        elif isinstance(no, ast.Attribute) and no.attr in {"__import__", "import_module"}:
            violacoes.append(no.attr)
    return violacoes


def test_nucleo_so_usa_modulos_e_chamadas_permitidos():
    violacoes = _violacoes_do_nucleo(ARQUIVO_NUCLEO.read_text(encoding="utf-8"))
    assert not violacoes, violacoes


def test_detector_recusa_violacoes():
    proibidos = (
        "import os", "import io", "import sys", "import time", "from datetime import date",
        "import random", "import socket", "import subprocess", "from pathlib import Path",
        "import importlib", "x = importlib.import_module('os')", "__import__('os')",
        "exec('x = 1')", "eval('1')", "compile('1', 's', 'eval')", "open('arquivo')",
        "import app", "from app.contagem import marca", "import re, pytest",
        "from sqlalchemy.orm import Session", "from . import marca",
        "from .marca import normalizar_texto", "def auxiliar():\n    import fastapi",
        "input()", "breakpoint()", "globals()", "locals()", "vars()", "getattr(x, 'y')",
        "setattr(x, 'y', 1)", "delattr(x, 'y')", "x = __builtins__", "x.__import__('os')",
    )
    for codigo in proibidos:
        assert _violacoes_do_nucleo(codigo), codigo
    assert not _violacoes_do_nucleo(
        "import re, unicodedata\nfrom collections.abc import Iterable\n"
        "from dataclasses import dataclass, field\nfrom decimal import Decimal"
    )


def test_nucleo_carrega_por_caminho_sem_contexto_de_pacote():
    isolado = runpy.run_path(str(ARQUIVO_NUCLEO))
    assert isolado["VERSAO_NUCLEO"] == CASOS["versao_nucleo"]
    for caso in CASOS["normalizar"]:
        assert isolado["normalizar"](caso["entrada"]) == caso["esperado"], caso


def test_json_igual_ao_gerador():
    assert json.loads(gerador.serializar(gerador.gerar_casos())) == CASOS


def test_json_guarda_nfd_com_escape():
    texto = gerador.DESTINO.read_text(encoding="utf-8")
    assert not any(unicodedata.combining(c) for c in texto)
    assert "\\u0301" in texto
    assert any(
        caso["entrada"] != unicodedata.normalize("NFC", caso["entrada"])
        for caso in CASOS["normalizar"] if caso["entrada"] is not None
    )


def test_chave_recusa_sequencias_invalidas():
    import pytest

    for caso in CASOS["chave_invalida"]:
        with pytest.raises(getattr(builtins, caso["erro"])):
            nucleo.chave(**caso["entrada"])


def test_chave_aceita_lista_como_sequencia():
    assert nucleo.chave("LINGUICA SADIA", [["SADIA"]], set(), set()) == "LINGUICA"


def test_constantes_de_triagem_conferem_com_json():
    assert list(nucleo.CLASSES) == CASOS["constantes_triagem"]["classes"]
    assert isinstance(nucleo.CONFIANCA_SIM, Decimal)
    assert str(nucleo.CONFIANCA_SIM) == CASOS["constantes_triagem"]["confianca_sim"]
    assert nucleo.TAMANHO_MAX_MOTIVO == CASOS["constantes_triagem"]["tamanho_max_motivo"]


def test_palavras_de_identidade_conferem_com_json():
    dados = CASOS["palavras_de_identidade"]
    for caso in dados["casos"]:
        assert nucleo.palavras_de_identidade(caso["chave"], dados["aliases_por_marca"]) == caso["esperado"]


def contexto_do_json(dados: dict) -> nucleo.ContextoTriagem:
    return nucleo.ContextoTriagem(
        tuple(nucleo.GrupoHistorico(**g) for g in dados["historico"]),
        tuple(nucleo.CanonicoTriagem(**{**c, "ncm4": frozenset(c["ncm4"])}) for c in dados["canonicos"]),
        frozenset(tuple(r) for r in dados["recusas"]),
        tuple((nome, tuple(aliases)) for nome, aliases in dados["aliases_por_marca"]),
        frozenset(dados["palavras_comuns"]), frozenset(dados["antes_de_palavra_comum"]),
    )


def resultados_do_json() -> list[dict]:
    contextos = {k: contexto_do_json(v) for k, v in CASOS["triar"]["contextos"].items()}
    resultados = []
    for caso in CASOS["triar"]["casos"]:
        resultado = nucleo.triar(nucleo.ItemTriagem(**caso["item"]), contextos[caso["contexto"]])
        if resultado.classe == "SIM":
            assert isinstance(resultado.confianca, Decimal)
        resultados.append({
            **asdict(resultado),
            "confianca": str(resultado.confianca) if resultado.confianca is not None else None,
        })
    return resultados


def test_triar_confere_com_json():
    assert resultados_do_json() == [c["esperado"] for c in CASOS["triar"]["casos"]]


def test_triar_nao_depende_da_ordem_do_contexto():
    contexto = contexto_do_json(CASOS["triar"]["contextos"]["padrao"])
    invertido = replace(contexto, historico=contexto.historico[::-1], canonicos=contexto.canonicos[::-1])
    for caso in CASOS["triar"]["casos"]:
        item = nucleo.ItemTriagem(**caso["item"])
        assert nucleo.triar(item, contexto) == nucleo.triar(item, invertido)


def test_triar_nao_depende_de_pythonhashseed():
    codigo = (
        "import json; from tests.test_triagem_nucleo import resultados_do_json; "
        "print(json.dumps(resultados_do_json(), sort_keys=True))"
    )
    saidas = [
        subprocess.run(
            [sys.executable, "-c", codigo], cwd=ARQUIVO_NUCLEO.parents[2],
            env={**os.environ, "PYTHONHASHSEED": seed}, timeout=120, check=True,
            capture_output=True, text=True, encoding="utf-8",
        ).stdout
        for seed in ("0", "1", "12345")
    ]
    assert saidas[0] == saidas[1] == saidas[2]
    assert json.loads(saidas[0]) == [c["esperado"] for c in CASOS["triar"]["casos"]]


def test_contexto_recusa_canonico_repetido():
    import pytest

    contexto = contexto_do_json(CASOS["triar"]["contextos"]["padrao"])
    with pytest.raises(ValueError, match="canônico repetido"):
        replace(contexto, canonicos=contexto.canonicos + (contexto.canonicos[0],))


def test_resultado_recusa_classe_desconhecida():
    import pytest

    with pytest.raises(ValueError, match="classe de triagem desconhecida"):
        nucleo.ResultadoTriagem("TALVEZ", None, "", None, 0, None)


def test_nome_canonico_reexporta_so_a_api_publica():
    from app.contagem import nome_canonico

    for nome in (
        "ABREVIACOES", "TERMOS_CONSERVACAO", "TERMOS_EM_DUVIDA", "TERMOS_EMBALAGEM",
        "limpar_nome_embalagem", "termos_em_duvida",
    ):
        assert getattr(nome_canonico, nome) is getattr(nucleo, nome)
    assert nome_canonico.limpar_nome_canonico is nucleo.limpar_nome
    for nome in (
        "_DUVIDA", "_NUM", "_PADROES_EMBALAGEM", "_RE_PALAVRA", "_RE_SEPARADORES_NAS_PONTAS",
        "_RE_TOKEN_SOLTO", "_REMOVIVEIS", "_UNIDADES",
    ):
        assert not hasattr(nome_canonico, nome)
