"""Elemento de desempenho: regra ou IA, item a item. Puro, sem I/O."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Literal

from app.agente.estado import RegraVocab
from app.agente.vocabulario import aplicar_vocabulario
from app.contagem import triagem_nucleo as nucleo
from app.contagem.triagem_nucleo import ContextoTriagem, ItemTriagem

CONFIANCA_VOCABULARIO = Decimal("0.9500")
# Conflito humano na descrição original: o vocabulário não passa por cima.
TRAVAS_SEM_SEGUNDA_PASSADA = (4, 5, 6)


@dataclass(frozen=True)
class DecisaoItem:
    item_id: int
    classe: str
    canonico_id: int | None
    motivo: str
    confianca: Decimal | None
    resolvido_por: Literal["sim_exato", "vocabulario"] | None
    regras_aplicadas: tuple[int, ...]


def _por_vocabulario(
    item: ItemTriagem,
    contexto: ContextoTriagem,
    regras: Sequence[RegraVocab],
    vinculos: Mapping[tuple[str, str], set[int]],
) -> DecisaoItem | None:
    reescrita, usadas = aplicar_vocabulario(item.descricao or "", regras)
    if not usadas:
        return None
    resultado = nucleo.triar(replace(item, descricao=reescrita), contexto)
    if resultado.classe not in ("SIM", "TALVEZ_SIM") or resultado.canonico_id is None:
        return None
    original = (nucleo.normalizar(item.descricao or ""), nucleo.normalizar(item.marca or ""))
    # A recusa gravada para a descrição como veio na nota vale para a reescrita.
    if (*original, resultado.canonico_id) in contexto.recusas:
        return None
    # A mesma descrição, com qualquer NCM, já vinculada a outro canônico pesa
    # mais que o vocabulário (o núcleo nem sempre chega ao histórico: a
    # descrição genérica para antes, e outro NCM não é precedente exato).
    if vinculos.get(original, set()) - {resultado.canonico_id}:
        return None
    por_id = {regra.id: regra for regra in regras}
    termos = "; ".join(
        f"{por_id[i].termo_origem} → {por_id[i].termo_destino} (regra #{i})" for i in usadas
    )
    return DecisaoItem(
        item_id=item.id,
        classe=resultado.classe,
        canonico_id=resultado.canonico_id,
        motivo=f"Vocabulário: {termos}; {resultado.motivo}"[: nucleo.TAMANHO_MAX_MOTIVO],
        confianca=CONFIANCA_VOCABULARIO,
        resolvido_por="vocabulario",
        regras_aplicadas=usadas,
    )


def avaliar(
    itens: Sequence[ItemTriagem], contexto: ContextoTriagem, regras: Sequence[RegraVocab]
) -> dict[int, DecisaoItem]:
    """Resolvido por regra é o SIM exato ou, com ao menos uma regra do
    vocabulário usada, SIM ou TALVEZ_SIM da descrição reescrita. No que não se
    resolve, ficam a classe e o motivo da descrição original e nenhum canônico."""
    vinculos: dict[tuple[str, str], set[int]] = {}
    for grupo in contexto.historico:
        vinculos.setdefault((grupo.descricao_norm, grupo.marca_norm), set()).add(grupo.canonico_id)
    decisoes = {}
    for item in itens:
        original = nucleo.triar(item, contexto)
        sim = original.classe == "SIM"
        decisao = None
        if not sim and original.trava not in TRAVAS_SEM_SEGUNDA_PASSADA:
            decisao = _por_vocabulario(item, contexto, regras, vinculos)
        decisoes[item.id] = decisao or DecisaoItem(
            item_id=item.id,
            classe=original.classe,
            canonico_id=original.canonico_id if sim else None,
            motivo=original.motivo,
            confianca=original.confianca,
            resolvido_por="sim_exato" if sim else None,
            regras_aplicadas=(),
        )
    return decisoes
