"""
Regras de conversão de quantidade criadas por humanos (puro: sem banco, sem
IA, tudo Decimal).

Uma regra diz como transformar a quantidade comercial (qCom) de um item na
unidade de contagem do produto (KG, PCT, UN ou CX). O fator é sempre
"unidade_alvo por unidade comercial":

- n = contador colado na unidade, se `usar_contador` (FD10 -> 10; a regra só
  casa com contador colado maior que 1, sem ele segue o nível seguinte), senão `unidades_por_embalagem`, senão 1.
- alvo KG: peso = `peso_kg_fixo` (origem fixo) ou o peso lido da descrição
  (origem descricao, `peso_e_n_na_descricao`). fator = n x peso. uCom já
  em quilo: fator 1.
- alvo PCT/UN/CX: uCom em quilo -> fator = 1 / peso (peso do pacote); senão
  fator = n.

Escopos: `item`, `produto_unidade` e `caso_unidade` (ver `escolher_regra` e
`escolher_regra_caso`; a precedência completa está em
`conversao.converter_item`). Regra que casa e não calcula devolve
ForaDaConta `regra_nao_aplicavel` citando o id: nunca se chuta um fator.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Optional

from app.contagem import motivos
from app.contagem.conversao import (
    _RE_N_X_PESO,
    _RE_PESO,
    _UNIDADES_QUILO,
    Conversao,
    ForaDaConta,
    _contador_colado,
    _fmt,
    _normalizar_texto,
    _para_kg,
    _unidade_base,
)

ESCOPOS = ("item", "produto_unidade", "caso_unidade")
UNIDADES_ALVO = ("KG", "PCT", "UN", "CX")
MODOS_CONTADOR = ("qualquer", "sem", "exato")
ORIGENS_PESO = ("descricao", "fixo", "nenhum")

_ROTULO_ESCOPO = {"item": "item", "produto_unidade": "produto", "caso_unidade": "caso"}


@dataclass(frozen=True)
class RegraAplicavel:
    """Regra ativa pronta para ser aplicada (campos de `regras_conversao`)."""

    id: int
    escopo: str
    unidade_alvo: str
    familia_unidade: Optional[str] = None
    contador: Optional[int] = None
    contador_modo: str = "qualquer"
    origem_peso: str = "nenhum"
    peso_kg_fixo: Optional[Decimal] = None
    unidades_por_embalagem: Optional[Decimal] = None
    usar_contador: bool = False
    item_nota_id: Optional[int] = None
    produto_canonico_id: Optional[int] = None


def validar_regra(
    *,
    escopo: str,
    unidade_alvo: str,
    familia_unidade: Optional[str] = None,
    contador: Optional[int] = None,
    contador_modo: str = "qualquer",
    origem_peso: str = "nenhum",
    peso_kg_fixo: Optional[Decimal] = None,
    unidades_por_embalagem: Optional[Decimal] = None,
    usar_contador: bool = False,
    item_nota_id: Optional[int] = None,
    produto_canonico_id: Optional[int] = None,
) -> None:
    """Levanta ValueError (mensagem em português) se a regra for incoerente."""
    if escopo not in ESCOPOS:
        raise ValueError(f"Escopo inválido: use {', '.join(ESCOPOS)}.")
    if unidade_alvo not in UNIDADES_ALVO:
        raise ValueError(f"Unidade alvo inválida: use {', '.join(UNIDADES_ALVO)}.")
    if contador_modo not in MODOS_CONTADOR:
        raise ValueError(f"Modo de contador inválido: use {', '.join(MODOS_CONTADOR)}.")
    if origem_peso not in ORIGENS_PESO:
        raise ValueError(f"Origem do peso inválida: use {', '.join(ORIGENS_PESO)}.")

    if escopo == "item" and item_nota_id is None:
        raise ValueError("Regra de escopo item exige o item.")
    if escopo == "produto_unidade" and produto_canonico_id is None:
        raise ValueError("Regra de escopo produto_unidade exige o produto canônico.")
    if escopo in ("produto_unidade", "caso_unidade") and not familia_unidade:
        raise ValueError("Regra de produto ou de caso exige a família da unidade (FD, CX, PCT...).")

    if contador_modo == "exato":
        if contador is None or contador <= 0:
            raise ValueError("Contador exato exige um número inteiro maior que zero.")
    elif contador is not None:
        raise ValueError("O contador só é informado com o modo de contador exato.")

    if usar_contador and unidades_por_embalagem is not None:
        raise ValueError("Use o contador da unidade OU as unidades por embalagem, não os dois.")
    if usar_contador and contador_modo == "exato" and contador == 1:
        raise ValueError("Usar o contador da unidade com contador exato 1 nunca casa: o contador colado precisa ser maior que 1.")
    if usar_contador and contador_modo == "sem":
        raise ValueError("Usar o contador da unidade não combina com unidade sem contador.")
    if unidades_por_embalagem is not None and unidades_por_embalagem <= 0:
        raise ValueError("Unidades por embalagem deve ser maior que zero.")

    if origem_peso == "fixo":
        if peso_kg_fixo is None or peso_kg_fixo <= 0:
            raise ValueError("Peso fixo exige um peso em kg maior que zero.")
    elif peso_kg_fixo is not None:
        raise ValueError("O peso fixo só é informado com a origem do peso fixo.")

    familia_quilo = bool(familia_unidade) and _unidade_base(familia_unidade) in _UNIDADES_QUILO
    if origem_peso == "nenhum":
        if unidade_alvo == "KG" and not familia_quilo:
            raise ValueError("Unidade alvo KG exige o peso (da descrição ou fixo).")
        if familia_quilo and unidade_alvo != "KG":
            raise ValueError(
                f"Converter quilo em {unidade_alvo} exige o peso do pacote (da descrição ou fixo)."
            )


def peso_e_n_na_descricao(
    descricao: Optional[str], contador_colado: Optional[int] = None
) -> Optional[tuple[Decimal, Optional[int]]]:
    """
    (peso em kg de UMA unidade interna, n de "n X peso" ou None) lido da
    descrição, ou None se ambíguo.

    - um único peso na descrição ("1KG", "500G") -> (peso, None);
    - "<n> X <peso>" ("10X1KG") -> (peso, n), se não houver outro peso
      diferente. Com `contador_colado` informado (regra que usa o contador,
      FD10) e n diferente dele, é ambíguo -> None;
    - pesos conflitantes -> None.

    Não usa a regra "caixa = n x peso" de `peso_da_embalagem`: a regra
    multiplica pelo número de unidades por conta própria, e multiplicar aqui
    também contaria duas vezes. Quem aplica a regra compara o n devolvido com
    o da regra (`aplicar_regra`).
    """
    if not descricao:
        return None
    texto = _normalizar_texto(descricao)
    pesos = {_para_kg(num, un) for num, un in _RE_PESO.findall(texto)}
    if not pesos:
        return None
    m_n_x = _RE_N_X_PESO.search(texto)
    if m_n_x:
        n = int(m_n_x.group(1))
        peso_item = _para_kg(m_n_x.group(2), m_n_x.group(3))
        if pesos != {peso_item} or n <= 0:
            return None
        if contador_colado is not None and n != contador_colado:
            return None
        return (peso_item, n) if peso_item > 0 else None
    if len(pesos) > 1:
        return None
    (peso,) = pesos
    return (peso, None) if peso > 0 else None


def peso_unitario_na_descricao(
    descricao: Optional[str], contador_colado: Optional[int] = None
) -> Optional[Decimal]:
    """Só o peso de `peso_e_n_na_descricao` (None se ambíguo)."""
    lido = peso_e_n_na_descricao(descricao, contador_colado)
    return lido[0] if lido is not None else None


def _contador_compativel(regra: RegraAplicavel, unidade_com: Optional[str]) -> bool:
    colado = _contador_colado(unidade_com)
    if regra.usar_contador and not (colado is not None and colado > 1):
        # Regra que usa o contador da unidade só casa com contador colado > 1
        # (FD10); sem contador (ou 1) ela não casa e o item segue para o nível
        # seguinte, em vez de virar "não aplicável" e esconder a conversão atual.
        return False
    if regra.contador_modo == "exato":
        return colado is not None and colado == regra.contador
    if regra.contador_modo == "sem":
        return colado is None or colado == 1
    return True


def _familia_compativel(regra: RegraAplicavel, unidade_com: Optional[str]) -> bool:
    return not regra.familia_unidade or _unidade_base(regra.familia_unidade) == _unidade_base(unidade_com)


def _melhor(regras: Iterable[RegraAplicavel], unidade_com: Optional[str]) -> Optional[RegraAplicavel]:
    """Entre as compatíveis: contador exato vence qualquer/sem; empate, maior id."""
    compativeis = [
        r for r in regras if _familia_compativel(r, unidade_com) and _contador_compativel(r, unidade_com)
    ]
    if not compativeis:
        return None
    return max(compativeis, key=lambda r: (r.contador_modo == "exato", r.id))


def escolher_regra(
    unidade_com: Optional[str],
    *,
    regras_item: Iterable[RegraAplicavel] = (),
    regras_produto: Iterable[RegraAplicavel] = (),
    item_id: Optional[int] = None,
) -> Optional[RegraAplicavel]:
    """Regra que se sobrepõe à conversão automática: a do próprio item (se
    `item_id` vier, só as desse item) e, na falta dela, a `produto_unidade`
    compatível. A de caso NÃO entra aqui (`escolher_regra_caso`)."""
    do_item = [r for r in regras_item if item_id is None or r.item_nota_id == item_id]
    achada = _melhor(do_item, unidade_com)
    if achada is not None:
        return achada
    return _melhor(regras_produto, unidade_com)


def escolher_regra_caso(
    unidade_com: Optional[str], regras_caso: Iterable[RegraAplicavel]
) -> Optional[RegraAplicavel]:
    """Regra `caso_unidade` compatível, consultada só quando a conversão
    automática deixou o item fora."""
    return _melhor(regras_caso, unidade_com)


def _nao_aplicavel(regra: RegraAplicavel, motivo: str) -> ForaDaConta:
    return ForaDaConta(f"regra #{regra.id} não aplicável: {motivo}", motivos.REGRA_NAO_APLICAVEL)


def aplicar_regra(
    regra: RegraAplicavel,
    unidade_com: Optional[str],
    quantidade_com: Optional[Decimal],
    descricao: Optional[str],
    unidade_contagem: Optional[str] = None,
) -> Conversao | ForaDaConta:
    """Aplica a regra ao item. Sem dado para calcular -> ForaDaConta
    `regra_nao_aplicavel` citando o id da regra. Com `unidade_contagem`
    informada (a do produto do item), regra cujo alvo é outra unidade também
    não se aplica: nunca se soma em unidade diferente da de contagem."""
    if unidade_contagem is not None and regra.unidade_alvo != unidade_contagem:
        return _nao_aplicavel(
            regra,
            f"a regra converte para {regra.unidade_alvo}, mas o produto conta em {unidade_contagem}",
        )
    if quantidade_com is None:
        return _nao_aplicavel(regra, "item sem quantidade comercial")

    ucom = _unidade_base(unidade_com)
    quilo = ucom in _UNIDADES_QUILO
    colado = _contador_colado(unidade_com)

    n = Decimal(1)
    if regra.usar_contador:
        if not colado:
            rotulo = (unidade_com or "").strip() or "ausente"
            return _nao_aplicavel(regra, f"a unidade {rotulo} não tem contador colado")
        n = Decimal(colado)
    elif regra.unidades_por_embalagem is not None:
        n = regra.unidades_por_embalagem

    peso: Optional[Decimal] = None
    if regra.origem_peso == "fixo":
        peso = regra.peso_kg_fixo
    elif regra.origem_peso == "descricao":
        lido = peso_e_n_na_descricao(descricao, colado if regra.usar_contador else None)
        peso = lido[0] if lido is not None else None
        if peso is None and not (quilo and regra.unidade_alvo == "KG"):
            return _nao_aplicavel(regra, "a descrição não tem um peso único e claro")
        n_descricao = lido[1] if lido is not None else None
        # Com uCom em quilo o n não entra no fator: só compara nos demais casos.
        if not quilo and n_descricao is not None and Decimal(n_descricao) != n:
            return _nao_aplicavel(
                regra,
                f"a descrição diz {n_descricao} unidades por embalagem e a regra usa {_fmt(n)}: ambíguo",
            )

    if regra.unidade_alvo == "KG":
        if quilo:
            fator = Decimal(1)
            partes = "uCom já em kg"
        elif peso is None or peso <= 0:
            return _nao_aplicavel(regra, "sem peso para converter em KG")
        else:
            fator = n * peso
            partes = f"{_fmt(n)} x {_fmt(peso)} kg"
    elif quilo:
        if peso is None or peso <= 0:
            return _nao_aplicavel(regra, f"sem peso do pacote para converter kg em {regra.unidade_alvo}")
        fator = Decimal(1) / peso
        partes = f"1 / {_fmt(peso)} kg por {regra.unidade_alvo}"
    else:
        fator = n
        partes = f"{_fmt(n)} {regra.unidade_alvo} por {ucom or 'unidade'}"

    complemento = _ROTULO_ESCOPO.get(regra.escopo, regra.escopo)
    if regra.escopo != "item" and regra.familia_unidade:
        complemento += f", {_unidade_base(regra.familia_unidade)}"
        complemento += {"exato": f" com contador {regra.contador}", "sem": " sem contador"}.get(
            regra.contador_modo, ""
        )
    descricao_fator = f"{_fmt(quantidade_com)} {ucom or 'un'} x {partes}, regra #{regra.id} ({complemento})"
    return Conversao(
        quantidade=quantidade_com * fator,
        unidade=regra.unidade_alvo,
        fator=fator,
        descricao_fator=descricao_fator,
        origem="regra",
        regra_id=regra.id,
        regra_escopo=regra.escopo,
    )
