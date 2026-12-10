"""
Sinais automáticos de fator para os itens que a conversão deixou FORA (puro:
sem banco, sem IA, tudo Decimal).

Um sinal NUNCA aplica o fator: o item continua fora da conta e a sugestão só
pré-preenche a fila de normalização de quantidade, onde um humano cria a
regra. Por isso a confiança é no máximo `media` (a "alta" é só o que já é
automático hoje e o fator vindo de regra humana).

Sinais, na ordem de prioridade (`sugerir_fator`):

- S4 histórico: outros itens do MESMO caso já resolvidos com o mesmo GTIN
  válido ou o mesmo canônico, a mesma família de uCom e o mesmo contador. Todos
  com o mesmo fator: média. Fatores conflitantes: baixa, citando os fatores.
- S1 qTrib/qCom: uTrib da família UN ou PCT com qTrib/qCom = k inteiro > 1.
  Na unidade de contagem igual à família do uTrib o fator é k. Em KG, com peso
  único na descrição, é k x peso. A "tributável suspeita" (uTrib KG com qTrib
  igual a qCom) nunca vira sinal.
- S2 contador colado (FD10) com peso na descrição, unidade de contagem KG: duas
  hipóteses, A = n x peso e B = peso (peso total do fardo).
- S3 GTIN-14 de caixa (indicador 1 a 8): só evidência textual de que a unidade
  comercial é uma embalagem, favorece a hipótese A no texto. Não decide nem
  muda a confiança.
- S5 desempate por preço entre hipóteses concorrentes (S1/S2): a referência é a
  mediana do preço por unidade de contagem dos itens do mesmo produto já
  resolvidos e que entraram, com pelo menos 2 itens. Preço da hipótese =
  vProd / (qCom x fator). "Clara" = exatamente UMA hipótese dentro da faixa de
  `conferir_preco_por_kg`. Clara: média com essa hipótese. Não clara ou sem
  referência: baixa, com as hipóteses e os preços na evidência.

Hipótese única de S1 (sem S2 concorrente): média. Sinais divergentes: baixa.
Baixa nunca traz fator (`fator` None): é só a evidência para o humano.
"""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Mapping, Optional, Sequence

from app.contagem.conversao import (
    _UNIDADES_EMBALAGEM,
    _contador_colado,
    _fmt,
    _fmt_moeda,
    _unidade_base,
    conferir_preco_por_kg,
    familia_de_contagem,
    mediana,
)
from app.contagem.gtin import gtin_valido
from app.contagem.regras_conversao import peso_unitario_na_descricao

CONFIANCA_MEDIA = "media"
CONFIANCA_BAIXA = "baixa"

# Mínimo de itens da referência de preço (o mesmo do alerta de preço do motor).
MINIMO_ITENS_REFERENCIA = 2

_ESCALA = Decimal("0.000001")


@dataclass(frozen=True)
class SugestaoFator:
    """Sugestão para a fila. `fator` é "unidade por unidade comercial" na
    `unidade` sugerida; None quando só há evidência (confiança baixa)."""

    fator: Optional[Decimal]
    unidade: str
    confianca: str  # "media" | "baixa"
    evidencia: str


@dataclass(frozen=True)
class DadosItem:
    """O que os sinais precisam do item (já carregado, sem banco)."""

    unidade_com: Optional[str]
    quantidade_com: Optional[Decimal]
    unidade_trib: Optional[str]
    quantidade_trib: Optional[Decimal]
    descricao: Optional[str]
    valor_total: Optional[Decimal] = None
    canonico_id: Optional[int] = None
    gtin: Optional[str] = None  # GTIN válido normalizado (gtin.gtin_valido)
    gtins_brutos: tuple[str, ...] = ()  # cEAN/cEANTrib como vieram na nota
    descricao_normalizada: str = ""


@dataclass(frozen=True)
class ReferenciaPreco:
    """Mediana do preço por unidade de contagem de um produto, e de quantos
    itens ela saiu."""

    mediana: Decimal
    itens: int


# Chave do histórico: ("gtin"|"canonico", valor, familia da uCom, contador).
IndiceFatores = dict[tuple, list[tuple[Decimal, str]]]
# Chave de preço: (unidade, "canonico"|"gtin"|"descricao", valor).
ReferenciasPreco = Mapping[tuple, ReferenciaPreco]


def _fator_chave(fator: Decimal) -> Decimal:
    return fator.quantize(_ESCALA)


def _chaves_historico(
    canonico_id: Optional[int], gtin: Optional[str], unidade_com: Optional[str]
) -> list[tuple]:
    familia = _unidade_base(unidade_com)
    contador = _contador_colado(unidade_com)
    chaves: list[tuple] = []
    if gtin:
        chaves.append(("gtin", gtin, familia, contador))
    if canonico_id is not None:
        chaves.append(("canonico", canonico_id, familia, contador))
    return chaves


def registrar_fator(
    indice: IndiceFatores,
    *,
    canonico_id: Optional[int],
    gtin: Optional[str],
    unidade_com: Optional[str],
    fator: Decimal,
    unidade: str,
) -> None:
    """Guarda o fator de um item JÁ resolvido (conversão aplicada, inclusive
    por regra) para o histórico (S4)."""
    for chave in _chaves_historico(canonico_id, gtin, unidade_com):
        indice.setdefault(chave, []).append((_fator_chave(fator), unidade))


def chave_preco(
    unidade: str, canonico_id: Optional[int], gtin: Optional[str], descricao_normalizada: str
) -> Optional[tuple]:
    """Chave do "mesmo produto" para a referência de preço: canônico; sem
    canônico, GTIN válido; sem GTIN, descrição normalizada."""
    if canonico_id is not None:
        return (unidade, "canonico", canonico_id)
    if gtin:
        return (unidade, "gtin", gtin)
    if descricao_normalizada:
        return (unidade, "descricao", descricao_normalizada)
    return None


def construir_referencias_preco(
    amostras: Iterable[tuple[Optional[tuple], Decimal]],
) -> dict[tuple, ReferenciaPreco]:
    """(chave, preço por unidade de contagem) -> mediana por chave, só com
    `MINIMO_ITENS_REFERENCIA` itens ou mais."""
    por_chave: dict[tuple, list[Decimal]] = defaultdict(list)
    for chave, preco in amostras:
        if chave is not None and preco > 0:
            por_chave[chave].append(preco)
    referencias: dict[tuple, ReferenciaPreco] = {}
    for chave, precos in por_chave.items():
        if len(precos) >= MINIMO_ITENS_REFERENCIA:
            referencias[chave] = ReferenciaPreco(mediana(precos), len(precos))
    return referencias


def indicador_gtin_caixa(codigo: Optional[str]) -> Optional[str]:
    """Indicador (1 a 8) de um GTIN-14 válido de caixa, ou None."""
    if codigo is None:
        return None
    bruto = codigo.strip()
    if len(bruto) == 14 and bruto[0] in "12345678" and gtin_valido(bruto) is not None:
        return bruto[0]
    return None


@dataclass(frozen=True)
class _Hipotese:
    fator: Decimal
    descricao: str  # "10 x 1 kg", "peso total 1 kg", "10 unidades por embalagem"
    origens: tuple[str, ...]  # ("S1",), ("S2",), ("S1", "S2")


def _hipoteses(item: DadosItem, unidade_contagem: str) -> list[_Hipotese]:
    """Hipóteses de S1 e S2, juntando as que dão o mesmo fator."""
    achadas: list[_Hipotese] = []
    qcom, qtrib = item.quantidade_com, item.quantidade_trib

    # S1: qTrib / qCom inteiro > 1, uTrib da família UN ou PCT.
    familia_trib = familia_de_contagem(item.unidade_trib)
    if (
        familia_trib in ("UN", "PCT")
        and qcom is not None
        and qcom > 0
        and qtrib is not None
        and qtrib > 0
    ):
        k = qtrib / qcom
        if k > 1 and k == k.to_integral_value():
            if unidade_contagem == familia_trib:
                achadas.append(_Hipotese(k, f"{_fmt(k)} {familia_trib} por embalagem", ("S1",)))
            elif unidade_contagem == "KG":
                peso = peso_unitario_na_descricao(item.descricao)
                if peso is not None:
                    achadas.append(_Hipotese(k * peso, f"{_fmt(k)} x {_fmt(peso)} kg", ("S1",)))

    # S2: contador colado (FD10) + peso na descrição, contagem em KG.
    colado = _contador_colado(item.unidade_com)
    if (
        unidade_contagem == "KG"
        and colado is not None
        and colado > 1
        and _unidade_base(item.unidade_com) in _UNIDADES_EMBALAGEM
    ):
        peso = peso_unitario_na_descricao(item.descricao, colado)
        if peso is not None:
            achadas.append(_Hipotese(colado * peso, f"{colado} x {_fmt(peso)} kg", ("S2",)))
            achadas.append(_Hipotese(peso, f"peso total de {_fmt(peso)} kg por embalagem", ("S2",)))

    unicas: dict[Decimal, _Hipotese] = {}
    for h in achadas:
        chave = _fator_chave(h.fator)
        if chave in unicas:
            anterior = unicas[chave]
            unicas[chave] = _Hipotese(
                anterior.fator, anterior.descricao, tuple(dict.fromkeys(anterior.origens + h.origens))
            )
        else:
            unicas[chave] = h
    return list(unicas.values())


def _historico(
    item: DadosItem, unidade_contagem: str, indice: Mapping[tuple, Sequence[tuple[Decimal, str]]]
) -> list[Decimal]:
    fatores: list[Decimal] = []
    for chave in _chaves_historico(item.canonico_id, item.gtin, item.unidade_com):
        fatores.extend(f for f, unidade in indice.get(chave, ()) if unidade == unidade_contagem)
    return fatores


def _texto_s3(item: DadosItem) -> Optional[str]:
    for bruto in item.gtins_brutos:
        indicador = indicador_gtin_caixa(bruto)
        if indicador is not None:
            return (
                f"o GTIN-14 {bruto.strip()} (indicador {indicador}) é de caixa, o que indica que a unidade "
                "comercial é uma embalagem com várias unidades e favorece a leitura n x peso"
            )
    return None


def _com_s3(texto: str, s3: Optional[str]) -> str:
    return f"{texto}. Também: {s3}" if s3 else texto


def _preco_da_hipotese(item: DadosItem, fator: Decimal) -> Optional[Decimal]:
    if item.valor_total is None or item.quantidade_com is None or item.quantidade_com <= 0 or fator <= 0:
        return None
    return Decimal(item.valor_total) / (item.quantidade_com * fator)


def sugerir_fator(
    item: DadosItem,
    unidade_contagem: str,
    historico: Mapping[tuple, Sequence[tuple[Decimal, str]]],
    referencias_preco: ReferenciasPreco,
) -> Optional[SugestaoFator]:
    """Sugestão de fator para um item que a conversão deixou fora, ou None se
    nenhum sinal se aplica. Nunca devolve confiança alta."""
    s3 = _texto_s3(item)
    hipoteses = _hipoteses(item, unidade_contagem)
    rotulo_unidade = unidade_contagem

    # S4: histórico do mesmo GTIN/canônico, família de uCom e contador.
    fatores_hist = _historico(item, unidade_contagem, historico)
    if fatores_hist:
        distintos = sorted(set(fatores_hist))
        if len(distintos) > 1:
            lista = ", ".join(f"{_fmt(f)} ({fatores_hist.count(f)}x)" for f in distintos)
            return SugestaoFator(
                None,
                unidade_contagem,
                CONFIANCA_BAIXA,
                _com_s3(
                    f"outros itens do caso com o mesmo produto, a mesma unidade e o mesmo contador "
                    f"já resolvidos têm fatores conflitantes: {lista}",
                    s3,
                ),
            )
        (fator,) = distintos
        if hipoteses and all(_fator_chave(h.fator) != fator for h in hipoteses):
            lista = "; ".join(f"{_fmt(h.fator)} ({h.descricao})" for h in hipoteses)
            return SugestaoFator(
                None,
                unidade_contagem,
                CONFIANCA_BAIXA,
                _com_s3(
                    f"o histórico do caso aponta fator {_fmt(fator)}, mas os dados do item apontam {lista}: "
                    "sinais divergentes",
                    s3,
                ),
            )
        return SugestaoFator(
            fator,
            unidade_contagem,
            CONFIANCA_MEDIA,
            _com_s3(
                f"{len(fatores_hist)} outro(s) item(ns) do caso com o mesmo produto, a mesma unidade e o "
                f"mesmo contador já foram resolvidos com fator {_fmt(fator)} {rotulo_unidade} por unidade comercial",
                s3,
            ),
        )

    if not hipoteses:
        if s3:
            return SugestaoFator(None, unidade_contagem, CONFIANCA_BAIXA, s3[0].upper() + s3[1:])
        return None

    # S5: preço desempata hipóteses concorrentes.
    if len(hipoteses) > 1 or "S2" in hipoteses[0].origens:
        chave = chave_preco(unidade_contagem, item.canonico_id, item.gtin, item.descricao_normalizada)
        referencia = referencias_preco.get(chave) if chave is not None else None
        concorrentes = "; ".join(f"{_fmt(h.fator)} ({h.descricao})" for h in hipoteses)
        if referencia is None:
            return SugestaoFator(
                None,
                unidade_contagem,
                CONFIANCA_BAIXA,
                _com_s3(
                    f"hipóteses de fator concorrentes: {concorrentes}. Sem referência de preço do produto "
                    "(menos de 2 itens já resolvidos) para desempatar",
                    s3,
                ),
            )
        precos: list[tuple[_Hipotese, Optional[Decimal]]] = [
            (h, _preco_da_hipotese(item, h.fator)) for h in hipoteses
        ]
        dentro = [
            h
            for h, preco in precos
            if preco is not None
            and conferir_preco_por_kg(
                item.valor_total, item.quantidade_com * h.fator, referencia.mediana, unidade=unidade_contagem
            )
            is None
        ]
        texto_precos = "; ".join(
            f"fator {_fmt(h.fator)} dá R$ {_fmt_moeda(preco)}/{rotulo_unidade}" if preco is not None
            else f"fator {_fmt(h.fator)} sem preço calculável"
            for h, preco in precos
        )
        referencia_txt = (
            f"referência de R$ {_fmt_moeda(referencia.mediana)}/{rotulo_unidade} "
            f"(mediana de {referencia.itens} itens do mesmo produto)"
        )
        if len(dentro) == 1:
            escolhida = dentro[0]
            return SugestaoFator(
                escolhida.fator,
                unidade_contagem,
                CONFIANCA_MEDIA,
                _com_s3(
                    f"hipóteses {concorrentes}. O preço desempata: {texto_precos}; {referencia_txt}. "
                    f"Só o fator {_fmt(escolhida.fator)} fica dentro da faixa esperada",
                    None if escolhida.descricao.startswith("peso total") else s3,
                ),
            )
        return SugestaoFator(
            None,
            unidade_contagem,
            CONFIANCA_BAIXA,
            _com_s3(
                f"hipóteses {concorrentes}. O preço não desempata: {texto_precos}; {referencia_txt}",
                s3,
            ),
        )

    # Hipótese única de S1.
    (unica,) = hipoteses
    return SugestaoFator(
        unica.fator,
        unidade_contagem,
        CONFIANCA_MEDIA,
        _com_s3(
            f"a quantidade tributável é {_fmt(item.quantidade_trib)} {_unidade_base(item.unidade_trib)} para "
            f"{_fmt(item.quantidade_com)} {_unidade_base(item.unidade_com) or 'un'} comerciais: "
            f"{unica.descricao}, fator {_fmt(unica.fator)} {rotulo_unidade} por unidade comercial",
            s3,
        ),
    )
