"""
Motor da contagem de produtos: transforma os itens de NF-e de um caso em
linhas de `contagem_itens` (entrou, devolução descontada, saiu ou fora).

Determinístico (sem IA) e idempotente: apaga as linhas do caso e as regrava
na mesma transação, sempre a partir de `itens_nota`. Quem chama faz o commit.
Rodar duas vezes dá o mesmo resultado, e a ordem em que as notas foram
importadas não importa (a devolução pode chegar antes da compra).

Passos de `calcular_linhas` (calcula tudo sem gravar `contagem_itens`, serve à
prévia de regras) e de `recalcular_contagem` (chama `calcular_linhas` e grava):

0. As marcas dos itens do caso são (re)atribuídas (`atribuir_marcas`).
1. Cada item é classificado (app/contagem/sentido.py) e convertido para a
   unidade de contagem do produto, KG por padrão (`converter_item`, com as
   regras ativas do caso, app/contagem/conversao.py). Conversão impossível =
   'fora' com o motivo, nunca somado: vai para a fila de normalização de
   quantidade (`quantidade_com_sugestao`/`quantidade_sem_sugestao`, com o código
   original em `motivo_conversao`), exceto `campos_trib_ausentes` e
   `regra_nao_aplicavel`, que mantêm o código. Depois da conversão de todos os
   itens, os sinais (app/contagem/sinais_quantidade.py) sugerem o fator da
   fila, sem nunca aplicá-lo.
2. Cada devolução ao fornecedor é casada com a(s) compra(s) que ela cita em
   refNFe, do MESMO fornecedor, e desconta até o limite do que entrou. Sem
   refNFe (ou com refNFe que não aponta compra importada), vale o evento
   410300 da compra cuja chave referenciadora é a chave da devolução. Se a
   unidade da devolução difere da da compra, a devolução é reconvertida na
   unidade da compra, ou fica fora (`devolucao_unidade_diferente`): nunca se
   desconta unidade diferente. A devolução cuja conversão própria falhou
   também segue para o casamento (os critérios não dependem da quantidade) e,
   achada a compra, é convertida com a unidade de contagem e as regras do
   canônico dela; só se ainda assim falhar vai para a fila, com o canônico da
   compra. Sem compra achada valem os motivos de devolução (sem compra/item).
3. Preço por unidade de contagem fora da faixa gera alerta (o item continua na
   conta).
4. Alertas de posto fiscal (compra com evento de passagem e devolução sem
   transporte nem evidência de transporte/entrega nos eventos) e de NF-e
   referenciada (410300) por nota não importada.

Nota com manifestação 210240/210220 REGISTRADA (cStat 135/136/155, produção)
fica toda fora da conta (código `operacao_negada`), logo depois de "nota
cancelada". `Nota.situacao` não muda.

Cada linha grava o papel do item, o fator de conversão e, quando fica fora, o
código estável do motivo (app/contagem/motivos.py).
"""

import dataclasses
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable, Optional, Sequence

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.contagem import motivos
from app.contagem import sinais_quantidade
from app.contagem.conversao import (
    Conversao,
    ForaDaConta,
    conferir_preco_por_kg,
    converter_item,
)
from app.contagem.eventos import (
    TIPOS_OPERACAO_NEGADA,
    TIPOS_PASSAGEM,
    EventoResumo,
    evento_registrado,
    evidencia_de_transporte,
)
from app.contagem.gtin import gtin_valido
from app.contagem.marca import IndiceGtinMarca, decidir_marca, marca_na_descricao
from app.contagem.regras_conversao import RegraAplicavel, peso_unitario_na_descricao
from app.contagem.sentido import Classificacao, classificar_item
from app.models.models import (
    ContagemItem,
    EventoNFe,
    ItemNota,
    Nota,
    NotaReferencia,
    ProdutoCanonico,
    RegraConversao,
)
from app.parsers.evento_parser import TIPO_NFE_REFERENCIADA

ALERTA_DERIVADO = "tpNF/finNFe derivados do CFOP; rode reprocessar_campos_auditoria"
ALERTA_POSTO_FISCAL = (
    "compra passou por posto fiscal ({evento}) e a devolução não tem transporte registrado "
    "(possível devolução só no papel)"
)
ALERTA_MARCA_DIVERGENTE = (
    "GTIN {gtin} aparece como {marca} em {notas} notas de compra, mas a descrição escreve {escrita}"
)

ALERTA_FIN_NFE = (
    "nota complementar/ajuste (finNFe {fin}): conferir se a quantidade não repete a da nota original"
)

_ZERO = Decimal(0)

# Tamanhos das colunas de contagem_itens (motivo String(500), fator_descricao
# String(255), unidade_final String(10)): o valor é cortado antes de gravar.
TAMANHO_MOTIVO = 500
TAMANHO_FATOR = 255
TAMANHO_UNIDADE_FINAL = 10
TAMANHO_ORIGEM_FATOR = 20
TAMANHO_REGRA_ESCOPO = 20
TAMANHO_MOTIVO_CONVERSAO = 40
TAMANHO_UNIDADE_SUGERIDA = 10
TAMANHO_CONFIANCA = 10
TAMANHO_EVIDENCIA = 500
# Até este número de chaves citadas elas vão por extenso no motivo; acima
# disso o motivo só diz "N chaves citadas" e a lista vai para os alertas.
MAX_CHAVES_NO_MOTIVO = 2

TAMANHO_MAX_EVIDENCIA_MARCA = 500

# Cabem em contagem_itens.fator (Numeric(15, 6)), motivo_codigo e papel.
_FATOR_ESCALA = Decimal("0.000001")
# contagem_itens.quantidade_convertida/quantidade_descontada são Numeric(15, 4):
# o motor quantiza antes de gravar (e a prévia compara com o mesmo critério).
_QUANTIDADE_ESCALA = Decimal("0.0001")
_FATOR_MAXIMO = Decimal(10) ** 9
TAMANHO_MOTIVO_CODIGO = 40
TAMANHO_PAPEL = 30

# Itens por DELETE ... WHERE item_nota_id IN (...) ao regravar o caso.
TAMANHO_BLOCO_DELETE = 1000


def normalizar_descricao(texto: Optional[str]) -> str:
    """Maiúscula, sem acento, espaços colapsados -- chave de comparação de
    descrições de produto."""
    if not texto:
        return ""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", sem_acento.upper()).strip()


def quantizar_quantidade(valor: Optional[Decimal]) -> Optional[Decimal]:
    """Quantidade com 4 casas (ROUND_HALF_UP), o formato gravado em
    `contagem_itens`. None continua None."""
    if valor is None:
        return None
    return Decimal(valor).quantize(_QUANTIDADE_ESCALA, rounding=ROUND_HALF_UP)


def _cortar(texto: Optional[str], tamanho: int) -> Optional[str]:
    """Corta o texto no tamanho da coluna (defesa: nunca estourar o INSERT)."""
    if texto is None or len(texto) <= tamanho:
        return texto
    return texto[: tamanho - 3] + "..." if tamanho > 10 else texto[:tamanho]


def _fmt(valor: Decimal) -> str:
    texto = format(valor.normalize(), "f")
    return texto.replace(".", ",")


def chaves_operacao_negada(db: Session, cliente_caso_id: int) -> dict[str, tuple[str, str]]:
    """chave da nota -> (tipo, protocolo) do 210240/210220 REGISTRADO (o primeiro,
    por id). Única definição de "nota com operação negada": tira a nota da conta
    (`recalcular_contagem`) e a impede de ensinar marca por GTIN
    (`_construir_indice_gtin`, inclusive no caminho da normalização)."""
    negadas: dict[str, tuple[str, str]] = {}
    linhas = (
        db.query(EventoNFe.chave_acesso, EventoNFe.tipo_evento, EventoNFe.protocolo, EventoNFe.cstat, EventoNFe.tp_amb)
        .filter(EventoNFe.cliente_caso_id == cliente_caso_id, EventoNFe.tipo_evento.in_(list(TIPOS_OPERACAO_NEGADA)))
        .order_by(EventoNFe.id)
        .all()
    )
    for chave, tipo, protocolo, cstat, tp_amb in linhas:
        if evento_registrado(cstat, tp_amb):
            negadas.setdefault(chave, (tipo, protocolo or ""))
    return negadas


@dataclass
class _Linha:
    item: ItemNota
    nota: Nota
    classificacao: Classificacao
    conversao: Conversao | ForaDaConta
    situacao: str = "fora"
    # Papel gravado quando a nota foi tirada da conta por operação negada: o
    # item mantém o papel que teria (compra, venda...), só a situação é "fora".
    papel_original: Optional[str] = None
    motivo: Optional[str] = None
    motivo_codigo: Optional[str] = None
    quantidade_convertida: Optional[Decimal] = None
    unidade_final: Optional[str] = None
    fator_descricao: Optional[str] = None
    quantidade_descontada: Optional[Decimal] = None
    item_compra_id: Optional[int] = None
    alertas: list[str] = field(default_factory=list)
    # Unidade de contagem do produto do item (KG sem canônico).
    unidade_contagem: str = "KG"
    origem_fator: Optional[str] = None
    regra_conversao_id: Optional[int] = None
    regra_escopo: Optional[str] = None
    # Código ORIGINAL da conversão quando o item foi para a fila de quantidade.
    motivo_conversao: Optional[str] = None
    fator_sugerido: Optional[Decimal] = None
    unidade_sugerida: Optional[str] = None
    confianca_sugestao: Optional[str] = None
    evidencia_sugestao: Optional[str] = None
    peso_lido_kg: Optional[Decimal] = None
    # Canônico efetivo: o da compra casada para a devolução descontada.
    produto_canonico_efetivo: Optional[int] = None
    # Devolução ao fornecedor cuja conversão própria falhou: segue para o
    # casamento com a compra e é reconvertida com as regras dela (a falha fica
    # aqui até lá). `canonico_da_compra` = canônico da compra casada, vale como
    # canônico efetivo quando a devolução acaba na fila.
    conversao_falhou: Optional[ForaDaConta] = None
    canonico_da_compra: Optional[int] = None

    @property
    def descricao_normalizada(self) -> str:
        return normalizar_descricao(self.item.descricao_original)

    @property
    def gtins(self) -> set[str]:
        achados = {gtin_valido(self.item.cean), gtin_valido(self.item.cean_trib)}
        achados.discard(None)
        return achados


# Nome público para quem usa o resultado de `calcular_linhas` (a prévia de regras).
LinhaCalculada = _Linha


@dataclass
class _ContextoConversao:
    """Regras ativas do caso e unidade de contagem de cada canônico, prontas
    para `converter_item`."""

    unidade_por_canonico: dict[int, str] = field(default_factory=dict)
    regras_item: dict[int, list[RegraAplicavel]] = field(default_factory=lambda: defaultdict(list))
    regras_produto: dict[int, list[RegraAplicavel]] = field(default_factory=lambda: defaultdict(list))
    regras_caso: list[RegraAplicavel] = field(default_factory=list)

    @classmethod
    def montar(
        cls, regras: Sequence[RegraAplicavel], unidade_por_canonico: dict[int, str]
    ) -> "_ContextoConversao":
        contexto = cls(unidade_por_canonico=unidade_por_canonico)
        for regra in sorted(regras, key=lambda r: r.id):
            if regra.escopo == "item" and regra.item_nota_id is not None:
                contexto.regras_item[regra.item_nota_id].append(regra)
            elif regra.escopo == "produto_unidade" and regra.produto_canonico_id is not None:
                contexto.regras_produto[regra.produto_canonico_id].append(regra)
            elif regra.escopo == "caso_unidade":
                contexto.regras_caso.append(regra)
        return contexto

    def unidade_de(self, canonico_id: Optional[int]) -> str:
        if canonico_id is None:
            return "KG"
        return self.unidade_por_canonico.get(canonico_id) or "KG"

    def converter(
        self, item: ItemNota, canonico_id: Optional[int], unidade_contagem: Optional[str] = None
    ) -> Conversao | ForaDaConta:
        return converter_item(
            item.unidade,
            item.quantidade,
            item.unidade_trib,
            item.quantidade_trib,
            item.descricao_original,
            unidade_contagem=unidade_contagem or self.unidade_de(canonico_id),
            regras_item=self.regras_item.get(item.id, ()),
            regras_produto=self.regras_produto.get(canonico_id, ()) if canonico_id is not None else (),
            regras_caso=self.regras_caso,
            item_id=item.id,
        )


def carregar_regras_ativas(db: Session, cliente_caso_id: int) -> list[RegraAplicavel]:
    """Regras de conversão ativas do caso, ordenadas por id."""
    linhas = (
        db.query(RegraConversao)
        .filter(RegraConversao.cliente_caso_id == cliente_caso_id, RegraConversao.ativa.is_(True))
        .order_by(RegraConversao.id)
        .all()
    )
    return [
        RegraAplicavel(
            id=r.id,
            escopo=r.escopo,
            unidade_alvo=r.unidade_alvo,
            familia_unidade=r.familia_unidade,
            contador=r.contador,
            contador_modo=r.contador_modo or "qualquer",
            origem_peso=r.origem_peso or "nenhum",
            peso_kg_fixo=Decimal(r.peso_kg_fixo) if r.peso_kg_fixo is not None else None,
            unidades_por_embalagem=(
                Decimal(r.unidades_por_embalagem) if r.unidades_por_embalagem is not None else None
            ),
            usar_contador=bool(r.usar_contador),
            item_nota_id=r.item_nota_id,
            produto_canonico_id=r.produto_canonico_id,
        )
        for r in linhas
    ]


def _unidades_de_contagem(db: Session, canonico_ids: set[int]) -> dict[int, str]:
    unidades: dict[int, str] = {}
    ids = sorted(canonico_ids)
    for inicio in range(0, len(ids), TAMANHO_BLOCO_DELETE):
        bloco = ids[inicio : inicio + TAMANHO_BLOCO_DELETE]
        for canonico_id, unidade in (
            db.query(ProdutoCanonico.id, ProdutoCanonico.unidade_contagem)
            .filter(ProdutoCanonico.id.in_(bloco))
            .all()
        ):
            unidades[canonico_id] = unidade or "KG"
    return unidades


def _chave_ordem(nota: Nota, item: ItemNota) -> tuple:
    return (nota.data_emissao or datetime.min, nota.id, item.numero_item or 0, item.id)


def _rotulo(linha: _Linha) -> str:
    return f"NF {linha.nota.numero or linha.nota.chave_acesso} item {linha.item.numero_item}"


def _gravavel(fator: Optional[Decimal]) -> Optional[Decimal]:
    """Fator no formato da coluna (Numeric(15, 6)), ou None se não couber."""
    if fator is None:
        return None
    fator = fator.quantize(_FATOR_ESCALA)
    return fator if abs(fator) < _FATOR_MAXIMO else None


def _fator_gravavel(conversao: Conversao | ForaDaConta) -> Optional[Decimal]:
    """Fator (unidade final por unidade comercial) no formato da coluna, ou None."""
    if not isinstance(conversao, Conversao):
        return None
    return _gravavel(conversao.fator)


def _aplicar_conversao(linha: _Linha, conversao: Conversao) -> None:
    linha.conversao = conversao
    linha.quantidade_convertida = quantizar_quantidade(conversao.quantidade)
    linha.unidade_final = conversao.unidade
    linha.fator_descricao = conversao.descricao_fator
    linha.origem_fator = conversao.origem
    linha.regra_conversao_id = conversao.regra_id
    linha.regra_escopo = conversao.regra_escopo


def _fora_por_conversao(linha: _Linha, conversao: ForaDaConta) -> None:
    """Item fora por não ter conversão: vai para a fila de quantidade (sem
    sugestão até os sinais rodarem), exceto `campos_trib_ausentes` (pede
    reprocessar) e `regra_nao_aplicavel`, que ficam com o código atual."""
    linha.situacao, linha.motivo = "fora", conversao.motivo
    if conversao.codigo in (motivos.CAMPOS_TRIB_AUSENTES, motivos.REGRA_NAO_APLICAVEL):
        linha.motivo_codigo = conversao.codigo
    else:
        linha.motivo_codigo = motivos.QUANTIDADE_SEM_SUGESTAO
        linha.motivo_conversao = conversao.codigo


def _classificar_e_converter(
    itens_notas: list[tuple[ItemNota, Nota]],
    operacoes_negadas: Optional[dict[str, tuple[str, str]]] = None,
    contexto: Optional[_ContextoConversao] = None,
) -> list[_Linha]:
    operacoes_negadas = operacoes_negadas or {}
    contexto = contexto or _ContextoConversao()
    linhas: list[_Linha] = []
    for item, nota in itens_notas:
        classificacao = classificar_item(
            nota.tipo, nota.tp_nf, nota.fin_nfe, item.cfop, nota.situacao
        )
        negada = operacoes_negadas.get(nota.chave_acesso)
        papel_original = None
        if negada is not None and classificacao.codigo != motivos.NOTA_CANCELADA:
            papel_original = classificacao.papel
            tipo_evento, protocolo = negada
            classificacao = Classificacao(
                "fora",
                f"destinatário registrou {TIPOS_OPERACAO_NEGADA[tipo_evento]} "
                f"(evento {tipo_evento}, protocolo {protocolo or 'sem protocolo'})",
                classificacao.derivado_do_cfop,
                motivos.OPERACAO_NEGADA,
            )
        unidade_contagem = contexto.unidade_de(item.produto_canonico_id)
        conversao = contexto.converter(item, item.produto_canonico_id, unidade_contagem)
        linha = _Linha(
            item=item,
            nota=nota,
            classificacao=classificacao,
            conversao=conversao,
            papel_original=papel_original,
            unidade_contagem=unidade_contagem,
        )
        if isinstance(conversao, Conversao):
            _aplicar_conversao(linha, conversao)
        if classificacao.derivado_do_cfop:
            linha.alertas.append(ALERTA_DERIVADO)
        if classificacao.papel in ("compra", "venda") and nota.fin_nfe in (2, 3):
            linha.alertas.append(ALERTA_FIN_NFE.format(fin=nota.fin_nfe))

        papel = classificacao.papel
        if papel == "compra" or papel == "venda":
            if isinstance(conversao, Conversao):
                linha.situacao = "entrou" if papel == "compra" else "saiu"
            else:
                _fora_por_conversao(linha, conversao)
        elif papel == "devolucao_ao_fornecedor":
            linha.situacao = "devolucao_descontada"  # ajustado no casamento
            if not isinstance(conversao, Conversao):
                # Os critérios de casamento não dependem da quantidade: a falha
                # espera o casamento, que reconverte na unidade da compra.
                linha.conversao_falhou = conversao
        else:  # devolucao_de_venda, fora
            linha.situacao, linha.motivo = "fora", classificacao.motivo
            linha.motivo_codigo = classificacao.codigo
        linhas.append(linha)
    return linhas


def _dados_do_item(linha: _Linha) -> sinais_quantidade.DadosItem:
    item = linha.item
    gtin = gtin_valido(item.cean) or gtin_valido(item.cean_trib)
    brutos = tuple(c.strip() for c in (item.cean, item.cean_trib) if c and c.strip())
    return sinais_quantidade.DadosItem(
        unidade_com=item.unidade,
        quantidade_com=item.quantidade,
        unidade_trib=item.unidade_trib,
        quantidade_trib=item.quantidade_trib,
        descricao=item.descricao_original,
        valor_total=item.valor_total,
        canonico_id=item.produto_canonico_id,
        gtin=gtin,
        gtins_brutos=brutos,
        descricao_normalizada=linha.descricao_normalizada,
    )


def _indices_de_sinais(
    linhas: list[_Linha],
) -> tuple[sinais_quantidade.IndiceFatores, sinais_quantidade.ReferenciasPreco]:
    """Histórico de fatores (S4) e referências de preço (S5) dos itens já
    convertidos. Precisa de todos os itens convertidos antes."""
    historico: sinais_quantidade.IndiceFatores = {}
    amostras: list[tuple[Optional[tuple], Decimal]] = []
    for linha in linhas:
        if not isinstance(linha.conversao, Conversao):
            continue
        dados = _dados_do_item(linha)
        conversao = linha.conversao
        if conversao.fator > 0:
            sinais_quantidade.registrar_fator(
                historico,
                canonico_id=dados.canonico_id,
                gtin=dados.gtin,
                unidade_com=dados.unidade_com,
                fator=conversao.fator,
                unidade=conversao.unidade,
            )
        valor, quantidade = linha.item.valor_total, linha.quantidade_convertida
        if linha.situacao == "entrou" and valor is not None and quantidade is not None and quantidade > 0:
            chave = sinais_quantidade.chave_preco(
                conversao.unidade, dados.canonico_id, dados.gtin, dados.descricao_normalizada
            )
            amostras.append((chave, Decimal(valor) / quantidade))
    return historico, sinais_quantidade.construir_referencias_preco(amostras)


def _sugerir_para(
    linha: _Linha,
    historico: sinais_quantidade.IndiceFatores,
    referencias: sinais_quantidade.ReferenciasPreco,
    canonico_id: Optional[int] = None,
) -> None:
    """Sinais para uma linha da fila (`quantidade_sem_sugestao`): só sugere, o
    item continua fora. `canonico_id` substitui o do item (devolução que usa o
    canônico da compra casada)."""
    dados = _dados_do_item(linha)
    if canonico_id is not None:
        dados = dataclasses.replace(dados, canonico_id=canonico_id)
    sugestao = sinais_quantidade.sugerir_fator(dados, linha.unidade_contagem, historico, referencias)
    if sugestao is None:
        return
    fator = _gravavel(sugestao.fator)
    linha.fator_sugerido = fator
    linha.unidade_sugerida = sugestao.unidade
    linha.confianca_sugestao = sugestao.confianca
    linha.evidencia_sugestao = sugestao.evidencia
    if sugestao.confianca == sinais_quantidade.CONFIANCA_MEDIA and fator is not None:
        linha.motivo_codigo = motivos.QUANTIDADE_COM_SUGESTAO


def _aplicar_sinais(
    linhas: list[_Linha],
) -> tuple[sinais_quantidade.IndiceFatores, sinais_quantidade.ReferenciasPreco]:
    """Roda os sinais (S1 a S5) nos itens que ficaram fora por conversão. Só
    sugere: o item continua fora da conta. Roda depois da conversão de todos os
    itens porque S4 precisa dos resolvidos e S5 das medianas de preço. Devolve
    os índices, que o casamento de devoluções reaproveita."""
    historico, referencias = _indices_de_sinais(linhas)
    for linha in linhas:
        if linha.motivo_codigo in motivos.CODIGOS_AGUARDANDO_QUANTIDADE:
            linha.peso_lido_kg = _gravavel(peso_unitario_na_descricao(linha.item.descricao_original))
        if linha.motivo_codigo == motivos.QUANTIDADE_SEM_SUGESTAO:
            _sugerir_para(linha, historico, referencias)
    return historico, referencias


def _fornecedor_da_devolucao(nota: Nota) -> Optional[str]:
    """CNPJ do fornecedor: o emitente quando a devolução veio do fornecedor
    (nota de entrada do cliente), o destinatário quando o cliente a emitiu."""
    if getattr(nota.tipo, "value", nota.tipo) == "entrada":
        return nota.emitente_cnpj
    return nota.destinatario_cnpj


def _canonico_compativel(devolucao: _Linha, compra: _Linha) -> bool:
    """False quando devolução e compra têm produto canônico e eles diferem: a
    revisão humana disse que são produtos distintos, então não casa."""
    a, b = devolucao.item.produto_canonico_id, compra.item.produto_canonico_id
    return a is None or b is None or a == b


def _candidatos_compra(
    devolucao: _Linha, compras: list[_Linha], respeitar_canonico: bool = True
) -> list[_Linha]:
    """Itens de compra que correspondem ao item devolvido, pelo primeiro
    critério (na ordem) que achar alguém: mesmo produto canônico, mesmo GTIN
    válido, mesmo cProd (só devolução emitida pelo fornecedor, que usa a mesma
    tabela de códigos) e mesma descrição normalizada. Os critérios sem
    canônico só aceitam compras sem canônico ou com o MESMO canônico da
    devolução (`respeitar_canonico=False` desliga isso, só para explicar o
    motivo de uma devolução que ficou fora)."""
    canonico = devolucao.item.produto_canonico_id
    if canonico is not None:
        achados = [c for c in compras if c.item.produto_canonico_id == canonico]
        if achados:
            return achados

    def _ok(lista: list[_Linha]) -> list[_Linha]:
        return [c for c in lista if not respeitar_canonico or _canonico_compativel(devolucao, c)]

    gtins = devolucao.gtins
    if gtins:
        achados = _ok([c for c in compras if c.gtins & gtins])
        if achados:
            return achados

    if getattr(devolucao.nota.tipo, "value", devolucao.nota.tipo) == "entrada":
        codigo = (devolucao.item.codigo_produto or "").strip().upper()
        if codigo:
            achados = _ok(
                [c for c in compras if (c.item.codigo_produto or "").strip().upper() == codigo]
            )
            if achados:
                return achados

    descricao = devolucao.descricao_normalizada
    if descricao:
        return _ok([c for c in compras if c.descricao_normalizada == descricao])
    return []


def _resumo_chaves(chaves: list[str]) -> str:
    if len(chaves) <= MAX_CHAVES_NO_MOTIVO:
        return ", ".join(chaves)
    return f"{len(chaves)} chaves citadas"


def _explicar_chave_sem_compra(
    chave: str,
    fornecedor: Optional[str],
    notas_por_chave: dict[str, Nota],
    linhas_por_chave: dict[str, list[_Linha]],
) -> tuple[str, str]:
    """(categoria, texto) do motivo de uma chave citada não ter virado compra:
    'nao_importada', 'fora_da_conta' ou 'outro_fornecedor'."""
    nota = notas_por_chave.get(chave)
    if nota is None:
        return "nao_importada", f"{chave}: compra citada não importada"
    if not fornecedor or nota.emitente_cnpj != fornecedor:
        return (
            "outro_fornecedor",
            f"{chave}: compra citada é de outro fornecedor (CNPJ {nota.emitente_cnpj})",
        )
    motivos = list(
        dict.fromkeys(
            (l.motivo or l.classificacao.motivo or l.classificacao.papel)
            for l in linhas_por_chave.get(chave, [])
        )
    )
    detalhe = "; ".join(motivos) if motivos else "nota sem itens"
    return "fora_da_conta", f"{chave}: compra citada importada, mas fora da conta ({detalhe})"


def _casar_devolucoes(
    linhas: list[_Linha],
    referencias: dict[int, list[str]],
    chaves_compra: dict[str, list[_Linha]],
    eventos_por_chave: dict[str, list[EventoResumo]],
    ligacoes_410300: dict[str, list[tuple[str, str]]],
    notas_por_chave: Optional[dict[str, Nota]] = None,
    linhas_por_chave: Optional[dict[str, list[_Linha]]] = None,
    reconverter: Optional[Callable[[_Linha, str, Optional[int]], Conversao | ForaDaConta]] = None,
    sugerir: Optional[Callable[[_Linha, Optional[int]], None]] = None,
) -> None:
    """`reconverter(devolucao, unidade, canonico_da_compra)` reconverte uma
    devolução na unidade da compra casada, quando as duas diferem ou quando a
    conversão própria da devolução falhou (`conversao_falhou`): os critérios de
    casamento não dependem da quantidade, e achada a compra a devolução é
    convertida com a unidade de contagem e as regras do canônico dela. Só se
    ainda assim falhar vai para a fila de quantidade (`sugerir(devolucao,
    canonico_da_compra)` calcula os sinais na unidade da compra)."""
    notas_por_chave = notas_por_chave or {}
    linhas_por_chave = linhas_por_chave or {}
    descontado: dict[int, Decimal] = defaultdict(lambda: _ZERO)  # item_compra_id -> kg
    devolucoes = [
        l for l in linhas
        if l.classificacao.papel == "devolucao_ao_fornecedor" and l.situacao == "devolucao_descontada"
    ]
    devolucoes.sort(key=lambda l: _chave_ordem(l.nota, l.item))

    for dev in devolucoes:
        refs = referencias.get(dev.nota.id, [])
        ligacoes = ligacoes_410300.get(dev.nota.chave_acesso, [])
        if not refs and not ligacoes:
            dev.situacao, dev.motivo = "fora", "devolução sem refNFe"
            dev.motivo_codigo = motivos.DEVOLUCAO_SEM_REFNFE
            continue

        fornecedor = _fornecedor_da_devolucao(dev.nota)

        def _compras_das_chaves(chaves: list[str]) -> list[_Linha]:
            achadas: list[_Linha] = []
            for chave in chaves:
                for compra in chaves_compra.get(chave, []):
                    if fornecedor and compra.nota.emitente_cnpj == fornecedor:
                        achadas.append(compra)
            return achadas

        compras = _compras_das_chaves(refs)
        protocolos_410300: list[str] = []
        if not compras and ligacoes:
            # Sem refNFe utilizável: a compra citada pelo evento 410300 (a chave
            # do evento é a compra, a referenciadora é esta devolução) faz o papel.
            chaves_evento = list(dict.fromkeys(chave for chave, _ in ligacoes))
            compras = _compras_das_chaves(chaves_evento)
            usadas = {c.nota.chave_acesso for c in compras}
            protocolos_410300 = list(
                dict.fromkeys((protocolo or "sem protocolo") for chave, protocolo in ligacoes if chave in usadas)
            )
        if not compras:
            citadas = list(dict.fromkeys(refs)) or list(dict.fromkeys(chave for chave, _ in ligacoes))
            origem = "refNFe" if refs else "evento 410300 aponta para"
            explicacoes = [
                _explicar_chave_sem_compra(c, fornecedor, notas_por_chave, linhas_por_chave) for c in citadas
            ]
            dev.situacao = "fora"
            dev.motivo_codigo = motivos.DEVOLUCAO_SEM_COMPRA
            if len(citadas) <= MAX_CHAVES_NO_MOTIVO:
                dev.motivo = (
                    f"devolução sem compra correspondente ({origem}): "
                    + "; ".join(texto for _, texto in explicacoes)
                )
            else:
                por_categoria = {
                    cat: sum(1 for c, _ in explicacoes if c == cat)
                    for cat in ("nao_importada", "fora_da_conta", "outro_fornecedor")
                }
                dev.motivo = (
                    f"devolução sem compra correspondente ({origem}): {len(citadas)} chaves citadas, "
                    f"{por_categoria['nao_importada']} não importada(s), "
                    f"{por_categoria['fora_da_conta']} importada(s) fora da conta, "
                    f"{por_categoria['outro_fornecedor']} de outro fornecedor"
                )
                dev.alertas.append("chaves citadas pela devolução: " + " | ".join(t for _, t in explicacoes))
            continue

        candidatos = _candidatos_compra(dev, compras)
        if not candidatos:
            dev.situacao = "fora"
            citadas = list(dict.fromkeys(refs)) or list(dict.fromkeys(chave for chave, _ in ligacoes))
            ref_txt = ("refNFe " + _resumo_chaves(citadas)) if refs else "evento 410300"
            divergentes = _candidatos_compra(dev, compras, respeitar_canonico=False)
            if divergentes:
                dev.motivo_codigo = motivos.DEVOLUCAO_CANONICO_DIFERENTE
                dev.motivo = (
                    f"devolução com produto normalizado diferente do da compra citada ({ref_txt}); "
                    "não casada, conforme a revisão humana"
                )
            else:
                dev.motivo_codigo = motivos.DEVOLUCAO_SEM_ITEM
                dev.motivo = f"devolução sem item correspondente nas compras citadas ({ref_txt})"
            if len(citadas) > MAX_CHAVES_NO_MOTIVO:
                dev.alertas.append("chaves citadas pela devolução: " + " ".join(citadas))
            continue

        mesmas = [c for c in candidatos if c.unidade_final == dev.unidade_final]
        if mesmas:
            candidatos = mesmas  # nunca desconta de compra em outra unidade
        else:
            unidade_alvo = candidatos[0].unidade_final
            candidatos = [c for c in candidatos if c.unidade_final == unidade_alvo]
            unidade_dev = dev.unidade_final
            nova = (
                reconverter(dev, unidade_alvo, candidatos[0].item.produto_canonico_id)
                if reconverter is not None and unidade_alvo is not None
                else None
            )
            if dev.conversao_falhou is not None and isinstance(nova, ForaDaConta):
                dev.situacao = "fora"
                dev.conversao, dev.conversao_falhou = nova, None
                dev.unidade_contagem = unidade_alvo
                dev.canonico_da_compra = candidatos[0].item.produto_canonico_id
                _fora_por_conversao(dev, nova)
                if dev.motivo_codigo in motivos.CODIGOS_AGUARDANDO_QUANTIDADE:
                    dev.peso_lido_kg = _gravavel(peso_unitario_na_descricao(dev.item.descricao_original))
                if dev.motivo_codigo == motivos.QUANTIDADE_SEM_SUGESTAO and sugerir is not None:
                    sugerir(dev, dev.canonico_da_compra)
                continue
            if not isinstance(nova, Conversao) or nova.unidade != unidade_alvo:
                detalhe = f": {nova.motivo}" if isinstance(nova, ForaDaConta) else ""
                dev.situacao = "fora"
                dev.motivo_codigo = motivos.DEVOLUCAO_UNIDADE_DIFERENTE
                dev.motivo = (
                    f"devolução em {unidade_dev}, mas a compra casada conta em {unidade_alvo} e a devolução "
                    f"não pôde ser convertida nela{detalhe}"
                )
                continue
            _aplicar_conversao(dev, nova)
            dev.unidade_contagem = unidade_alvo
            if dev.conversao_falhou is not None:
                dev.conversao_falhou = None
                dev.alertas.append(
                    f"devolução sem conversão própria, convertida em {unidade_alvo} pelas regras da compra "
                    f"({nova.descricao_fator})"
                )
            else:
                dev.alertas.append(
                    f"devolução reconvertida de {unidade_dev} para {unidade_alvo} para casar com a compra "
                    f"({nova.descricao_fator})"
                )

        a_descontar = dev.quantidade_convertida or _ZERO
        total = _ZERO
        primeiro_com_desconto: Optional[_Linha] = None
        for compra in candidatos:
            capacidade = (compra.quantidade_convertida or _ZERO) - descontado[compra.item.id]
            if capacidade <= 0:
                continue
            parte = min(capacidade, a_descontar - total)
            if parte <= 0:
                break
            descontado[compra.item.id] += parte
            total += parte
            if primeiro_com_desconto is None:
                primeiro_com_desconto = compra
        alvo = primeiro_com_desconto or candidatos[0]

        dev.situacao = "devolucao_descontada"
        dev.motivo = None
        dev.motivo_codigo = None
        dev.quantidade_descontada = quantizar_quantidade(total)
        dev.item_compra_id = alvo.item.id
        if protocolos_410300:
            dev.alertas.append(
                "compra ligada pelo evento 410300 (protocolo " + ", ".join(protocolos_410300) + ")"
            )
        if len(candidatos) > 1:
            outros = "; ".join(_rotulo(c) for c in candidatos if c is not alvo)
            dev.alertas.append(
                f"devolução casou com mais de um item de compra; usado {_rotulo(alvo)}, demais: {outros}"
            )
        excedente = a_descontar - total
        if excedente > 0:
            dev.alertas.append(
                f"devolução maior que a compra: {_fmt(excedente)} {(alvo.unidade_final or 'kg').lower()} não descontados"
            )
        passagem = next(
            (e for e in eventos_por_chave.get(alvo.nota.chave_acesso, []) if e.tipo in TIPOS_PASSAGEM), None
        )
        if passagem is not None and dev.nota.tem_transporte is not True:
            # Evidência de transporte/entrega NÃO anulada na chave da devolução
            # (passagem ou par CT-e/MDF-e/comprovante) vale como transporte.
            if evidencia_de_transporte(eventos_por_chave.get(dev.nota.chave_acesso, [])) is None:
                dev.alertas.append(ALERTA_POSTO_FISCAL.format(evento=passagem.descricao))


def _mediana_sem(ordenados: list[Decimal], posicao: int) -> Optional[Decimal]:
    """Mediana da lista ordenada sem o elemento em `posicao`."""
    n = len(ordenados) - 1
    if n <= 0:
        return None

    def elemento(k: int) -> Decimal:
        return ordenados[k] if k < posicao else ordenados[k + 1]

    if n % 2:
        return elemento(n // 2)
    return (elemento(n // 2 - 1) + elemento(n // 2)) / 2


def _conferir_precos(linhas: list[_Linha]) -> None:
    grupos: dict[tuple, list[_Linha]] = defaultdict(list)
    for linha in linhas:
        if linha.situacao != "entrou":
            continue
        canonico = linha.item.produto_canonico_id
        chave = (
            ("canonico", canonico) if canonico is not None else ("descricao", linha.descricao_normalizada)
        ) + (linha.unidade_final,)
        grupos[chave].append(linha)

    for grupo in grupos.values():
        precos: list[tuple[Decimal, _Linha]] = []
        for linha in grupo:
            valor = linha.item.valor_total
            quantidade = linha.quantidade_convertida
            if valor is not None and quantidade is not None and quantidade > 0:
                precos.append((Decimal(valor) / quantidade, linha))
        if len(precos) < 3:  # precisa de pelo menos 2 outros itens além do próprio
            continue
        precos.sort(key=lambda p: (p[0], p[1].item.id))
        valores = [p[0] for p in precos]
        for posicao, (_, linha) in enumerate(precos):
            alerta = conferir_preco_por_kg(
                linha.item.valor_total,
                linha.quantidade_convertida,
                _mediana_sem(valores, posicao),
                unidade=linha.unidade_final or "KG",
            )
            if alerta:
                linha.alertas.append(alerta)


def _alertar_nfe_referenciada(
    linhas: list[_Linha], eventos_410300: dict[str, set[str]], chaves_importadas: set[str]
) -> None:
    for linha in linhas:
        if linha.situacao != "entrou":
            continue
        for chave in sorted(eventos_410300.get(linha.nota.chave_acesso, ())):
            if chave not in chaves_importadas:
                linha.alertas.append(f"NF-e referenciada pela nota {chave}, que não foi importada")


def _itens_do_caso(db: Session, cliente_caso_id: int) -> list[tuple[ItemNota, Nota]]:
    notas_itens = (
        db.query(ItemNota, Nota)
        .join(Nota, Nota.id == ItemNota.nota_id)
        .filter(Nota.cliente_caso_id == cliente_caso_id)
        .all()
    )
    notas_itens.sort(key=lambda par: _chave_ordem(par[1], par[0]))
    return notas_itens


def _construir_indice_gtin(
    notas_itens: list[tuple[ItemNota, Nota]], operacoes_negadas: dict[str, tuple[str, str]]
) -> IndiceGtinMarca:
    """Índice GTIN -> marca com os itens de COMPRA (papel decidido por
    `classificar_item`, a mesma regra do resto do motor) de notas não
    canceladas e sem operação negada (`chaves_operacao_negada`). Devolução,
    venda, nota cancelada ou negada e o que não é compra não ensinam marca."""
    indice = IndiceGtinMarca()
    for item, nota in notas_itens:
        if nota.chave_acesso in operacoes_negadas:
            continue
        classificacao = classificar_item(nota.tipo, nota.tp_nf, nota.fin_nfe, item.cfop, nota.situacao)
        if classificacao.papel != "compra":
            continue
        referencia = f"NF {nota.numero or nota.chave_acesso} item {item.numero_item} (chave {nota.chave_acesso})"
        for cean in (item.cean, item.cean_trib):
            indice.adicionar(cean, item.descricao_original or "", referencia, chave_nota=nota.chave_acesso)
    return indice


def _alertar_marca_divergente(linhas: list[_Linha], indice: IndiceGtinMarca) -> None:
    """Item que não é compra e escreve uma marca diferente da que as compras
    dão ao seu GTIN: mantém a marca da descrição (decidida em atribuir_marcas)
    e ganha o alerta."""
    for linha in linhas:
        if linha.classificacao.papel == "compra":
            continue
        escrita = marca_na_descricao(linha.item.descricao_original or "")
        if escrita is None:
            continue
        for cean in (linha.item.cean, linha.item.cean_trib):
            achado = indice.marca_do_gtin(cean)
            if achado is not None and achado.marca != escrita:
                linha.alertas.append(
                    ALERTA_MARCA_DIVERGENTE.format(
                        gtin=(cean or "").strip(), marca=achado.marca, notas=achado.notas, escrita=escrita
                    )
                )
                break


def atribuir_marcas(
    db: Session,
    cliente_caso_id: int,
    notas_itens: Optional[list[tuple[ItemNota, Nota]]] = None,
    indice: Optional[IndiceGtinMarca] = None,
) -> dict:
    """Grava `marca`, `marca_origem` e `marca_evidencia` em cada item do caso.

    Determinístico (app/contagem/marca.py): marca escrita na descrição; senão,
    GTIN completo e válido igual ao de itens de COMPRA que escrevem a marca em
    pelo menos 2 notas distintas (sem conflito entre compras); senão,
    indeterminada. O índice GTIN->marca (`_construir_indice_gtin`, ou o
    `indice` recebido) só recebe itens de compra de notas não canceladas e
    sem operação negada (devolução, venda, nota cancelada ou negada não
    ensinam marca). Idempotente: só toca no item cuja decisão mudou. Não faz commit.
    """
    if notas_itens is None:
        notas_itens = _itens_do_caso(db, cliente_caso_id)

    if indice is None:
        indice = _construir_indice_gtin(notas_itens, chaves_operacao_negada(db, cliente_caso_id))

    resumo = {"itens": len(notas_itens), "alterados": 0, "descricao": 0, "gtin": 0, "indeterminada": 0}
    for item, _ in notas_itens:
        decisao = decidir_marca(item.descricao_original or "", [item.cean, item.cean_trib], indice)
        evidencia = decisao.evidencia[:TAMANHO_MAX_EVIDENCIA_MARCA]
        resumo[decisao.origem] += 1
        if (item.marca, item.marca_origem, item.marca_evidencia) != (decisao.marca, decisao.origem, evidencia):
            if item.marca != decisao.marca:
                # A decisão da IA de "sem sugestão" se baseou em outra marca.
                item.ia_sem_sugestao_em = None
                item.ia_sem_sugestao_motivo = None
            item.marca = decisao.marca
            item.marca_origem = decisao.origem
            item.marca_evidencia = evidencia
            resumo["alterados"] += 1
    db.flush()
    return resumo


def calcular_linhas(
    db: Session,
    cliente_caso_id: int,
    *,
    regras: Optional[Sequence[RegraAplicavel]] = None,
    atribuir_marcas_antes: bool = True,
) -> list[LinhaCalculada]:
    """Calcula as linhas de `contagem_itens` do caso SEM gravá-las, na ordem
    (data da nota, nota, item). Cada linha traz o item, a nota, a situação, o
    motivo/código, a conversão (quantidade, unidade final, fator, origem,
    regra), a sugestão da fila, os alertas e o canônico efetivo
    (`produto_canonico_efetivo`).

    `regras=None` carrega as regras ativas do caso (`carregar_regras_ativas`);
    a prévia de uma regra passa as ativas mais a hipotética (ids não
    persistidos servem). `atribuir_marcas_antes=False` não grava a marca dos
    itens (a prévia não escreve nada). Não faz commit."""
    notas_itens = _itens_do_caso(db, cliente_caso_id)
    operacoes_negadas = chaves_operacao_negada(db, cliente_caso_id)
    indice_gtin = _construir_indice_gtin(notas_itens, operacoes_negadas)
    if atribuir_marcas_antes:
        atribuir_marcas(db, cliente_caso_id, notas_itens, indice_gtin)

    if regras is None:
        regras = carregar_regras_ativas(db, cliente_caso_id)
    canonicos = {item.produto_canonico_id for item, _ in notas_itens if item.produto_canonico_id is not None}
    contexto = _ContextoConversao.montar(regras, _unidades_de_contagem(db, canonicos))

    referencias: dict[int, list[str]] = defaultdict(list)
    for nota_id, chave in (
        db.query(NotaReferencia.nota_id, NotaReferencia.chave_referenciada)
        .join(Nota, Nota.id == NotaReferencia.nota_id)
        .filter(Nota.cliente_caso_id == cliente_caso_id)
        .order_by(NotaReferencia.id)
        .all()
    ):
        referencias[nota_id].append(chave)

    eventos = (
        db.query(
            EventoNFe.chave_acesso,
            EventoNFe.tipo_evento,
            EventoNFe.chave_referenciadora,
            EventoNFe.protocolo,
            EventoNFe.cstat,
            EventoNFe.tp_amb,
            EventoNFe.chave_documento,
        )
        .filter(EventoNFe.cliente_caso_id == cliente_caso_id)
        .order_by(EventoNFe.id)
        .all()
    )
    eventos_por_chave: dict[str, list[EventoResumo]] = defaultdict(list)
    eventos_410300: dict[str, set[str]] = defaultdict(set)
    # chave da nota referenciadora (a devolução) -> [(chave da compra citada, protocolo)]
    ligacoes_410300: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for chave, tipo, referenciadora, protocolo, cstat, tp_amb, chave_documento in eventos:
        eventos_por_chave[chave].append(
            EventoResumo(tipo, protocolo or "", chave_documento or "", cstat or "", tp_amb)
        )
        if tipo == TIPO_NFE_REFERENCIADA and referenciadora:
            eventos_410300[chave].add(referenciadora)
            ligacoes_410300[referenciadora].append((chave, protocolo or ""))

    linhas = _classificar_e_converter(notas_itens, operacoes_negadas, contexto)
    historico_sinais, referencias_sinais = _aplicar_sinais(linhas)

    chaves_compra: dict[str, list[_Linha]] = defaultdict(list)
    for linha in linhas:
        if linha.situacao == "entrou":
            chaves_compra[linha.nota.chave_acesso].append(linha)

    notas_por_chave = {nota.chave_acesso: nota for _, nota in notas_itens}
    linhas_por_chave: dict[str, list[_Linha]] = defaultdict(list)
    for linha in linhas:
        linhas_por_chave[linha.nota.chave_acesso].append(linha)

    def reconverter(dev: _Linha, unidade: str, canonico_da_compra: Optional[int]) -> Conversao | ForaDaConta:
        # Regras do item da devolução e do canônico da COMPRA, na unidade da compra.
        return contexto.converter(dev.item, canonico_da_compra, unidade)

    def sugerir(dev: _Linha, canonico_da_compra: Optional[int]) -> None:
        _sugerir_para(dev, historico_sinais, referencias_sinais, canonico_da_compra)

    _casar_devolucoes(
        linhas,
        referencias,
        chaves_compra,
        eventos_por_chave,
        ligacoes_410300,
        notas_por_chave,
        linhas_por_chave,
        reconverter,
        sugerir,
    )
    _conferir_precos(linhas)
    _alertar_marca_divergente(linhas, indice_gtin)
    _alertar_nfe_referenciada(
        linhas, eventos_410300, {nota.chave_acesso for _, nota in notas_itens}
    )

    canonico_por_item = {linha.item.id: linha.item.produto_canonico_id for linha in linhas}
    for linha in linhas:
        linha.produto_canonico_efetivo = linha.item.produto_canonico_id
        if linha.situacao == "fora" and linha.canonico_da_compra is not None:
            # Devolução na fila por quantidade: o produto é o da compra casada,
            # para ele aparecer como total parcial e no aviso de quantidade.
            linha.produto_canonico_efetivo = linha.canonico_da_compra
        if linha.situacao == "devolucao_descontada" and linha.item_compra_id is not None:
            # A devolução costuma vir sem canônico (ou com outro): vale o da compra.
            linha.produto_canonico_efetivo = (
                canonico_por_item.get(linha.item_compra_id) or linha.produto_canonico_efetivo
            )
    return linhas


def recalcular_contagem(db: Session, cliente_caso_id: int) -> dict:
    """Recalcula `contagem_itens` do caso (`calcular_linhas` + gravação). Não
    faz commit. Devolve um resumo com as contagens por situação."""
    linhas = calcular_linhas(db, cliente_caso_id)

    agora = datetime.utcnow()
    # DELETE por cliente_caso_id (índice secundário) em REPEATABLE READ faz
    # next-key lock no intervalo e trava casos vizinhos; apagar pela PK dos
    # itens do caso, em blocos, só trava as próprias linhas.
    ids_do_caso = [linha.item.id for linha in linhas]
    for inicio in range(0, len(ids_do_caso), TAMANHO_BLOCO_DELETE):
        bloco = ids_do_caso[inicio : inicio + TAMANHO_BLOCO_DELETE]
        db.execute(delete(ContagemItem).where(ContagemItem.item_nota_id.in_(bloco)))
    resumo = {"itens": len(linhas), "entrou": 0, "devolucao_descontada": 0, "saiu": 0, "fora": 0}
    registros = []
    for linha in linhas:
        resumo[linha.situacao] += 1
        registros.append(
            ContagemItem(
                item_nota_id=linha.item.id,
                cliente_caso_id=cliente_caso_id,
                situacao=linha.situacao,
                motivo=_cortar(linha.motivo, TAMANHO_MOTIVO),
                motivo_codigo=_cortar(linha.motivo_codigo, TAMANHO_MOTIVO_CODIGO),
                papel=_cortar(linha.papel_original or linha.classificacao.papel, TAMANHO_PAPEL),
                fator=_fator_gravavel(linha.conversao),
                quantidade_convertida=linha.quantidade_convertida,
                unidade_final=_cortar(linha.unidade_final, TAMANHO_UNIDADE_FINAL),
                fator_descricao=_cortar(linha.fator_descricao, TAMANHO_FATOR),
                quantidade_descontada=linha.quantidade_descontada,
                item_compra_id=linha.item_compra_id,
                produto_canonico_id=linha.produto_canonico_efetivo,
                origem_fator=_cortar(linha.origem_fator, TAMANHO_ORIGEM_FATOR),
                regra_conversao_id=linha.regra_conversao_id,
                regra_escopo=_cortar(linha.regra_escopo, TAMANHO_REGRA_ESCOPO),
                motivo_conversao=_cortar(linha.motivo_conversao, TAMANHO_MOTIVO_CONVERSAO),
                fator_sugerido=linha.fator_sugerido,
                unidade_sugerida=_cortar(linha.unidade_sugerida, TAMANHO_UNIDADE_SUGERIDA),
                confianca_sugestao=_cortar(linha.confianca_sugestao, TAMANHO_CONFIANCA),
                evidencia_sugestao=_cortar(linha.evidencia_sugestao, TAMANHO_EVIDENCIA),
                peso_lido_kg=linha.peso_lido_kg,
                alertas=json.dumps(linha.alertas, ensure_ascii=False),
                calculado_em=agora,
            )
        )
    db.add_all(registros)
    db.flush()
    resumo["com_alerta"] = sum(1 for l in linhas if l.alertas)
    resumo["calculado_em"] = agora.isoformat()
    return resumo
