"""Elemento de aprendizagem: mapeamentos da IA -> regras candidatas. Puro."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
import re
from typing import Any

from app.agente.estado import RegraVocab
from app.contagem import triagem_nucleo as nucleo
from app.contagem.triagem_nucleo import ContextoTriagem, ItemTriagem


@dataclass(frozen=True)
class Mapeamento:
    de: str
    para: str


@dataclass(frozen=True)
class RegraCandidata:
    termo_origem: str
    termo_destino: str


@dataclass(frozen=True)
class ItemPrevia:
    item: ItemTriagem
    canonico_vinculado_id: int | None


@dataclass(frozen=True)
class ResultadoPrevia:
    itens_tocados: int
    conflitos: int
    pendentes_resolvidos: int
    itens_em_conflito: tuple[int, ...]


def ler_mapeamentos(bruto: object) -> list[Mapeamento]:
    """Lê mapeamentos sem deixar uma resposta opcional inválida reprovar o lote."""
    if not isinstance(bruto, list):
        return []
    resultado: list[Mapeamento] = []
    vistos: set[tuple[str, str]] = set()
    for item in bruto:
        if not isinstance(item, dict):
            continue
        origem, destino = item.get("de"), item.get("para")
        if not isinstance(origem, str) or not isinstance(destino, str):
            continue
        origem, destino = nucleo.normalizar(origem), nucleo.normalizar(destino)
        if not origem or not destino or len(origem) > 120 or len(destino) > 120:
            continue
        par = (origem, destino)
        if par in vistos:
            continue
        vistos.add(par)
        resultado.append(Mapeamento(*par))
        if len(resultado) == 5:
            break
    return resultado


def motivo_de_recusa(de: str, para: str, termos_de_marca: Collection[str]) -> str | None:
    origem, destino = nucleo.normalizar(de), nucleo.normalizar(para)
    if not origem or not destino:
        return "termo vazio"
    if len(origem) > 120 or len(destino) > 120:
        return "termo excede 120 caracteres"
    if origem == destino:
        return "termos iguais"
    tokens_origem = origem.split()
    numero_ou_unidade = re.compile(rf"(?:{nucleo._NUM})?{nucleo._UNIDADES}")
    contem_unidade = any(re.fullmatch(nucleo._UNIDADES, token) or numero_ou_unidade.fullmatch(token) for token in tokens_origem)
    if tokens_origem and contem_unidade and all(
        re.fullmatch(nucleo._NUM, token) or numero_ou_unidade.fullmatch(token)
        for token in tokens_origem
    ):
        return "termo de origem contém apenas número e unidade"
    for termo_marca in termos_de_marca:
        marca = nucleo.normalizar(termo_marca)
        if marca and (nucleo.contem_sequencia(origem, marca) or nucleo.contem_sequencia(destino, marca)):
            return "termo contém marca"
    return None


def filtrar_candidatas(
    mapeamentos: Sequence[Mapeamento],
    descricao_original: str,
    nome_canonico: str,
    pares_conhecidos: Collection[tuple[str, str]],
    termos_de_marca: Collection[str],
) -> list[RegraCandidata]:
    descricao = nucleo.normalizar(descricao_original)
    canonico = nucleo.normalizar(nome_canonico)
    conhecidas = {(nucleo.normalizar(de), nucleo.normalizar(para)) for de, para in pares_conhecidos}
    resultado: list[RegraCandidata] = []
    vistos: set[tuple[str, str]] = set()
    for mapeamento in mapeamentos:
        de, para = nucleo.normalizar(mapeamento.de), nucleo.normalizar(mapeamento.para)
        if motivo_de_recusa(de, para, termos_de_marca) is not None:
            continue
        if not nucleo.contem_sequencia(descricao, de) or not nucleo.contem_sequencia(canonico, para):
            continue
        par = (de, para)
        if par in conhecidas or par in vistos:
            continue
        vistos.add(par)
        resultado.append(RegraCandidata(*par))
    return resultado


def calcular_previa(
    candidata: RegraCandidata,
    regras_ativas: Sequence[RegraVocab],
    itens: Sequence[ItemPrevia],
    contexto: ContextoTriagem,
) -> ResultadoPrevia:
    raise NotImplementedError("Frente 3")
