"""Arquivo compartilhado com notas-sefaz produtos/triagem_nucleo.py; não editar sem a sincronia descrita no README do notas-sefaz.

Texto e chave de produto e triagem por regra (SIM exato e classes medidas), sem
dependências da aplicação e sem I/O. Marcas e listas do repo entram por parâmetro.
"""

import re
import unicodedata
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal

VERSAO_NUCLEO = "2"

CLASSES = ("SIM", "TALVEZ_SIM", "TALVEZ_NAO", "NAO")
CONFIANCA_SIM = Decimal("0.9900")
TAMANHO_MAX_MOTIVO = 500

VAZIAS = {
    "DE", "DA", "DO", "DAS", "DOS", "E", "C", "S", "COM", "SEM", "P", "PARA", "A", "O", "EM",
    "NA", "NO",
}
GENERICAS = {
    "TIPO", "CONG", "CONGELADO", "CONGELADA", "RESF", "RESFRIADO", "RESFRIADA", "IND",
    "INDIV", "INDIVIDUAL", "INT", "INTEIRO", "INTEIRA", "GRANEL", "PCT", "PACOTE", "CAIXA", "UND",
    "UNID", "DEF", "DEFUMADO", "DEFUMADA", "TEMP", "TEMPERADO", "TEMPERADA", "NAT", "NATURA", "TRAD",
    "TRADICIONAL", "ESPECIAL", "EXTRA", "PREMIUM", "NOVO", "NOVA", "FINO", "FINA", "GROSSO", "GROSSA",
    "BOVINO", "BOVINA", "BOV", "SUINO", "SUINA", "SUI", "AVE", "AVES", "CARNE", "CARNES", "CORTE",
    "CORTES", "FATIADO", "FATIADA", "MOIDO", "MOIDA", "DESOSSADO", "DESOSSADA", "BANDEJA", "PEDACO",
    "PEDACOS", "PECA", "PECAS", "CONGELADOS", "CONGELADAS", "RESFRIADOS", "RESFRIADAS", "DEFUMADOS",
    "DEFUMADAS", "TEMPERADOS", "TEMPERADAS",
}


def normalizar(s: str) -> str:
    """Maiúsculas, sem acento, não alfanumérico vira espaço, espaços colapsados."""
    decomposto = unicodedata.normalize("NFD", s or "")
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c))
    limpo = "".join(c if c.isalnum() else " " for c in sem_acento.upper())
    return " ".join(limpo.split())


def tokens(texto: str) -> list[str]:
    """Tokens do texto separados por espaço em branco, como estão (sem normalizar)."""
    return texto.split()


def contem_sequencia(descricao: str, trecho: str) -> bool:
    """True se os tokens de `trecho` aparecem contíguos e na mesma ordem entre os
    tokens de `descricao`. Compara os tokens como estão (sem normalizar).
    Trecho vazio dá False."""
    d, t = tokens(descricao), tokens(trecho)
    if not t:
        return False
    return any(d[i:i + len(t)] == t for i in range(len(d) - len(t) + 1))


# ------------------------------------------------------------ tamanho de embalagem

_NUM = r"\d+(?:[.,]\d+)?"
_UNIDADES = r"(?:KGS?|GRS?|G|MLS?|LTS?|L|UNDS?|UNIDS?|UN|PCTS?|PCS?|PC|CXA|CX)"

# Ordem importa: o mais específico primeiro.
_PADROES_EMBALAGEM = [
    # "12 X 500 G", "6x1L"
    re.compile(rf"(?<![A-Z0-9])\d+\s*X\s*{_NUM}\s*{_UNIDADES}(?![A-Z0-9])", re.IGNORECASE),
    # "5KG", "5,5 KG", "350ML", "4PCT", "20 UN"
    re.compile(rf"(?<![A-Z0-9]){_NUM}\s*{_UNIDADES}(?![A-Z0-9])", re.IGNORECASE),
    # "C/20", "C / 12", ou o "C/" que sobrou depois de o peso sair ("C/20 KG").
    # "C/ OSSO" (com osso) não é quantidade por caixa e fica.
    re.compile(r"(?<![A-Z0-9])C\s*/\s*(?:\d+|(?!\s*[^\W\d_]))(?![A-Z0-9])", re.IGNORECASE),
]
# Tokens soltos de embalagem/unidade ("CX", "KG" depois de o número já ter saído).
_RE_TOKEN_SOLTO = re.compile(
    r"(?<![A-Z0-9])(?:CXA|CX|PCT|PC|UNID|UND|UN|KG|GR|G|ML|LT|L)(?![A-Z0-9])", re.IGNORECASE
)
_RE_SEPARADORES_NAS_PONTAS = re.compile(r"^[\s\-–—,;./]+|[\s\-–—,;./]+$")

# ------------------------------------------------- conservação e embalagem/apresentação

# Estado de conservação: não muda o produto.
TERMOS_CONSERVACAO: set[str] = {
    "CONGELADO", "CONGELADA", "CONGELADOS", "CONGELADAS", "CONG", "CG", "CNG",
    "RESFRIADO", "RESFRIADA", "RESFRIADOS", "RESFRIADAS", "RESF",
    "REFRIGERADO", "REFRIGERADA", "REFRIGERADOS", "REFRIGERADAS",
    "IN NATURA",
}

# Embalagem/apresentação: não muda o produto. "INT" fica de fora de propósito
# (pode ser "integral": ARROZ INT, LEITE INT) e vai para a dúvida.
TERMOS_EMBALAGEM: set[str] = {
    "IWP", "PVAR", "A VACUO", "VACUO", "BANDEJA", "BANDEJAS", "BDJ", "CX", "PCT",
    "CAIXA", "PACOTE", "EMBALADO", "EMBALADA",
    "A GRANEL", "GRANEL", "INTEIRO", "INTEIRA", "INTEIROS", "INTEIRAS",
}

# Na dúvida, o sistema não decide: o termo fica no nome e o canônico é listado
# para o escritório.
TERMOS_EM_DUVIDA: set[str] = {
    "INT", "FATIADO", "FATIADA", "FATIADOS", "FATIADAS", "MOIDO", "MOIDA",
    "PICADO", "PICADA", "CUBOS", "TIRAS", "PEDACOS", "DESOSSADO", "DESOSSADA",
    "SEM OSSO", "COM OSSO", "SEM PELE", "COM PELE",
    # "C/ OSSO", "S/ PELE": a barra some na normalização
    "C OSSO", "S OSSO", "C PELE", "S PELE",
}

# Abreviações e flexões que só valem para a CHAVE de comparação (o nome
# gravado não é reescrito).
ABREVIACOES: dict[str, str] = {"SUI": "SUINO", "SUIN": "SUINO", "SUINA": "SUINO"}


def _sequencias(termos: set[str]) -> list[tuple[str, ...]]:
    """Termos como sequência de tokens, os mais longos primeiro ("A VACUO"
    antes de "VACUO", senão sobraria o "A")."""
    return sorted({tuple(t.split()) for t in termos}, key=lambda s: (-len(s), s))


_REMOVIVEIS = _sequencias(TERMOS_CONSERVACAO | TERMOS_EMBALAGEM)
_DUVIDA = _sequencias(TERMOS_EM_DUVIDA)

_RE_PALAVRA = re.compile(r"[^\W_]+")


def _posicoes(palavras: list[str], sequencias: list[tuple[str, ...]]) -> list[tuple[int, tuple[str, ...]]]:
    """(início, sequência) de cada ocorrência, sem sobreposição, da esquerda
    para a direita."""
    achados = []
    i = 0
    while i < len(palavras):
        for seq in sequencias:
            if tuple(palavras[i : i + len(seq)]) == seq:
                achados.append((i, seq))
                i += len(seq)
                break
        else:
            i += 1
    return achados


def _arrumar(texto: str, original: str) -> str:
    texto = re.sub(r"[(\[]\s*[)\]]", " ", texto)  # "()" que ficou vazio
    texto = re.sub(r"(?<=\s)[.,;]+(?=\s|$)", " ", texto)  # "Cong." saiu e sobrou o "."
    texto = re.sub(r",(?:\s*,)+", ",", texto)  # "Frango, , Sadia"
    texto = re.sub(r"(?<=\s)[-–—](?=[^\W\d_])", "", texto)  # "Suíno -Sadia"
    texto = re.sub(r"(?:\s*[-–—]\s*){2,}", " - ", texto)  # "A - - B" (saiu algo do meio)
    texto = re.sub(r"\s+", " ", texto)
    texto = _RE_SEPARADORES_NAS_PONTAS.sub("", texto).strip()
    return texto or original.strip()


def limpar_nome_embalagem(nome: str) -> str:
    """Nome sem peso, volume, quantidade por caixa e tokens de embalagem,
    preservando acento e caixa do que sobra. Se a limpeza esvaziar o nome,
    devolve o original."""
    limpo = nome
    for padrao in _PADROES_EMBALAGEM:
        limpo = padrao.sub(" ", limpo)
    limpo = _RE_TOKEN_SOLTO.sub(" ", limpo)
    return _arrumar(limpo, nome)


def _remover_termos(texto: str, sequencias: list[tuple[str, ...]]) -> str:
    """Tira do texto as palavras que formam uma das sequências (comparadas
    sem acento e sem caixa), mantendo o resto como estava."""
    palavras = list(_RE_PALAVRA.finditer(texto))
    normalizadas = [normalizar(p.group()) for p in palavras]
    remover = set()
    for inicio, seq in _posicoes(normalizadas, sequencias):
        remover.update(range(inicio, inicio + len(seq)))
    partes = []
    ultimo = 0
    for i in sorted(remover):
        partes.append(texto[ultimo : palavras[i].start()])
        ultimo = palavras[i].end()
    partes.append(texto[ultimo:])
    return "".join(partes)


def limpar_nome(nome: str) -> str:
    """Nome sem tamanho de embalagem, sem estado de conservação e sem
    embalagem/apresentação, preservando acento e caixa do que sobra. É o nome
    gravado no canônico novo. Se a limpeza esvaziar o nome, devolve o
    original."""
    limpo = _remover_termos(limpar_nome_embalagem(nome), _REMOVIVEIS)
    return _arrumar(limpo, nome)


def sequencias_da_marca(
    marca: str | None, aliases_por_marca: Iterable[tuple[str, Sequence[str]]]
) -> list[tuple[str, ...]]:
    """A marca e os aliases dela, como sequências de tokens normalizados, das mais
    longas para as mais curtas (empate em ordem alfabética). Sem marca, devolve
    [("SEM", "MARCA")], para tirar da chave o sufixo "(sem marca)" que o chamador
    pode ter posto no nome do produto sem marca."""
    if not marca:
        return [("SEM", "MARCA")]
    alvo = normalizar(marca)
    textos = {alvo}
    for nome, aliases in aliases_por_marca:
        if normalizar(nome) == alvo:
            textos.update(normalizar(a) for a in aliases)
    return sorted({tuple(t.split()) for t in textos if t}, key=lambda s: (-len(s), s))


def _sequencias_validas(sequencias_marca: Iterable[Sequence[str]]) -> list[tuple[str, ...]]:
    validas = []
    for sequencia in sequencias_marca:
        if isinstance(sequencia, str):
            raise TypeError(f"sequencias_marca deve conter sequências de tokens, não str: {sequencia!r}")
        tupla = tuple(sequencia)
        if not tupla:
            raise ValueError("sequencias_marca não pode conter sequência vazia")
        for token in tupla:
            if not isinstance(token, str):
                raise TypeError(f"token de sequencias_marca deve ser str: {token!r}")
            if normalizar(token) != token or len(token.split()) != 1:
                raise ValueError(f"token de sequencias_marca deve ser uma palavra normalizada: {token!r}")
        validas.append(tupla)
    return validas


def _chave_tokens(
    palavras: list[str],
    sequencias_marca: Sequence[tuple[str, ...]],
    palavras_comuns: Collection[str],
    antes_de_palavra_comum: Collection[str],
    sem_duvida: bool,
) -> str:
    sequencias = list(_REMOVIVEIS) + _sequencias_validas(sequencias_marca)
    if sem_duvida:
        sequencias += _DUVIDA
    sequencias.sort(key=lambda s: (-len(s), s))
    removidos = set()
    for inicio, seq in _posicoes(palavras, sequencias):
        comum = len(seq) == 1 and seq[0] in palavras_comuns
        if comum and inicio > 0 and palavras[inicio - 1] in antes_de_palavra_comum:
            # palavra comum logo depois de palavra que a antecede ("CORTE NOBRE"), não é a marca
            continue
        removidos.update(range(inicio, inicio + len(seq)))
    restantes = [ABREVIACOES.get(t, t) for i, t in enumerate(palavras) if i not in removidos]
    return " ".join(restantes)


def chave(
    nome: str,
    sequencias_marca: Sequence[tuple[str, ...]],
    palavras_comuns: Collection[str],
    antes_de_palavra_comum: Collection[str],
    sem_duvida: bool = False,
) -> str:
    """Nome normalizado para comparação, sem os termos e a marca informados.

    Sequência de marca vazia ou token não normalizado de uma palavra levanta
    ValueError. Sequência str ou token que não seja str levanta TypeError.
    """
    palavras = normalizar(limpar_nome_embalagem(nome)).split()
    return _chave_tokens(
        palavras, sequencias_marca, palavras_comuns, antes_de_palavra_comum, sem_duvida
    )


def termos_em_duvida(nome: str) -> set[str]:
    """Termos em dúvida escritos no nome (sem acento, em maiúsculas)."""
    palavras = normalizar(nome).split()
    return {" ".join(seq) for _, seq in _posicoes(palavras, _DUVIDA)}


# -------------------------------------------------------------- triagem por regra


def ncm_completo(ncm: str | None) -> bool:
    return re.fullmatch(r"[0-9]{8}", ncm or "") is not None and ncm != "00000000"


def chave_de_triagem(
    nome: str,
    marca: str | None,
    aliases_por_marca: Iterable[tuple[str, Sequence[str]]],
    palavras_comuns: Collection[str],
    antes_de_palavra_comum: Collection[str],
) -> str:
    return chave(
        nome, sequencias_da_marca(marca, aliases_por_marca),
        palavras_comuns, antes_de_palavra_comum,
    )


def _tokens_de_marca(aliases_por_marca: Iterable[tuple[str, Sequence[str]]]) -> frozenset[str]:
    return frozenset(
        palavra
        for nome, aliases in aliases_por_marca
        for texto in (nome, *aliases)
        for palavra in normalizar(texto).split()
    )


def _palavras_de_identidade(texto_chave: str, marcas: Collection[str]) -> list[str]:
    return [
        t for t in texto_chave.split()
        if len(re.findall(r"[A-Z]", t)) >= 3
        and t not in VAZIAS and t not in GENERICAS and t not in marcas
    ]


def palavras_de_identidade(
    texto_chave: str, aliases_por_marca: Iterable[tuple[str, Sequence[str]]]
) -> list[str]:
    return _palavras_de_identidade(texto_chave, _tokens_de_marca(aliases_por_marca))


@dataclass(frozen=True)
class ItemTriagem:
    id: int
    descricao: str
    marca: str | None
    ncm: str | None


@dataclass(frozen=True)
class CanonicoTriagem:
    id: int
    nome: str
    marca_efetiva: str | None
    ncm4: frozenset[str]
    itens_vinculados: int


@dataclass(frozen=True)
class GrupoHistorico:
    descricao_norm: str
    chave: str
    marca_norm: str
    ncm: str
    canonico_id: int
    itens: int


@dataclass(frozen=True)
class ContextoTriagem:
    historico: tuple[GrupoHistorico, ...]
    canonicos: tuple[CanonicoTriagem, ...]
    recusas: frozenset[tuple[str, str, int]]
    aliases_por_marca: tuple[tuple[str, tuple[str, ...]], ...]
    palavras_comuns: frozenset[str]
    antes_de_palavra_comum: frozenset[str]
    _grupos: dict[tuple[str, str, str], tuple[GrupoHistorico, ...]] = field(
        init=False, repr=False, compare=False,
    )
    _ids_historico: dict[tuple[str, str], tuple[int, ...]] = field(
        init=False, repr=False, compare=False,
    )
    _canonicos: dict[int, CanonicoTriagem] = field(init=False, repr=False, compare=False)
    _ids_nomes: dict[tuple[str, str], tuple[int, ...]] = field(
        init=False, repr=False, compare=False,
    )
    _palavras_por_marca: dict[str, frozenset[str]] = field(init=False, repr=False, compare=False)
    _tokens_marca: frozenset[str] = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        grupos = {}
        ids_historico = {}
        for grupo in self.historico:
            grupos.setdefault((grupo.descricao_norm, grupo.marca_norm, grupo.ncm), []).append(grupo)
            ids_historico.setdefault((grupo.marca_norm, grupo.chave), set()).add(grupo.canonico_id)
        canonicos = {}
        ids_nomes = {}
        palavras_por_marca = {}
        for canonico in self.canonicos:
            if canonico.id in canonicos:
                raise ValueError(f"id de canônico repetido: {canonico.id}")
            canonicos[canonico.id] = canonico
            if canonico.itens_vinculados < 1:
                continue
            mn = normalizar(canonico.marca_efetiva or "")
            k = chave_de_triagem(
                canonico.nome, canonico.marca_efetiva, self.aliases_por_marca,
                self.palavras_comuns, self.antes_de_palavra_comum,
            )
            ids_nomes.setdefault((mn, k), set()).add(canonico.id)
            palavras_por_marca.setdefault(mn, set()).update(k.split())
        object.__setattr__(self, "_grupos", {k: tuple(v) for k, v in grupos.items()})
        object.__setattr__(self, "_ids_historico", {k: tuple(sorted(v)) for k, v in ids_historico.items()})
        object.__setattr__(self, "_canonicos", canonicos)
        object.__setattr__(self, "_ids_nomes", {k: tuple(sorted(v)) for k, v in ids_nomes.items()})
        object.__setattr__(self, "_palavras_por_marca", {k: frozenset(v) for k, v in palavras_por_marca.items()})
        object.__setattr__(self, "_tokens_marca", _tokens_de_marca(self.aliases_por_marca))


@dataclass(frozen=True)
class ResultadoTriagem:
    classe: str
    canonico_id: int | None
    motivo: str
    trava: int | None
    itens_historico: int
    confianca: Decimal | None

    def __post_init__(self):
        if self.classe not in CLASSES:
            raise ValueError(f"classe de triagem desconhecida: {self.classe!r}")


def triar(item: ItemTriagem, contexto: ContextoTriagem) -> ResultadoTriagem:
    """SIM exige precedente exato; as demais classes apenas medem candidatos."""
    def resultado(classe, motivo, canonico_id=None, trava=None, total=0):
        return ResultadoTriagem(
            classe, canonico_id, motivo[:TAMANHO_MAX_MOTIVO], trava, total,
            CONFIANCA_SIM if classe == "SIM" else None,
        )

    d, m, n = item.descricao or "", item.marca, item.ncm
    if not ncm_completo(n):
        return resultado("TALVEZ_NAO", "sem NCM completo", trava=1)
    dn, mn = normalizar(d), normalizar(m or "")
    k = chave_de_triagem(
        d, m, contexto.aliases_por_marca, contexto.palavras_comuns,
        contexto.antes_de_palavra_comum,
    )
    identidade = _palavras_de_identidade(k, contexto._tokens_marca)
    if not identidade:
        return resultado("TALVEZ_NAO", "descrição genérica", trava=2)
    historico = contexto._grupos.get((dn, mn, n), ())
    if historico:
        total = sum(g.itens for g in historico)
        ids = {g.canonico_id for g in historico}
        if len(ids) > 1:
            return resultado("TALVEZ_NAO", "vinculada a canônicos diferentes", trava=4, total=total)
        x = next(iter(ids))
        canonico = contexto._canonicos.get(x)
        if canonico is None:
            return resultado("TALVEZ_NAO", "canônico inexistente no caso", x, 5, total)
        if normalizar(canonico.marca_efetiva or "") != mn:
            return resultado("TALVEZ_NAO", "canônico de outra marca", x, 5, total)
        if (dn, mn, x) in contexto.recusas:
            return resultado(
                "TALVEZ_NAO", f'você rejeitou ou corrigiu "{canonico.nome}" para esta descrição',
                x, 6, total,
            )
        quantidade = "item" if total == 1 else "itens"
        return resultado(
            "SIM", f'Mesma descrição, marca e NCM {n} já vinculados por você a '
            f'"{canonico.nome}" em {total} {quantidade}.', x, total=total,
        )

    xa = contexto._ids_historico.get((mn, k), ())
    xb = contexto._ids_nomes.get((mn, k), ())
    if len(xa) > 1 or len(xb) > 1 or (xa and xb and xa != xb):
        return resultado("TALVEZ_NAO", "candidatos divergentes")
    candidatos = xa or xb
    if candidatos:
        x = candidatos[0]
        canonico = contexto._canonicos.get(x)
        if (
            canonico is not None
            and normalizar(canonico.marca_efetiva or "") == mn
            and (dn, mn, x) not in contexto.recusas
            and n[:4] in canonico.ncm4
        ):
            return resultado("TALVEZ_SIM", "mesmo nome de produto já validado", x)
        return resultado("TALVEZ_NAO", "candidato sem a mesma marca, recusado ou de outro NCM", x)
    palavras = contexto._palavras_por_marca.get(mn, frozenset())
    if any(p in palavras for p in identidade):
        return resultado("TALVEZ_NAO", "palavra em comum com produto validado")
    return resultado("NAO", "sem precedente")
