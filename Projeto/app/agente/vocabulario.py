"""Aplicação do vocabulário ativo a uma descrição. Puro, sem I/O."""

import re
import unicodedata
from collections.abc import Sequence

from app.agente.estado import RegraVocab
from app.contagem import triagem_nucleo as nucleo

# "TIPO 1 KG": o 1 é o tipo, mas o núcleo o leria como embalagem de 1 kg.
_TIPO_ANTES_DE_UNIDADE = re.compile(
    rf"(?<![A-Z0-9])((?:TIPO|CLASSE)\s+\d+)(?=\s+{nucleo._UNIDADES}(?![A-Z0-9])|\s*X\s*\d)",
    re.IGNORECASE,
)


def _corta_decimal(descricao: str, inicio: int, fim: int) -> bool:
    """O trecho casado começa ou termina no meio de um número ("T 1" em "T 1,5KG")."""
    return bool(
        descricao[fim - 1].isdigit() and re.match(r"[.,]\d", descricao[fim:])
        or descricao[inicio].isdigit() and re.search(r"\d[.,]$", descricao[:inicio])
    )


def _palavras(texto: str) -> list[tuple[int, int, str]]:
    """(início, fim, palavra normalizada), com o mesmo corte de
    `nucleo.normalizar`: alfanumérico e acento ficam juntos, o resto separa."""
    trechos = []
    inicio = None
    for i, c in enumerate(texto + " "):
        if c.isalnum() or unicodedata.combining(c):
            if inicio is None:
                inicio = i
        elif inicio is not None:
            trechos.append((inicio, i, nucleo.normalizar(texto[inicio:i])))
            inicio = None
    return trechos


def aplicar_vocabulario(descricao: str, regras: Sequence[RegraVocab]) -> tuple[str, tuple[int, ...]]:
    """Devolve a descrição reescrita (preservando o texto não substituído) e os
    ids das regras usadas. Uma passada só, da esquerda para a direita, a
    sequência mais longa primeiro: o que uma regra escreveu não é lido de novo."""
    por_origem: dict[tuple[str, ...], RegraVocab] = {}
    for regra in sorted(regras, key=lambda r: r.id):
        origem = tuple(nucleo.normalizar(regra.termo_origem).split())
        if origem:
            por_origem.setdefault(origem, regra)
    origens = sorted(por_origem, key=len, reverse=True)

    palavras = _palavras(descricao)
    normalizadas = [palavra for _, _, palavra in palavras]
    partes: list[str] = []
    usadas: list[int] = []
    copiado = i = 0
    while i < len(palavras):
        for origem in origens:
            if tuple(normalizadas[i : i + len(origem)]) != origem:
                continue
            inicio, fim = palavras[i][0], palavras[i + len(origem) - 1][1]
            if _corta_decimal(descricao, inicio, fim):
                continue
            regra = por_origem[origem]
            destino = regra.termo_destino
            # "T1 KG" -> "TIPO 1 KG" faria o núcleo ler "1 KG" como embalagem e
            # perder o 1 da chave. O ";" separa o número do que vem depois.
            ultima = destino.split()[-1:]
            if ultima and ultima[0].isdigit() and descricao[fim:].strip():
                destino += ";"
            partes += [descricao[copiado:inicio], destino]
            copiado = fim
            if regra.id not in usadas:
                usadas.append(regra.id)
            i += len(origem)
            break
        else:
            i += 1
    if not usadas:
        return descricao, ()
    partes.append(descricao[copiado:])
    return _TIPO_ANTES_DE_UNIDADE.sub(r"\1;", "".join(partes)), tuple(usadas)
