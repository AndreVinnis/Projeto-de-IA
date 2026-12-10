"""Elemento de aprendizagem: mapeamentos da IA -> regras candidatas. Puro."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass

from app.agente.estado import RegraVocab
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


def filtrar_candidatas(
    mapeamentos: Sequence[Mapeamento],
    descricao_original: str,
    nome_canonico: str,
    pares_conhecidos: Collection[tuple[str, str]],
    termos_de_marca: Collection[str],
) -> list[RegraCandidata]:
    raise NotImplementedError("Frente 3")


def calcular_previa(
    candidata: RegraCandidata,
    regras_ativas: Sequence[RegraVocab],
    itens: Sequence[ItemPrevia],
    contexto: ContextoTriagem,
) -> ResultadoPrevia:
    raise NotImplementedError("Frente 3")
