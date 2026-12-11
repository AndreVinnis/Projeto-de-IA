"""Gerador de problemas: o que a regra não cobriu vai para a IA."""

from collections.abc import Mapping, Sequence

from app.agente.config import Modo
from app.agente.desempenho import DecisaoItem


def selecionar_para_ia(
    itens_por_chave: Mapping[str, Sequence[int]], decisoes: Mapping[int, DecisaoItem], modo: Modo
) -> dict[str, list[int]]:
    """Só em `ativo` o item resolvido por regra deixa de ir à IA. Em `sombra`
    devolve tudo. Item sem decisão vai à IA."""
    selecionados = {}
    for chave, ids in itens_por_chave.items():
        restantes = [
            i for i in ids
            if modo != "ativo" or i not in decisoes or decisoes[i].resolvido_por is None
        ]
        if restantes:
            selecionados[chave] = restantes
    return selecionados
