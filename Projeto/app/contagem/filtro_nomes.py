"""Filtro por nome antes da normalização por IA.

O usuário digita, em texto livre, os nomes dos produtos que quer normalizar.
Cada descrição pendente é comparada com todos esses nomes e fica com a melhor
nota (0 a 1). Quem decide a aprovação é quem chama (com o limite de
settings.normalizacao_filtro_limiar): este módulo é lógica pura, sem banco e
sem I/O, e nunca usa IA.

A comparação tolera maiúsculas/minúsculas, acento, pontuação, espaço a mais ou
a menos, decimal com vírgula ou ponto ("2,5" = "2.5"), número separado da
unidade ("10 mm" = "10MM"), abreviação (PARAF = PARAFUSO) e erro de grafia
pequeno (PARAFUZO = PARAFUSO). A nota mede quanto do nome digitado aparece na
descrição: descrição mais longa que o nome não perde ponto, e a ordem das
palavras não importa. Medida diferente ("2.5MM" contra "4MM") não reprova o
item, só deixa de somar a parte da medida (decisão do escritório).
"""

import re
import unicodedata
from bisect import bisect_left, bisect_right
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

import numpy as np
from rapidfuzz import fuzz, process

from app.contagem.triagem_nucleo import VAZIAS

# Sobe quando a regra de nota mudar: vai para o log de auditoria, para saber
# com que regra cada aprovação foi feita.
VERSAO_FILTRO = "1"

MAX_TERMOS = 50
TAMANHO_MAX_TERMO = 200
# Lista recebida, antes de deduplicar (folga para nomes repetidos).
MAX_NOMES_RECEBIDOS = 4 * MAX_TERMOS

# Palavra parecida só conta a partir destes percentuais de fuzz.ratio. Palavra
# curta pede mais: CABO x CANO dá 75 e são produtos diferentes.
_CORTE_RATIO = 70
_CORTE_RATIO_PALAVRA_CURTA = 80
_TAMANHO_PALAVRA_CURTA = 5
_NOTA_ABREVIACAO = 0.9
# Abreviação e palavra colada só a partir de 4 letras: com 3, "SAL" casaria
# com SALSICHA e "PAR" com PARAFUSO.
_TAMANHO_MIN_ABREVIACAO = 4
# Nome digitado que é começo de uma palavra da descrição precisa cobrir ao
# menos esta fração dela (CABO x CABOS passa, ARROZ x ARROZEIRA não).
_PROPORCAO_MIN_PREFIXO_NOME = 0.75
# Nome inteiro, sem espaços, dentro da descrição sem espaços (alinhado em
# fronteira de palavra). Só vale para nome comprido.
_TAMANHO_MIN_JUNTO = 6
# Núcleos do cdist: o worker divide a máquina com a API e o MySQL.
_WORKERS_CDIST = 2

_UNIDADES = {
    "MM", "CM", "M", "KM", "KG", "G", "MG", "ML", "L", "POL", "UN", "W", "KW", "V", "A",
    "MA", "AH", "HP", "PCT", "PC", "CX", "M2", "M3",
}
_SINONIMOS_UNIDADE = {
    "MILIMETRO": "MM", "MILIMETROS": "MM",
    "CENTIMETRO": "CM", "CENTIMETROS": "CM",
    "METRO": "M", "METROS": "M", "MT": "M", "MTS": "M",
    "QUILOMETRO": "KM", "QUILOMETROS": "KM",
    "QUILO": "KG", "QUILOS": "KG", "QUILOGRAMA": "KG", "QUILOGRAMAS": "KG", "KGS": "KG",
    "GRAMA": "G", "GRAMAS": "G", "GR": "G", "GRS": "G",
    "MILIGRAMA": "MG", "MILIGRAMAS": "MG",
    "MILILITRO": "ML", "MILILITROS": "ML", "MLS": "ML",
    "LITRO": "L", "LITROS": "L", "LT": "L", "LTS": "L",
    "POLEGADA": "POL", "POLEGADAS": "POL",
    "UND": "UN", "UNID": "UN", "UNIDS": "UN", "UNDS": "UN", "UNIDADE": "UN", "UNIDADES": "UN",
    "WATT": "W", "WATTS": "W", "VOLT": "V", "VOLTS": "V",
}

_RE_DECIMAL = re.compile(r"(\d)[.,](\d)")
_RE_NAO_ALFANUMERICO = re.compile(r"[^0-9A-Z.]+")
_RE_PONTO_SOLTO = re.compile(r"(?<!\d)\.|\.(?!\d)")
_RE_NUMERO = re.compile(r"^\d+(?:\.\d+)?$")
_RE_NUMERO_UNIDADE = re.compile(r"^(\d+(?:\.\d+)?)([A-Z]+\d?)$")


@dataclass(frozen=True)
class Correspondencia:
    """Melhor nota da descrição entre todos os nomes. `termo` é a grafia que o
    usuário digitou (None quando nenhum nome somou nada)."""

    nota: Decimal
    termo: str | None


def _numero(texto: str) -> str:
    """Forma única do número: "010" -> "10", "2.50" -> "2.5", "3.0" -> "3"."""
    inteiro, _, fracao = texto.partition(".")
    inteiro = inteiro.lstrip("0") or "0"
    fracao = fracao.rstrip("0")
    return f"{inteiro}.{fracao}" if fracao else inteiro


def _unidade(token: str) -> str | None:
    unidade = _SINONIMOS_UNIDADE.get(token, token)
    return unidade if unidade in _UNIDADES else None


def tokens(texto: str) -> list[str]:
    """Tokens normalizados: sem acento, maiúsculos, sem pontuação, decimal com
    ponto, número colado na unidade e sem as palavras vazias (DE, COM...)."""
    decomposto = unicodedata.normalize("NFD", texto or "")
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c)).upper()
    limpo = _RE_DECIMAL.sub(r"\1.\2", sem_acento)
    limpo = _RE_NAO_ALFANUMERICO.sub(" ", limpo)
    limpo = _RE_PONTO_SOLTO.sub(" ", limpo)

    saida: list[str] = []
    brutos = limpo.split()
    i = 0
    while i < len(brutos):
        token = brutos[i]
        if _RE_NUMERO.match(token):
            numero = _numero(token)
            unidade = _unidade(brutos[i + 1]) if i + 1 < len(brutos) else None
            if unidade is not None:
                saida.append(numero + unidade)
                i += 2
                continue
            saida.append(numero)
        else:
            casado = _RE_NUMERO_UNIDADE.match(token)
            unidade = _unidade(casado.group(2)) if casado else None
            if unidade is not None:
                saida.append(_numero(casado.group(1)) + unidade)
            elif token not in VAZIAS:
                saida.append(_SINONIMOS_UNIDADE.get(token, token))
        i += 1
    return saida


def chave_termo(termo: str) -> str:
    """Forma usada para saber se dois nomes digitados são o mesmo."""
    return " ".join(tokens(termo))


def preparar_termos(nomes: Iterable[str]) -> list[str]:
    """Valida e deduplica os nomes digitados, mantendo a primeira grafia de
    cada um. Levanta ValueError com mensagem para o usuário."""
    nomes = list(nomes)
    # Teto antes do laço: a deduplicação não pode servir de porta para uma
    # lista enorme ser toda tokenizada.
    if len(nomes) > MAX_NOMES_RECEBIDOS:
        raise ValueError(f"Informe no máximo {MAX_TERMOS} nomes de produto.")
    termos: list[str] = []
    vistos: set[str] = set()
    for nome in nomes:
        nome = (nome or "").strip()
        if len(nome) > TAMANHO_MAX_TERMO:
            raise ValueError(f"Cada nome pode ter no máximo {TAMANHO_MAX_TERMO} caracteres.")
        chave = chave_termo(nome)
        if not chave:
            raise ValueError(
                f'O nome "{nome}" não tem nenhuma palavra que sirva para comparar.'
                if nome else "Há um nome vazio na lista."
            )
        if chave in vistos:
            continue
        vistos.add(chave)
        termos.append(nome)
    if not termos:
        raise ValueError("Informe ao menos um nome de produto.")
    if len(termos) > MAX_TERMOS:
        raise ValueError(f"Informe no máximo {MAX_TERMOS} nomes de produto.")
    return termos


def _tem_digito(token: str) -> bool:
    return any(c.isdigit() for c in token)


def _guardar(destino: dict[str, float], palavra: str, nota: float) -> None:
    if nota > destino.get(palavra, 0.0):
        destino[palavra] = nota


def _notas_por_palavra(palavras_termo: list[str], vocabulario: list[str]) -> dict[str, dict[str, float]]:
    """Para cada palavra dos nomes, as palavras do vocabulário das descrições
    que somam alguma coisa, com a nota. Calculado uma vez por execução: a nota
    de cada descrição vira consulta a este dicionário. `vocabulario` vem
    ordenado (a busca de prefixo depende disso).

    Só os pares que pontuam são visitados em Python: o fuzz.ratio sai do
    cdist vetorizado, e prefixo e palavra colada saem de busca binária e de
    str.find no vocabulário concatenado."""
    notas: dict[str, dict[str, float]] = {p: {} for p in palavras_termo}
    if not palavras_termo or not vocabulario:
        return notas
    conjunto = set(vocabulario)
    for termo in palavras_termo:
        if termo in conjunto:
            notas[termo][termo] = 1.0

    # Número e medida só valem iguais (10MM x 100MM não é grafia parecida):
    # palavras com dígito ficam fora das regras abaixo.
    alfabeticas = [p for p in palavras_termo if not _tem_digito(p)]
    if not alfabeticas:
        return notas

    matriz = process.cdist(
        alfabeticas, vocabulario, scorer=fuzz.ratio, score_cutoff=_CORTE_RATIO,
        dtype=np.uint8, workers=_WORKERS_CDIST,
    )
    for i, j in zip(*np.nonzero(matriz)):
        termo, palavra = alfabeticas[i], vocabulario[j]
        if _tem_digito(palavra):
            continue
        corte = (
            _CORTE_RATIO_PALAVRA_CURTA
            if min(len(termo), len(palavra)) <= _TAMANHO_PALAVRA_CURTA
            else _CORTE_RATIO
        )
        ratio = int(matriz[i, j])
        if ratio >= corte:
            _guardar(notas[termo], palavra, ratio / 100)

    texto = "\n".join(vocabulario)
    inicios: list[int] = []
    posicao = 0
    for palavra in vocabulario:
        inicios.append(posicao)
        posicao += len(palavra) + 1

    for termo in alfabeticas:
        destino = notas[termo]
        if len(termo) < _TAMANHO_MIN_ABREVIACAO:
            continue
        # Abreviação na descrição (PARAF, SEXT): prefixo do nome com 4+ letras.
        for tamanho in range(_TAMANHO_MIN_ABREVIACAO, len(termo)):
            if termo[:tamanho] in conjunto:
                _guardar(destino, termo[:tamanho], _NOTA_ABREVIACAO)
        # Nome digitado mais curto que a palavra da descrição (CABO x CABOS):
        # só quando cobre a maior parte dela, para ARROZ não casar com ARROZEIRA.
        maximo = len(termo) / _PROPORCAO_MIN_PREFIXO_NOME
        j = bisect_left(vocabulario, termo)
        while j < len(vocabulario) and vocabulario[j].startswith(termo):
            palavra = vocabulario[j]
            if palavra != termo and len(palavra) <= maximo and not _tem_digito(palavra):
                _guardar(destino, palavra, _NOTA_ABREVIACAO)
            j += 1
        # Palavra colada no meio de outra (PARAFUSOSEXTAVADO tem SEXTAVADO).
        achado = texto.find(termo)
        while achado != -1:
            j = bisect_right(inicios, achado) - 1
            palavra = vocabulario[j]
            if achado > inicios[j] and not _tem_digito(palavra):
                _guardar(destino, palavra, _NOTA_ABREVIACAO)
            achado = texto.find(termo, achado + 1)
    return notas


def _arredondar(nota: float) -> Decimal:
    return Decimal(str(nota)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def _junto_alinhado(junto: str, palavras: list[str]) -> bool:
    """O nome sem espaços aparece na descrição sem espaços começando e
    terminando em fronteira de palavra. Cobre espaço ausente
    ("PARAFUSOSEXTAVADO") sem deixar "CABO10" casar com "CABO 100MM"."""
    fronteiras = {0}
    posicao = 0
    for palavra in palavras:
        posicao += len(palavra)
        fronteiras.add(posicao)
    descricao = "".join(palavras)
    achado = descricao.find(junto)
    while achado != -1:
        if achado in fronteiras and achado + len(junto) in fronteiras:
            return True
        achado = descricao.find(junto, achado + 1)
    return False


def classificar(descricoes: Mapping[str, str], termos: list[str]) -> dict[str, Correspondencia]:
    """Melhor correspondência de cada descrição entre todos os termos.

    `descricoes` é chave -> descrição original (a chave é de quem chama; na
    normalização, a chave de deduplicação descrição + marca). `termos` já
    passou por preparar_termos. A nota volta arredondada em 4 casas, a mesma
    que vai para a auditoria e que é comparada com o limite.
    """
    termos_tokens = [(termo, tokens(termo)) for termo in termos]
    descricoes_tokens = {chave: tokens(texto) for chave, texto in descricoes.items()}

    vocabulario = sorted({p for lista in descricoes_tokens.values() for p in lista})
    palavras_termo = sorted({p for _, lista in termos_tokens for p in lista})
    notas_palavra = _notas_por_palavra(palavras_termo, vocabulario)

    preparados = []
    for termo, lista in termos_tokens:
        junto = "".join(lista)
        preparados.append((
            termo,
            [(p, len(p)) for p in lista],
            len(junto),
            junto if len(junto) >= _TAMANHO_MIN_JUNTO else None,
        ))

    # Índice invertido: só as descrições que têm alguma palavra que pontua
    # são visitadas, em vez de todas as descrições para cada termo.
    chaves = list(descricoes_tokens)
    listas = [descricoes_tokens[chave] for chave in chaves]
    indice: dict[str, list[int]] = {}
    for posicao, lista in enumerate(listas):
        for palavra in set(lista):
            indice.setdefault(palavra, []).append(posicao)
    melhor_por_palavra: dict[str, dict[int, float]] = {}
    for palavra_termo, candidatas in notas_palavra.items():
        melhores: dict[int, float] = {}
        for palavra, nota in candidatas.items():
            for posicao in indice.get(palavra, ()):
                if nota > melhores.get(posicao, 0.0):
                    melhores[posicao] = nota
        melhor_por_palavra[palavra_termo] = melhores

    juntas: list[str] | None = None  # só montadas se algum termo precisar
    melhor_nota = [0.0] * len(chaves)
    melhor_termo: list[str | None] = [None] * len(chaves)
    for termo, lista_pesos, total, junto in preparados:
        soma: dict[int, float] = {}
        for palavra, peso in lista_pesos:
            for posicao, nota in melhor_por_palavra[palavra].items():
                soma[posicao] = soma.get(posicao, 0.0) + nota * peso
        notas_termo = {posicao: valor / total for posicao, valor in soma.items()} if total else {}
        if junto is not None:
            if juntas is None:
                juntas = ["".join(lista) for lista in listas]
            for posicao, junta in enumerate(juntas):
                if (
                    junto in junta
                    and notas_termo.get(posicao, 0.0) < 1.0
                    and _junto_alinhado(junto, listas[posicao])
                ):
                    notas_termo[posicao] = 1.0
        for posicao, nota in notas_termo.items():
            if nota > melhor_nota[posicao]:
                melhor_nota[posicao], melhor_termo[posicao] = nota, termo

    return {
        chave: Correspondencia(nota=_arredondar(melhor_nota[posicao]), termo=melhor_termo[posicao])
        for posicao, chave in enumerate(chaves)
    }
