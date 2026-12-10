"""
Marca do produto, de forma determinística (sem banco, sem IA).

Ordem de decisão (`decidir_marca`):

1. A marca está escrita na descrição (xProd): origem "descricao".
2. Senão, o cEAN/cEANTrib é um GTIN completo e válido, igual ao de itens de
   compra que escrevem a marca em pelo menos `MINIMO_NOTAS_MARCA_GTIN` (2)
   notas de compra DISTINTAS, sem nenhuma outra nota de compra escrevendo
   outra marca para o mesmo GTIN: origem "gtin". Só nota de compra alimenta o
   índice (devolução, venda e nota que não é compra nunca ensinam marca).
3. Senão, "indeterminada" (marca None). É o resultado seguro: nunca se chuta.

O que NUNCA é usado para deduzir marca:

- O emitente (CNPJ/razão social): a Aurora vende Aurora, Nobre e Peperi, então
  o fornecedor não diz qual é a marca do item.
- O prefixo GS1 do GTIN: a BRF usa o mesmo prefixo para Sadia e Perdigão. Só o
  GTIN COMPLETO (mesmo código, não mesmo prefixo) identifica o produto.

Item que NÃO é compra e escreve uma marca diferente da que as compras dão ao
seu GTIN mantém a marca da própria descrição; o motor só acrescenta um alerta
(`IndiceGtinMarca.marca_do_gtin` dá o que as compras dizem).

A lista de marcas é curada pelo escritório. Uma marca real que não esteja em
`MARCAS_CONHECIDAS` fica "indeterminada" (seguro), e a curadoria consiste em
acrescentar a marca e seus aliases aqui.
"""

from dataclasses import dataclass
from typing import Optional

from app.contagem.gtin import gtin_valido
from app.contagem.triagem_nucleo import normalizar as normalizar_texto

# Notas de compra distintas que precisam escrever a marca para o GTIN valer
# como prova (parâmetro; vira configuração na fase 2).
MINIMO_NOTAS_MARCA_GTIN = 2
# Quantas notas de exemplo a evidência cita.
EXEMPLOS_NA_EVIDENCIA = 2

# Nome canônico da marca -> aliases como aparecem em xProd (sem acento, em
# maiúsculas). Alias de várias palavras casa como sequência contígua de tokens.
MARCAS_CONHECIDAS: dict[str, list[str]] = {
    "Sadia": ["SADIA"],
    "Perdigão": ["PERDIGAO"],
    "Seara": ["SEARA"],
    "Aurora": ["AURORA"],
    "Nobre": ["NOBRE"],
    "Peperi": ["PEPERI"],
    "Nutribras": ["NUTRIBRAS"],
    "Frico": ["FRICO"],
    "Avivar": ["AVIVAR"],
    "Friboi": ["FRIBOI"],
    "Swift": ["SWIFT"],
    "Pif Paf": ["PIF PAF", "PIFPAF"],
    "Rezende": ["REZENDE"],
    "Doriana": ["DORIANA"],
    "Qualy": ["QUALY"],
    "Batavo": ["BATAVO"],
    "Elegê": ["ELEGE"],
    "Itambé": ["ITAMBE"],
    "Copacol": ["COPACOL"],
    "Frimesa": ["FRIMESA"],
    "Pamplona": ["PAMPLONA"],
    "Alegra": ["ALEGRA"],
    "Rivelli": ["RIVELLI"],
    "Céu Azul": ["CEU AZUL"],
    "Bello": ["BELLO"],
    "Majestade": ["MAJESTADE"],
    "Diplomata": ["DIPLOMATA"],
}

# Abreviações que podem significar outra coisa na descrição. Nunca definem a
# marca sozinhas: só valem quando o GTIN confirma (ver `decidir_marca`).
ALIASES_AMBIGUOS: dict[str, str] = {"PD": "Perdigão", "SD": "Sadia"}


# Aliases que também são palavra comum no vocabulário de carnes/frios
# ("CORTE NOBRE", "CARNE NOBRE", "LINHA NOBRE" não é a marca Nobre). Só valem
# quando o token anterior NÃO está em PALAVRAS_ANTES_DE_ALIAS_COMUM. Lista
# curada: revisar/ampliar com os casos reais (um falso "indeterminada" é
# seguro, um falso "Nobre" não).
ALIASES_PALAVRA_COMUM: set[str] = {"NOBRE"}
PALAVRAS_ANTES_DE_ALIAS_COMUM: set[str] = {
    "CORTE", "CORTES", "CARNE", "CARNES", "PECA", "PECAS", "LINHA",
}


def _tokens(s: str) -> list[str]:
    return normalizar_texto(s).split()


# (tokens do alias, marca), precomputado.
_ALIASES_TOKENS: list[tuple[tuple[str, ...], str]] = [
    (tuple(_tokens(alias)), marca)
    for marca, aliases in MARCAS_CONHECIDAS.items()
    for alias in aliases
]


def _contem_sequencia(tokens: list[str], alvo: tuple[str, ...]) -> bool:
    n = len(alvo)
    comum = len(alvo) == 1 and alvo[0] in ALIASES_PALAVRA_COMUM
    for i in range(len(tokens) - n + 1):
        if tuple(tokens[i : i + n]) != alvo:
            continue
        if comum and i > 0 and tokens[i - 1] in PALAVRAS_ANTES_DE_ALIAS_COMUM:
            continue  # "CORTE NOBRE": palavra comum, não a marca
        return True
    return False


def marcas_na_descricao(descricao: str) -> set[str]:
    """Todas as marcas conhecidas escritas na descrição. O casamento é por
    TOKENS inteiros: "BELLO" não casa em "CAMBELLO" nem "SADIA" em "SADIAS"
    (plural/variação fica indeterminada, de propósito). Aliases ambíguos
    (PD/SD) nunca entram aqui."""
    tokens = _tokens(descricao)
    return {m for alvo, m in _ALIASES_TOKENS if _contem_sequencia(tokens, alvo)}


def marca_na_descricao(descricao: str) -> Optional[str]:
    """Marca escrita na descrição, ou None. Se duas marcas DIFERENTES
    aparecerem, há conflito e o retorno é None (indeterminada)."""
    marcas = marcas_na_descricao(descricao)
    return next(iter(marcas)) if len(marcas) == 1 else None


def _alias_ambiguo_na_descricao(descricao: str) -> Optional[str]:
    tokens = set(_tokens(descricao))
    return next((a for a in ALIASES_AMBIGUOS if a in tokens), None)


@dataclass(frozen=True)
class DecisaoMarca:
    marca: Optional[str]
    origem: str  # 'descricao' | 'gtin' | 'indeterminada'
    evidencia: str


@dataclass(frozen=True)
class MarcaDoGtin:
    """O que as notas de compra dizem sobre um GTIN: a marca, em quantas notas
    distintas ela aparece e referências de exemplo."""

    marca: str
    notas: int
    exemplos: tuple[str, ...]


class IndiceGtinMarca:
    """GTIN (14 dígitos) -> marca escrita pelas notas de COMPRA que o usam.

    Conta chaves de nota distintas por (GTIN, marca): dois itens da mesma nota
    valem uma nota só. O GTIN só vale com `minimo_notas` notas escrevendo a
    mesma marca; visto com marcas diferentes (em notas de compra) fica
    conflitante e não é usado. Quem alimenta o índice só passa itens de
    compra (ver `motor.atribuir_marcas`)."""

    def __init__(self, minimo_notas: int = MINIMO_NOTAS_MARCA_GTIN) -> None:
        self.minimo_notas = minimo_notas
        # gtin -> marca -> {chave da nota: referência do primeiro item}
        self._notas: dict[str, dict[str, dict[str, str]]] = {}

    def adicionar(
        self,
        gtin_bruto: Optional[str],
        descricao: str,
        referencia: str,
        chave_nota: Optional[str] = None,
    ) -> None:
        """`chave_nota` identifica a nota (sem ela, a própria `referencia`
        conta como a nota)."""
        gtin = gtin_valido(gtin_bruto)
        if gtin is None:
            return
        marca = marca_na_descricao(descricao)
        if marca is None:
            return
        notas = self._notas.setdefault(gtin, {}).setdefault(marca, {})
        notas.setdefault(chave_nota or referencia, referencia)

    def marca_do_gtin(self, gtin_bruto: Optional[str]) -> Optional[MarcaDoGtin]:
        gtin = gtin_valido(gtin_bruto)
        if gtin is None:
            return None
        por_marca = self._notas.get(gtin)
        if not por_marca or len(por_marca) > 1:
            return None  # sem prova ou conflito entre marcas
        ((marca, notas),) = por_marca.items()
        if len(notas) < self.minimo_notas:
            return None
        return MarcaDoGtin(marca, len(notas), tuple(notas.values())[:EXEMPLOS_NA_EVIDENCIA])


def decidir_marca(
    descricao: str, ceans: list[Optional[str]], indice: IndiceGtinMarca
) -> DecisaoMarca:
    """Decide a marca de um item. Ver a ordem no docstring do módulo."""
    marcas = marcas_na_descricao(descricao)
    if len(marcas) == 1:
        marca = next(iter(marcas))
        return DecisaoMarca(marca, "descricao", f"marca escrita na descrição ('{marca.upper()}')")
    if len(marcas) > 1:
        return DecisaoMarca(
            None,
            "indeterminada",
            "mais de uma marca na descrição (" + ", ".join(sorted(m.upper() for m in marcas)) + ")",
        )

    abreviacao = _alias_ambiguo_na_descricao(descricao)

    for cean in ceans:
        achado = indice.marca_do_gtin(cean)
        if achado is None:
            continue
        marca = achado.marca
        plural = "notas de compra que escrevem" if achado.notas > 1 else "nota de compra que escreve"
        bruto = cean.strip()
        normalizado = gtin_valido(bruto)
        if normalizado is not None and normalizado != bruto.zfill(14):
            # GTIN-14 de caixa: a equivalência passa pelo GTIN-13 derivado.
            evidencia = (
                f"GTIN {bruto} (caixa do GTIN-13 {normalizado[1:]}) equivalente ao de {achado.notas} "
                f"{plural} a marca (ex.: {'; '.join(achado.exemplos)})"
            )
        else:
            evidencia = (
                f"GTIN {bruto} igual ao de {achado.notas} {plural} a marca "
                f"(ex.: {'; '.join(achado.exemplos)})"
            )
        if abreviacao is not None:
            if ALIASES_AMBIGUOS[abreviacao] == marca:
                evidencia += f" (abreviação '{abreviacao}' confirmada pelo GTIN)"
            else:
                evidencia += f" (abreviação '{abreviacao}' contradiz o GTIN)"
        return DecisaoMarca(marca, "gtin", evidencia)

    partes = ["sem marca na descrição e sem GTIN válido conhecido"]
    if abreviacao is not None:
        partes = [f"abreviação '{abreviacao}' sem confirmação por GTIN"]
    invalidos = [
        c.strip() for c in ceans if c and c.strip() and gtin_valido(c) is None
    ]
    partes.extend(f"código '{c}' não é GTIN utilizável" for c in dict.fromkeys(invalidos))
    return DecisaoMarca(None, "indeterminada", "; ".join(partes))
