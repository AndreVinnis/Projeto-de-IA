"""
Conversão determinística da quantidade de um item de NF-e para quilos.

Somar `quantidade` direto mistura unidades (50 CX + 1000 KG = "1050"). Aqui
cada item vira KG por uma regra explícita, na ordem abaixo, ou fica FORA da
conta com o motivo -- nunca se chuta um fator:

1. uCom já é quilo: qCom.
2. uTrib é quilo e qTrib > 0: qTrib (a SEFAZ exige a unidade tributável; para
   carne em caixa ela costuma vir em KG). EXCETO na "tributável suspeita":
   uCom é embalagem, uTrib é quilo e qTrib == qCom (50 CX tributadas como 50
   KG). Aí o qTrib não é confiável, a regra 2 é pulada e vale a regra 3.
3. uCom é embalagem (CX, PCT, UN, SC...) e a descrição traz o peso da
   embalagem: qCom x peso. Ver `peso_da_embalagem`.
4. Embalagem sem uTrib e qTrib (ambos NULL): campos_trib_ausentes, com
   indicação de reprocessar os campos de auditoria. Demais casos:
   ForaDaConta("unidade X sem conversão para KG"), ou,
   na tributável suspeita, ForaDaConta("uTrib KG com qTrib igual a qCom em
   X: unidade tributável provavelmente errada").

Unidade com dígitos colados ("KG9", "KG0001", "CXA1", "PCT04"): quando a
unidade é uma família conhecida seguida só de dígitos, vale a família
(`_unidade_base`). Os dígitos são descartados e NUNCA viram peso nem
quantidade. Família desconhecida ("GFA9") não é normalizada. Grama (G, GR) e
litro (L, LT) só são normalizados: não há conversão de grama nem de litro.

Embalagem com número colado maior que 1 ("CX12", "PCT10", "UN12") é ambígua (o
número pode ser a quantidade por caixa, como o "C/12"): se a descrição traz
peso, o item fica FORA com `embalagem_com_contador`. Com 1 ("CXA1") ou sem
número vale a regra 3.

Todo ForaDaConta traz um código estável do motivo (app/contagem/motivos.py).

Tudo em Decimal. Sem banco e sem IA.
"""

import re
import statistics
import unicodedata
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from app.contagem import motivos

_UNIDADE_FINAL = "KG"

# Comparadas depois de `_normalizar_unidade` (maiúsculas, só letras/dígitos).
_UNIDADES_QUILO = {"KG", "KGS", "KGM", "KGR", "K", "KILO", "KILOS", "QUILO", "QUILOS", "QUILOGRAMA", "QUILOGRAMAS"}

# Famílias de quilo que aceitam dígitos colados ("KG9"). "K" fica de fora:
# "K12" não é quilo.
_UNIDADES_QUILO_COLADO = {"KG", "KGS", "KGM", "QUILO", "KILO"}

# Só para normalizar ("G9" -> "G"); não há conversão de grama nem de litro.
_UNIDADES_GRAMA = {"G", "GR"}
_UNIDADES_LITRO = {"L", "LT"}

_UNIDADES_CAIXA = {"CX", "CXA", "CAIXA", "FD", "FARDO"}
_UNIDADES_PACOTE = {"PCT", "PC", "PCTE", "PACOTE"}
_UNIDADES_OUTRA_EMBALAGEM = {"UN", "UND", "UNID", "UNIDADE", "SC", "SACO", "BD", "BALDE"}
_UNIDADES_EMBALAGEM = _UNIDADES_CAIXA | _UNIDADES_PACOTE | _UNIDADES_OUTRA_EMBALAGEM

_FAMILIAS_DE_UNIDADE = _UNIDADES_QUILO_COLADO | _UNIDADES_GRAMA | _UNIDADES_LITRO | _UNIDADES_EMBALAGEM
_RE_FAMILIA_COM_DIGITOS = re.compile(r"([A-Z]+)(\d+)")

_NOMES_UNIDADE = {
    **{u: "caixa" for u in ("CX", "CXA", "CAIXA")},
    **{u: "fardo" for u in ("FD", "FARDO")},
    **{u: "pacote" for u in _UNIDADES_PACOTE},
    **{u: "saco" for u in ("SC", "SACO")},
    **{u: "balde" for u in ("BD", "BALDE")},
    **{u: "unidade" for u in ("UN", "UND", "UNID", "UNIDADE")},
}

# Tokens de contagem dentro de uma embalagem ("4PCT", "C/12 UN"). Só os de
# pacote entram na regra "peso total / n pacotes"; os de unidade deixam a
# descrição ambígua para uma caixa (500G por unidade ou na caixa toda?).
_CONTADOR_PACOTE = r"(?:PCTS?|PCTES?|PACOTES?)"
_CONTADOR_UNIDADE = r"(?:UNS?|UNDS?|UNIDS?|UNIDADES?|PCS?|PECAS?|SACOS?|SC)"

_NUM = r"\d+(?:[.,]\d+)?"
_UNID_PESO = r"(?:KGS?|GRS?|G)"
_RE_PESO = re.compile(rf"(?<!\d)(?<!\d[.,])({_NUM})\s*({_UNID_PESO})(?![A-Z0-9])")
_RE_N_X_PESO = re.compile(rf"(?<![A-Z0-9])(\d+)\s*X\s*({_NUM})\s*({_UNID_PESO})(?![A-Z0-9])")
_RE_CONTADOR_PACOTE = re.compile(rf"(?<!\d)(?<!\d[.,])(\d+)\s*{_CONTADOR_PACOTE}(?![A-Z0-9])")
_RE_CONTADOR_UNIDADE = re.compile(rf"(?<!\d)(?<!\d[.,])(\d+)\s*{_CONTADOR_UNIDADE}(?![A-Z0-9])")
# "C/4", "C/ 12" SEM unidade de peso logo depois: quantidade de itens dentro da
# embalagem ("CX C/4"), não o peso. "C/20 KG" e "C/ 20KG" não casam (é peso).
_RE_CONTADOR_C_BARRA = re.compile(
    rf"(?<![A-Z0-9])C\s*/\s*\d+(?![\d.,])(?!\s*{_UNID_PESO}(?![A-Z0-9]))"
)


@dataclass(frozen=True)
class Conversao:
    """Item convertido: `quantidade` em `unidade` (KG, ou a unidade de contagem
    do produto), com o fator (unidade final por unidade comercial) e o texto
    que explica de onde ele veio. `regra_id`/`regra_escopo` só vêm preenchidos
    quando a origem é uma regra criada por humano."""

    quantidade: Decimal
    unidade: str
    fator: Decimal
    descricao_fator: str
    origem: str  # "uCom" | "uTrib" | "descricao" | "regra" | "unidade_igual"
    regra_id: Optional[int] = None
    regra_escopo: Optional[str] = None


@dataclass(frozen=True)
class ForaDaConta:
    """Item que não entra na contagem em quilos, com o motivo."""

    motivo: str
    codigo: str = motivos.UNIDADE_SEM_CONVERSAO


def _normalizar_unidade(unidade: Optional[str]) -> str:
    """'kg.' -> 'KG', 'Cx ' -> 'CX': maiúsculas, sem acento nem pontuação."""
    if not unidade:
        return ""
    sem_acento = unicodedata.normalize("NFKD", unidade).encode("ascii", "ignore").decode()
    return re.sub(r"[^A-Z0-9]", "", sem_acento.upper())


def _unidade_base(unidade: Optional[str]) -> str:
    """Unidade normalizada sem os dígitos colados: 'KG9' -> 'KG', 'CXA1' ->
    'CXA', 'PCT04' -> 'PCT'. Só tira os dígitos quando o que sobra é uma
    família conhecida (quilo, grama, litro ou embalagem): 'GFA9' e 'XX9'
    ficam como estão. Os dígitos são descartados, nunca viram peso."""
    normalizada = _normalizar_unidade(unidade)
    achado = _RE_FAMILIA_COM_DIGITOS.fullmatch(normalizada)
    if achado and achado.group(1) in _FAMILIAS_DE_UNIDADE:
        return achado.group(1)
    return normalizada


def _contador_colado(unidade: Optional[str]) -> Optional[int]:
    """Número colado a uma embalagem conhecida ('CX12' -> 12, 'CXA1' -> 1); None
    para unidade sem dígitos ou que não seja embalagem."""
    achado = _RE_FAMILIA_COM_DIGITOS.fullmatch(_normalizar_unidade(unidade))
    if achado and achado.group(1) in _UNIDADES_EMBALAGEM:
        return int(achado.group(2))
    return None


def _normalizar_texto(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return sem_acento.upper()


def _fmt(valor: Decimal) -> str:
    """Decimal sem zeros à direita, vírgula decimal (pt-BR): 20 -> '20', 0.5 -> '0,5'."""
    texto = format(valor.normalize(), "f")
    return texto.replace(".", ",")


def _fmt_moeda(valor: Decimal) -> str:
    return f"{valor.quantize(Decimal('0.01')):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _para_kg(numero: str, unidade: str) -> Decimal:
    """'2,5' + 'KG' -> 2.5; '500' + 'G' -> 0.5; '1.000' + 'G' -> 1 (ponto com
    exatamente 3 dígitos em gramas é separador de milhar)."""
    em_gramas = not unidade.startswith("K")
    if em_gramas and re.fullmatch(r"\d{1,3}\.\d{3}", numero):
        numero = numero.replace(".", "")
    valor = Decimal(numero.replace(",", "."))
    return valor / Decimal(1000) if em_gramas else valor


def peso_da_embalagem(
    descricao: Optional[str], unidade_com: Optional[str], ignorar_contador_colado: bool = False
) -> Optional[tuple[Decimal, str]]:
    """
    Peso, em kg, de UMA unidade comercial (uCom) lido da descrição do produto,
    ou None se não der para decidir (nunca chuta). Devolve também um texto
    curto da origem, ex: "peso da caixa na descrição".

    Reconhece "CX C/20 KG", "CX.15KG", "CX 15 KG", "- 5KG -", "2,5KG",
    "2.5 KG", "500G"/"500 GR" (0,5 kg), e as combinações:

    - "<n> X <peso>" ("6X1KG", "12 X 500G"): com uCom caixa/fardo o peso é
      n x peso (a caixa inteira); com uCom pacote/unidade/saco é só o peso.
    - "<n>PCT <peso total>" ("CX 4PCT 18KG"): peso total da caixa. Com uCom
      caixa vale o total (18); com uCom pacote vale total / n (4,5).
    - Contador de unidades ("CX C/12 UN 500G", ou "2,5KG CX C/4" com "C/n" sem
      unidade de peso) com uCom caixa: ambíguo (2,5 kg por unidade ou na caixa?)
      -> None. "CX C/20 KG" não é contador: o "C/20" é o peso.

    Pesos diferentes na mesma descrição sem uma dessas combinações que os
    explique ("1KG ... CX 12KG") -> None.

    Embalagem com número colado maior que 1 ("CX12", "PCT10") -> None: o número
    pode ser a quantidade por caixa, como o "C/12". Com 1 ("CXA1") ou sem número
    segue a regra normal. `ignorar_contador_colado` só serve para saber se a
    descrição teria peso (explicar o motivo).
    """
    if not descricao:
        return None
    colado = _contador_colado(unidade_com)
    if not ignorar_contador_colado and colado is not None and colado > 1:
        return None
    ucom = _unidade_base(unidade_com)
    if ucom not in _UNIDADES_EMBALAGEM:
        return None
    eh_caixa = ucom in _UNIDADES_CAIXA
    eh_pacote = ucom in _UNIDADES_PACOTE
    nome = _NOMES_UNIDADE[ucom]
    texto = _normalizar_texto(descricao)

    pesos = {_para_kg(num, un) for num, un in _RE_PESO.findall(texto)}
    if not pesos:
        return None

    m_n_x = _RE_N_X_PESO.search(texto)
    if m_n_x:
        n = Decimal(m_n_x.group(1))
        peso_item = _para_kg(m_n_x.group(2), m_n_x.group(3))
        if pesos != {peso_item} or n <= 0:
            return None  # outro peso na descrição além do "n X peso"
        if eh_caixa:
            return n * peso_item, f"peso da {nome} ({_fmt(n)} x {_fmt(peso_item)} kg) na descrição"
        return peso_item, f"peso da {nome} na descrição"

    if len(pesos) > 1:
        return None
    (peso,) = pesos

    m_pacote = _RE_CONTADOR_PACOTE.search(texto)
    if m_pacote:
        n = Decimal(m_pacote.group(1))
        if n <= 0:
            return None
        if eh_caixa:
            return peso, f"peso da {nome} ({_fmt(n)} pacotes) na descrição"
        if eh_pacote:
            return peso / n, f"peso do pacote ({_fmt(peso)} kg / {_fmt(n)} pacotes) na descrição"
        return None  # uCom UN/SC etc. com pacotes na descrição: ambíguo

    if eh_caixa and (_RE_CONTADOR_UNIDADE.search(texto) or _RE_CONTADOR_C_BARRA.search(texto)):
        return None

    return peso, f"peso da {nome} na descrição"


def converter_quantidade(
    unidade_com: Optional[str],
    quantidade_com: Optional[Decimal],
    unidade_trib: Optional[str],
    quantidade_trib: Optional[Decimal],
    descricao: Optional[str],
) -> Conversao | ForaDaConta:
    """Converte a quantidade do item para KG, ou devolve ForaDaConta com o
    motivo. Ordem e rationale no docstring do módulo."""
    ucom = _unidade_base(unidade_com)
    utrib = _unidade_base(unidade_trib)

    # 1. uCom já é quilo.
    if ucom in _UNIDADES_QUILO and quantidade_com is not None:
        return Conversao(
            quantidade=quantidade_com,
            unidade=_UNIDADE_FINAL,
            fator=Decimal(1),
            descricao_fator="quantidade comercial já em KG",
            origem="uCom",
        )

    # 2. uTrib é quilo. Tributável suspeita (uCom embalagem, uTrib quilo e
    # qTrib == qCom): não confia no qTrib, vai para a regra 3.
    utrib_quilo = utrib in _UNIDADES_QUILO and quantidade_trib is not None and quantidade_trib > 0
    utrib_suspeita = (
        utrib_quilo
        and ucom in _UNIDADES_EMBALAGEM
        and quantidade_com is not None
        and quantidade_trib == quantidade_com
    )
    if utrib_quilo and not utrib_suspeita:
        if quantidade_com is not None and quantidade_com > 0:
            fator = quantidade_trib / quantidade_com
        else:
            fator = Decimal(0)
        return Conversao(
            quantidade=quantidade_trib,
            unidade=_UNIDADE_FINAL,
            fator=fator,
            descricao_fator="qTrib em KG (uTrib)",
            origem="uTrib",
        )

    # 3. uCom é embalagem e a descrição traz o peso.
    if ucom in _UNIDADES_EMBALAGEM and quantidade_com is not None:
        colado = _contador_colado(unidade_com)
        if (
            colado is not None
            and colado > 1
            and peso_da_embalagem(descricao, unidade_com, ignorar_contador_colado=True) is not None
        ):
            return ForaDaConta(
                f"unidade {(unidade_com or '').strip()}: número colado na embalagem "
                "pode ser quantidade por caixa",
                motivos.EMBALAGEM_COM_CONTADOR,
            )
        achado = peso_da_embalagem(descricao, unidade_com)
        if achado is not None:
            peso, origem_texto = achado
            return Conversao(
                quantidade=quantidade_com * peso,
                unidade=_UNIDADE_FINAL,
                fator=peso,
                descricao_fator=f"{_fmt(quantidade_com)} {ucom} x {_fmt(peso)} kg, {origem_texto}",
                origem="descricao",
            )

    # 4. Sem conversão.
    rotulo = (unidade_com or "").strip() or "ausente"
    if ucom in _UNIDADES_EMBALAGEM and unidade_trib is None and quantidade_trib is None:
        return ForaDaConta(
            f"unidade {rotulo} sem conversão para KG: uTrib e qTrib não foram importados "
            "(nota importada antes dos campos tributáveis); "
            "rode app/scripts/reprocessar_campos_auditoria.py",
            motivos.CAMPOS_TRIB_AUSENTES,
        )
    if utrib_suspeita:
        return ForaDaConta(
            f"uTrib KG com qTrib igual a qCom em {rotulo}: unidade tributável provavelmente errada",
            motivos.UTRIB_SUSPEITA,
        )
    return ForaDaConta(f"unidade {rotulo} sem conversão para KG", motivos.UNIDADE_SEM_CONVERSAO)


def familia_de_contagem(unidade: Optional[str]) -> Optional[str]:
    """Unidade de contagem a que a uCom pertence: 'KG' (quilo), 'PCT'
    (PCT/PC/PCTE/PACOTE), 'UN' (UN/UND/UNID/UNIDADE) ou 'CX' (CX/CXA/CAIXA);
    None para o resto (FD, SC, grama...). Dígitos colados são ignorados
    (`_unidade_base`)."""
    base = _unidade_base(unidade)
    if base in _UNIDADES_QUILO:
        return "KG"
    if base in _UNIDADES_PACOTE:
        return "PCT"
    if base in {"UN", "UND", "UNID", "UNIDADE"}:
        return "UN"
    if base in {"CX", "CXA", "CAIXA"}:
        return "CX"
    return None


def converter_item(
    unidade_com: Optional[str],
    quantidade_com: Optional[Decimal],
    unidade_trib: Optional[str],
    quantidade_trib: Optional[Decimal],
    descricao: Optional[str],
    *,
    unidade_contagem: str = _UNIDADE_FINAL,
    regras_item=(),
    regras_produto=(),
    regras_caso=(),
    item_id: Optional[int] = None,
) -> Conversao | ForaDaConta:
    """
    Converte o item para a unidade de contagem do produto, na precedência:

    1. regra ativa de escopo `item` do próprio item;
    2. regra ativa `produto_unidade` do canônico (mesma família de uCom e
       contador compatível; contador exato vence qualquer/sem; empate: maior id);
    3. conversão automática. Com unidade de contagem KG é `converter_quantidade`
       (sem mudança). Com PCT/UN/CX só vale uCom da mesma família, sem número
       colado maior que 1 (fator 1, origem `unidade_igual`); o resto fica fora
       com `unidade_diferente_da_contagem`;
    4. se o passo 3 deixou o item fora: regra ativa `caso_unidade` (nunca
       sobrepõe uma conversão automática; não vale para `campos_trib_ausentes`,
       que pede reprocessar os campos de auditoria);
    5. fora, com o código e o texto originais da conversão (o motor traduz o
       código para o da fila).

    Uma regra de item ou de produto que casa mas não calcula (ou cujo alvo
    não é a unidade de contagem) devolve ForaDaConta `regra_nao_aplicavel` e
    NÃO cai para o nível de baixo. A regra de caso que não calcula não casa:
    vale o resultado original do passo 3. As regras recebidas já são as ativas.
    """
    from app.contagem import regras_conversao  # import tardio: o módulo importa este

    regra = regras_conversao.escolher_regra(
        unidade_com, regras_item=regras_item, regras_produto=regras_produto, item_id=item_id
    )
    if regra is not None:
        return regras_conversao.aplicar_regra(
            regra, unidade_com, quantidade_com, descricao, unidade_contagem=unidade_contagem
        )

    if unidade_contagem == _UNIDADE_FINAL:
        resultado = converter_quantidade(unidade_com, quantidade_com, unidade_trib, quantidade_trib, descricao)
    else:
        colado = _contador_colado(unidade_com)
        if (
            quantidade_com is not None
            and familia_de_contagem(unidade_com) == unidade_contagem
            and not (colado is not None and colado > 1)
        ):
            resultado = Conversao(
                quantidade=quantidade_com,
                unidade=unidade_contagem,
                fator=Decimal(1),
                descricao_fator=f"quantidade comercial já em {unidade_contagem}",
                origem="unidade_igual",
            )
        else:
            rotulo = (unidade_com or "").strip() or "ausente"
            resultado = ForaDaConta(
                f"unidade {rotulo} diferente da unidade de contagem do produto ({unidade_contagem})",
                motivos.UNIDADE_DIFERENTE_DA_CONTAGEM,
            )

    # campos_trib_ausentes aponta para reprocessar, não para a fila: não aceita regra de caso.
    if isinstance(resultado, ForaDaConta) and resultado.codigo != motivos.CAMPOS_TRIB_AUSENTES:
        # Só regra de caso na unidade de contagem do item concorre: uma de outra
        # unidade não pode bloquear a certa. A escolhida que casa e não calcula
        # NÃO cede lugar à próxima (conservador).
        regra_caso = regras_conversao.escolher_regra_caso(
            unidade_com, [r for r in regras_caso if r.unidade_alvo == unidade_contagem]
        )
        if regra_caso is not None:
            aplicada = regras_conversao.aplicar_regra(
                regra_caso, unidade_com, quantidade_com, descricao, unidade_contagem=unidade_contagem
            )
            # Regra de caso que não calcula (ou de outra unidade) não casa com
            # este item: ele segue para a fila com o código e a sugestão
            # originais, em vez de ficar preso em `regra_nao_aplicavel`.
            if isinstance(aplicada, Conversao):
                return aplicada
    return resultado


def mediana(valores) -> Optional[Decimal]:
    """Mediana em Decimal (média dos dois centrais se a quantidade for par);
    None se vazio."""
    lista = sorted(valores)
    if not lista:
        return None
    return Decimal(statistics.median(lista))


def conferir_preco_por_kg(
    valor_total: Optional[Decimal],
    quantidade_kg: Optional[Decimal],
    referencia: Optional[Decimal],
    faixa: Decimal = Decimal(3),
    unidade: str = _UNIDADE_FINAL,
) -> Optional[str]:
    """
    Texto de alerta se o preço por kg do item ficar abaixo de referencia/faixa
    ou acima de referencia x faixa (referencia costuma ser a mediana do preço
    por kg dos demais itens do mesmo produto no caso). None se estiver dentro
    da faixa ou se faltar dado para comparar. Rede de segurança contra peso
    mal lido da descrição -- o item continua na conta, só ganha o alerta.
    `unidade` só muda o texto ("/kg" para KG, "/PCT" para as demais).
    """
    if valor_total is None or quantidade_kg is None or quantidade_kg <= 0:
        return None
    if referencia is None or referencia <= 0:
        return None
    preco = valor_total / quantidade_kg
    if referencia / faixa <= preco <= referencia * faixa:
        return None
    sufixo = "kg" if unidade == _UNIDADE_FINAL else unidade
    return (
        f"Preço de R$ {_fmt_moeda(preco)}/{sufixo} fora da faixa esperada "
        f"(referência R$ {_fmt_moeda(referencia)}/{sufixo}, de 1/{_fmt(faixa)} a {_fmt(faixa)}x)"
    )
