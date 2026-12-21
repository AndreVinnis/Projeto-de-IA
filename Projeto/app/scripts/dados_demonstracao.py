"""
Dados SINTÉTICOS da apresentação do agente de normalização. Sem I/O, determinístico
(semente fixa): o histórico de 100 notas que a demonstração já traz no banco e as
20 notas que a equipe envia ao vivo (pasta `Projeto/notas_apresentacao/`) saem do
mesmo catálogo, por isso um bate com o outro.

Nada aqui vem de nota real: CNPJs, razões sociais e chaves de acesso são inventados.
Quem grava no banco é `garantir_demonstracao.py`; quem escreve os XMLs é
`tests/gerar_notas_apresentacao.py`.

Desenho:
  - Histórico (100 notas, ago-out/2026): 16 produtos já revisados. O fornecedor A
    escreve o nome completo e o B abrevia só as palavras de posição par ("PEIT DE FRANGO").
  - Vocabulário ativo: as abreviações dessas 16 descrições (menos ITAL, que fica para a IA aprender).
  - Notas da apresentação (20): 12 "da regra" (repetição exata do histórico, ou abreviação
    total de um fornecedor novo, que o vocabulário reescreve para uma descrição do histórico)
    e 8 "da IA" (produtos que o histórico não conhece).
"""

import random
from dataclasses import dataclass
from datetime import datetime, timedelta

SEMENTE = 20261221

CLIENTE_CNPJ = "98765432000198"
CLIENTE_NOME = "CLIENTE EXEMPLO LTDA"

FORNECEDORES = {
    "A": ("11222333000181", "DISTRIBUIDORA ALFA LTDA"),
    "B": ("22333444000162", "ATACADO BETA COMERCIO LTDA"),
    "C": ("33444555000143", "FRIGORIFICO GAMA COMERCIAL LTDA"),
    "D": ("44555666000124", "COMERCIAL DELTA EIRELI"),
}

# palavra completa -> abreviada
ABREVIACOES = {
    "FRANGO": "FRGO", "PEITO": "PEIT", "LINGUICA": "LING", "TOSCANA": "TOSC", "CALABRESA": "CALAB",
    "DEFUMADO": "DEFUM", "PRESUNTO": "PRES", "COZIDO": "COZ", "MUSSARELA": "MUSS",
    "HAMBURGUER": "HAMB", "BOVINO": "BOV", "SUINO": "SUIN", "COSTELA": "COSTL",
    "REQUEIJAO": "REQ", "CREMOSO": "CREM", "MANTEIGA": "MANT", "SALSICHA": "SALS",
    "MORTADELA": "MORT", "SOBRECOXA": "SOBRECX", "ITALIANO": "ITAL",
}
# Fica de fora do vocabulário ativo de propósito: a IA aprende (e o humano ativa) ao vivo.
SEM_REGRA = {"ITALIANO"}


@dataclass(frozen=True)
class Produto:
    id: str
    base: str
    marca: str
    ncm: str
    tamanho: str
    preco: float

    @property
    def nome_canonico(self) -> str:
        return f"{self.base} {self.marca}"


_CATALOGO = [
    # no histórico (revisados)
    ("P01", "PEITO DE FRANGO", "SADIA", "02071400", "1KG", 18.9),
    ("P02", "COXA E SOBRECOXA DE FRANGO", "SEARA", "02071400", "1KG", 12.5),
    ("P03", "LINGUICA TOSCANA", "AURORA", "16010000", "5KG", 21.0),
    ("P04", "LINGUICA CALABRESA DEFUMADO", "SEARA", "16010000", "2KG", 24.5),
    ("P05", "PRESUNTO COZIDO", "PERDIGAO", "16024900", "3KG", 29.9),
    ("P06", "MORTADELA DEFUMADO", "FRIMESA", "16010000", "1KG", 15.2),
    ("P07", "QUEIJO MUSSARELA", "FRIMESA", "04061010", "4KG", 38.0),
    ("P08", "HAMBURGUER BOVINO", "SEARA", "16025000", "672G", 27.6),
    ("P09", "COSTELA SUINO", "AURORA", "02032900", "1KG", 19.4),
    ("P10", "BACON DEFUMADO", "SADIA", "02101900", "1KG", 36.8),
    ("P11", "SALSICHA HOT DOG", "PERDIGAO", "16010000", "3KG", 14.7),
    ("P12", "REQUEIJAO CREMOSO", "BATAVO", "04061010", "1KG", 17.3),
    ("P13", "MANTEIGA COM SAL", "BATAVO", "04051000", "500G", 31.0),
    ("P14", "PATINHO BOVINO", "FRIBOI", "02023000", "1KG", 41.2),
    ("P15", "ACEM BOVINO", "FRIBOI", "02023000", "1KG", 33.5),
    ("P16", "LOMBO SUINO", "SEARA", "02031200", "1KG", 22.8),
    # novos (só aparecem nas notas da apresentação, a IA precisa propor)
    ("P17", "PEITO DE PERU DEFUMADO", "SADIA", "16022000", "2KG", 44.0),
    ("P18", "NUGGETS DE FRANGO", "SEARA", "16023200", "300G", 16.4),
    ("P19", "SALAME ITALIANO", "PERDIGAO", "16010000", "500G", 26.3),
    ("P20", "COXINHA DA ASA DE FRANGO", "AURORA", "02071400", "1KG", 14.1),
    ("P21", "PERNIL SUINO", "AURORA", "02032200", "1KG", 20.9),
    ("P22", "FILE DE PEITO DE FRANGO", "SADIA", "02071400", "1KG", 23.7),
    ("P23", "LINGUICA FRESCAL", "REZENDE", "16010000", "5KG", 19.8),
    ("P24", "PRESUNTO DEFUMADO", "NOBRE", "16024900", "3KG", 32.4),
]
PRODUTOS = {linha[0]: Produto(*linha) for linha in _CATALOGO}
HISTORICO_IDS = [f"P{n:02d}" for n in range(1, 17)]
NOVOS_IDS = [f"P{n:02d}" for n in range(17, 25)]

# Produtos que o fornecedor B escreve abreviado no histórico (o resto ele escreve completo).
B_ABREVIA = {"P01", "P02", "P03", "P04", "P05", "P08", "P09", "P12", "P14", "P16"}


def descricao(produto: Produto, estilo: str) -> str:
    """completo | abrev (todas as palavras abreviáveis) | par (só as de posição par)."""
    palavras = produto.base.split()
    if estilo != "completo":
        palavras = [
            ABREVIACOES.get(p, p) if estilo == "abrev" or indice % 2 == 0 else p
            for indice, p in enumerate(palavras)
        ]
    return " ".join(palavras + [produto.marca, produto.tamanho])


def vocabulario() -> list[tuple[str, str]]:
    """(termo_origem, termo_destino) das regras ativas na demonstração."""
    return [(abrev, completa) for completa, abrev in ABREVIACOES.items() if completa not in SEM_REGRA]


@dataclass(frozen=True)
class ItemDemo:
    produto_id: str
    descricao: str
    quantidade: float
    preco: float


@dataclass(frozen=True)
class NotaDemo:
    chave: str
    numero: str
    emitente_cnpj: str
    emitente_nome: str
    emissao: datetime
    itens: tuple[ItemDemo, ...]

    @property
    def valor_total(self) -> float:
        return round(sum(round(i.quantidade * i.preco, 2) for i in self.itens), 2)


def _chave(aamm: str, cnpj: str, seq: int) -> str:
    # 44 dígitos únicos. Não é chave real nem validável na SEFAZ.
    return f"35{aamm}{cnpj}55001{seq:09d}1{seq:08d}0"


def _item(produto: Produto, estilo: str, aleatorio: random.Random) -> ItemDemo:
    return ItemDemo(
        produto.id, descricao(produto, estilo),
        float(aleatorio.randint(5, 40)), round(produto.preco * aleatorio.uniform(0.95, 1.08), 4),
    )


def historico() -> list[NotaDemo]:
    """As 100 notas que já estão no banco: itens vinculados a um dos 16 canônicos."""
    aleatorio = random.Random(SEMENTE)
    notas = []
    for seq in range(1, 101):
        fornecedor = "A" if seq % 5 in (1, 2, 3) else "B"  # 60 do A, 40 do B
        cnpj, nome = FORNECEDORES[fornecedor]
        quantidade = 2 + seq % 2
        itens = []
        for k in range(quantidade):  # rodízio garante que os 16 produtos aparecem e que não repetem na nota
            produto = PRODUTOS[HISTORICO_IDS[(seq * 3 + k) % 16]]
            estilo = "par" if fornecedor == "B" and produto.id in B_ABREVIA else "completo"
            itens.append(_item(produto, estilo, aleatorio))
        notas.append(NotaDemo(
            chave=_chave("2611", cnpj, 900000 + seq), numero=str(9000 + seq),
            emitente_cnpj=cnpj, emitente_nome=nome,
            emissao=datetime(2026, 8, 1) + timedelta(hours=seq * 21),
            itens=tuple(itens),
        ))
    return notas


def _produtos_so_pela_regra() -> list[Produto]:
    """Produtos do histórico cuja escrita 'abrev' é nova (não é nenhuma descrição do histórico)."""
    ja_escritas = {i.descricao for nota in historico() for i in nota.itens}
    return [
        PRODUTOS[i] for i in HISTORICO_IDS
        if descricao(PRODUTOS[i], "abrev") not in ja_escritas
    ]


def apresentacao() -> list[tuple[NotaDemo, str]]:
    """As 20 notas da pasta `notas_apresentacao`, cada uma com o desfecho esperado ('regra' | 'ia')."""
    aleatorio = random.Random(SEMENTE + 1)
    elegiveis = _produtos_so_pela_regra()
    notas: list[tuple[NotaDemo, str]] = []
    seq = 0

    def nova(fornecedor: str, itens: list[ItemDemo], esperado: str) -> None:
        nonlocal seq
        seq += 1
        cnpj, nome = FORNECEDORES[fornecedor]
        notas.append((NotaDemo(
            chave=_chave("2612", cnpj, 910000 + seq), numero=str(9100 + seq),
            emitente_cnpj=cnpj, emitente_nome=nome,
            emissao=datetime(2026, 12, 1) + timedelta(hours=seq * 13), itens=tuple(itens),
        ), esperado))

    # 8 notas da regra: fornecedor C escreve tudo abreviado, o vocabulário reescreve para o histórico.
    for n in range(8):
        escolhidos = [elegiveis[(n * 2 + k) % len(elegiveis)] for k in range(2)]
        nova("C", [_item(p, "abrev", aleatorio) for p in escolhidos], "regra")
    # 4 notas da regra: repetição exata do histórico (nome completo), sem precisar de vocabulário.
    for n in range(4):
        escolhidos = [PRODUTOS[HISTORICO_IDS[(n * 4 + 1 + k * 5) % 16]] for k in range(2)]
        nova("A", [_item(p, "completo", aleatorio) for p in escolhidos], "regra")
    # 8 notas da IA: produtos que o histórico não conhece, em escritas diferentes (ensina vocabulário novo).
    for estilo, fornecedor in (("abrev", "D"), ("completo", "A")):
        for n in range(4):
            escolhidos = [PRODUTOS[NOVOS_IDS[n * 2 + k]] for k in range(2)]
            nova(fornecedor, [_item(p, estilo, aleatorio) for p in escolhidos], "ia")
    return notas
