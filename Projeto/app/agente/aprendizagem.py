"""Elemento de aprendizagem: mapeamentos da IA -> regras candidatas. Puro."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
import re

from app.agente.desempenho import avaliar
from app.agente.estado import RegraVocab
from app.agente.vocabulario import aplicar_vocabulario
from app.contagem import triagem_nucleo as nucleo
from app.contagem.marca import MARCAS_CONHECIDAS
from app.contagem.triagem_nucleo import ContextoTriagem, ItemTriagem

TERMOS_DE_MARCA = tuple(
    termo for nome, aliases in MARCAS_CONHECIDAS.items() for termo in (nome, *aliases)
)
# Palavra que é só quantidade: "10", "KG", "5KG", "12X500G" (ou o "X" de "12 X 500 G").
_TOKEN_DE_QUANTIDADE = re.compile(rf"(?:{nucleo._NUM}X)?{nucleo._NUM}{nucleo._UNIDADES}?|{nucleo._UNIDADES}|X")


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
    # "X" sozinho é palavra, não quantidade.
    if tokens_origem != ["X"] * len(tokens_origem) and all(
        _TOKEN_DE_QUANTIDADE.fullmatch(token) for token in tokens_origem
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
    ativas = tuple(
        regra for regra in regras_ativas
        if nucleo.normalizar(regra.termo_origem) != nucleo.normalizar(candidata.termo_origem)
    )
    com_candidata = (*ativas, RegraVocab(-1, candidata.termo_origem, candidata.termo_destino))
    cache_tocados: dict[tuple[str, str, str], tuple[str, tuple[int, ...]]] = {}
    cache_conflito: dict[tuple[str, str, str], tuple[str, int | None]] = {}
    # Um item sem vínculo por chave e quantos repetem a chave.
    pendentes: dict[tuple[str, str, str], tuple[ItemTriagem, int]] = {}
    tocados = conflitos = 0
    ids_conflito: list[int] = []

    for item_previa in itens:
        item = item_previa.item
        chave = (item.descricao or "", item.marca or "", item.ncm or "")
        if chave not in cache_tocados:
            cache_tocados[chave] = aplicar_vocabulario(item.descricao or "", com_candidata)
        reescrita, usadas = cache_tocados[chave]
        if -1 not in usadas:
            continue
        tocados += 1

        if item_previa.canonico_vinculado_id is not None:
            if chave not in cache_conflito:
                triagem = nucleo.triar(replace(item, descricao=reescrita), contexto)
                cache_conflito[chave] = (triagem.classe, triagem.canonico_id)
            classe, canonico_id = cache_conflito[chave]
            if classe in ("SIM", "TALVEZ_SIM") and canonico_id != item_previa.canonico_vinculado_id:
                conflitos += 1
                if len(ids_conflito) < 200:
                    ids_conflito.append(item.id)
            continue

        representante, repeticoes = pendentes.get(chave, (item, 0))
        pendentes[chave] = (representante, repeticoes + 1)

    # Uma chamada só por vocabulário: `avaliar` indexa o histórico a cada chamada.
    representantes = [item for item, _ in pendentes.values()]
    com_a_candidata = avaliar(representantes, contexto, com_candidata)
    so_com_ativas = avaliar(representantes, contexto, ativas)
    pendentes_resolvidos = sum(
        repeticoes
        for item, repeticoes in pendentes.values()
        if com_a_candidata[item.id].resolvido_por is not None
        and so_com_ativas[item.id].resolvido_por is None
    )

    return ResultadoPrevia(tocados, conflitos, pendentes_resolvidos, tuple(ids_conflito))
