"""
Normalização de descrições de produtos (xProd) via IA.

Cada NF-e descreve o mesmo produto de formas diferentes ("ARROZ TIO JOAO 5KG",
"ARROZ TIO JOÃO 5 KG"). Este módulo pede à IA para agrupar descrições em
produtos canônicos, dando-lhe a lista de canônicos já existentes como contexto
de matching (sem embeddings/busca vetorial -- ver Instruções do Projeto).
A IA nunca escreve direto no banco: só sugere, revisão humana decide.
"""

from copy import deepcopy
from dataclasses import dataclass
from typing import Any
from typing import Optional

import anthropic
from pydantic import BaseModel, Field

from app.ai.consumo import atual
from app.ai.uso_anthropic import registrar_uso
from app.core.config import settings

_client: Optional[anthropic.Anthropic] = None

# max_tokens é obrigatório na Anthropic (diferente do Gemini). Lote de até
# TAMANHO_LOTE_IA=50 itens (app/workers/tasks.py) -- 50 sugestões em JSON
# (indice + confianca + produto_canonico_id/novo_produto_canonico)
# ficam bem abaixo disso; o valor dá margem de segurança sem chegar perto do
# teto de saída do modelo. Revisar junto se TAMANHO_LOTE_IA mudar.
_MAX_TOKENS = 8000
_MAX_TOKENS_COM_MAPEAMENTOS = 12000

# Teto de uma chamada. O default do SDK para max_tokens=8000 é 600s; com
# até 3 tentativas por lote (app/workers/tasks.py), isso deixaria um lote
# preso por meia hora e estouraria o TTL da trava por caso
# (app/core/trava_normalizacao.py, renovada antes de cada tentativa).
_TIMEOUT_SEGUNDOS = 300.0

_NOME_TOOL_SUGESTOES = "registrar_sugestoes_normalizacao"

_TOOL_SUGESTOES = {
    "name": _NOME_TOOL_SUGESTOES,
    "description": (
        "Registra, para cada item recebido, a sugestão de normalização "
        "correspondente (produto canônico existente ou novo). O item é "
        "identificado pelo campo indice, copiado da entrada."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "sugestoes": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "indice": {"type": "integer", "minimum": 0},
                        "confianca": {"type": "number", "minimum": 0, "maximum": 1},
                        "produto_canonico_id": {"type": ["integer", "null"]},
                        "novo_produto_canonico": {
                            "anyOf": [
                                {
                                    "type": "object",
                                    "properties": {
                                        "nome_canonico": {"type": "string"},
                                        "categoria": {"type": ["string", "null"]},
                                    },
                                    "required": ["nome_canonico"],
                                },
                                {"type": "null"},
                            ]
                        },
                    },
                    "required": ["indice", "confianca"],
                },
            }
        },
        "required": ["sugestoes"],
    },
}

# Mantém constantes separadas por modo para preservar a chamada legada quando
# o agente está desligado e manter estável o prefixo usado pelo cache.
_TOOL_SUGESTOES_COM_MAPEAMENTOS = deepcopy(_TOOL_SUGESTOES)
_TOOL_SUGESTOES_COM_MAPEAMENTOS["input_schema"]["properties"]["sugestoes"]["items"]["properties"][
    "mapeamentos"
] = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {"de": {"type": "string"}, "para": {"type": "string"}},
        "required": ["de", "para"],
    },
}


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        # max_retries=0: o SDK da Anthropic já retenta 429/5xx/erro de rede
        # por padrão (max_retries=2). Aqui a única camada de retry é a do
        # lote em app/workers/tasks.py (TENTATIVAS_POR_LOTE), que já refaz a
        # chamada inteira -- qualquer retry a mais multiplicaria as
        # tentativas e quebraria a regra de parar após 3 falhas seguidas.
        _client = anthropic.Anthropic(
            api_key=settings.anthropic_api_key, max_retries=0, timeout=_TIMEOUT_SEGUNDOS
        )
    return _client


def _gerar_conteudo(client: anthropic.Anthropic, **kwargs) -> anthropic.types.Message:
    return client.messages.create(**kwargs)


class NovoProdutoCanonicoIA(BaseModel):
    # Tetos = tamanho das colunas de produtos_canonicos (nome 255, categoria
    # 120): valor maior falha aqui, na validação da chamada (que não é
    # memorizada e refaz a chamada), e não no INSERT repetido nas tentativas.
    nome_canonico: str = Field(max_length=255)
    categoria: Optional[str] = Field(default=None, max_length=120)


class SugestaoIA(BaseModel):
    # O casamento resposta -> item é SEMPRE por `indice` (posição do item na
    # entrada). `descricao_original` é um eco opcional que o schema da tool
    # não pede mais (custava tokens de saída); continua aceito aqui só para
    # tolerar respostas que o tragam, e nunca é usado para casar: qualquer
    # diferença de hífen, espaço ou acento fazia o item ser descartado em
    # silêncio.
    indice: int = Field(ge=0)
    descricao_original: Optional[str] = None
    # 0 a 1: fora disso estouraria Numeric(5,4) só no INSERT -- validar aqui
    # faz o erro aparecer antes de qualquer escrita no banco.
    confianca: float = Field(ge=0, le=1)
    produto_canonico_id: Optional[int] = None
    novo_produto_canonico: Optional[NovoProdutoCanonicoIA] = None
    # Conteúdo malformado deve ser tolerado sem reprovar o lote já pago.
    mapeamentos: Any = None


class _RespostaNormalizacao(BaseModel):
    sugestoes: list[SugestaoIA]


_SYSTEM_PROMPT = """\
Você normaliza descrições de produtos extraídas de notas fiscais eletrônicas \
(NF-e) brasileiras. Cada item de entrada vem numerado (indice) e traz a \
descrição, a marca, o NCM, a unidade comercial e o emitente. Para cada item, \
decida se ele corresponde a um produto canônico já existente (informe \
produto_canonico_id) ou se representa um produto novo (preencha \
novo_produto_canonico com um nome canônico limpo e, se possível, uma \
categoria). Devolva uma sugestão por item, copiando o indice da entrada em \
cada sugestão. Nunca invente um produto_canonico_id que não esteja na lista \
de canônicos existentes. Informe confianca entre 0 e 1 refletindo sua certeza \
no agrupamento.

MARCA: a marca de cada item é FIXA e vem do sistema (campo marca da entrada), \
decidida por regras determinísticas. Você nunca escolhe, troca nem deduz a \
marca, nem a partir do emitente, do NCM ou de semelhança de texto. Quando a \
marca é "indeterminada", o item não tem marca conhecida.

NOME CANÔNICO = produto + marca (ex: "Linguiça Calabresa Nutribras"), com o \
nome do produto o mais genérico possível. O nome NÃO leva tamanho de \
embalagem, peso, volume nem quantidade por caixa: "15kg", "CX C/20", "5 KG", \
"350ml" não entram no nome, porque o produto é o mesmo em qualquer \
embalagem. Também NÃO leva estado de conservação (congelado, resfriado, \
refrigerado, in natura, CONG, RESF) nem embalagem ou apresentação (IWP, \
PVAR, a vácuo, bandeja, caixa, pacote, granel, inteiro). O que muda o produto \
fica no nome: defumado, temperado, cozido, empanado e cortes de nome \
diferente (bisteca não é carré, lombo não é carré). Item com marca \
indeterminada recebe nome SEM marca e só pode \
casar com um canônico sem marca. Item com marca só pode casar com um canônico \
dessa mesma marca (a lista de canônicos mostra a marca de cada um); se não \
houver, crie um canônico novo com essa marca no nome.

Dois atributos SEMPRE diferenciam produtos, mesmo com o restante da \
descrição idêntico:

1. Parte, tipo ou categoria do item (ex: peito de frango, coxa de frango e \
sobrecoxa de frango são produtos DIFERENTES entre si -- nunca agrupe partes \
distintas de um mesmo animal ou variantes de tipo em um único canônico).
2. Marca (a do sistema, descrita acima): marcas diferentes são produtos \
DIFERENTES.

Fora disso e do que muda o produto (defumado, temperado, cozido, empanado, \
corte de nome diferente), ignore variações de manuseio ao decidir se é o \
mesmo produto -- elas não criam um canônico novo. Por exemplo, "peito de \
frango sem pele" e "peito de frango desossado" são o MESMO produto (termos \
como sem pele, com/sem osso, desossado, resfriado, congelado, in natura, a \
granel ou embalado descrevem a mesma mercadoria, não produtos distintos). O \
mesmo vale para pequenas variações de grafia, acentuação, abreviação ou \
espaçamento, e para caracteres perdidos na nota ("LINGUI A" é "LINGUIÇA"), \
que devem ser toleradas e nunca justificam um canônico novo."""

_SYSTEM_PROMPT_COM_MAPEAMENTOS = (
    _SYSTEM_PROMPT
    + "\n\nMAPEAMENTOS: em cada sugestão, liste somente abreviações ou grafias da descrição que você expandiu "
    "para escolher ou montar o nome canônico, no formato {de, para}. Não inclua unidade, peso, volume, "
    "quantidade ou marca. Se não expandiu nenhum termo, omita o campo mapeamentos."
)


@dataclass(frozen=True)
class ItemParaNormalizar:
    """Um item a normalizar. `indice` é a posição (0..n-1) na lista enviada e
    a única chave de casamento da resposta. `marca` é a decisão determinística
    do sistema (None = indeterminada); o modelo nunca a altera."""

    indice: int
    descricao: str
    marca: Optional[str] = None
    ncm: Optional[str] = None
    unidade: Optional[str] = None
    emitente: Optional[str] = None


def _texto_item(item: ItemParaNormalizar) -> str:
    return (
        f"- indice={item.indice} | descrição: {item.descricao} | "
        f"marca: {item.marca or 'indeterminada'} | NCM: {item.ncm or 'n/d'} | "
        f"unidade: {item.unidade or 'n/d'} | emitente: {item.emitente or 'n/d'}"
    )


def _texto_canonico(c: dict) -> str:
    texto = f"- id={c['id']}: {c['nome_canonico']} (marca: {c.get('marca') or 'sem marca'}"
    if c.get("categoria"):
        texto += f"; categoria: {c['categoria']}"
    return texto + ")"


def _montar_blocos_usuario(
    itens: list[ItemParaNormalizar],
    canonicos_existentes: list[dict],
    quantos_estaveis: Optional[int],
) -> list[dict]:
    """
    Monta o conteúdo da mensagem em blocos. O primeiro (canônicos estáveis)
    leva cache_control e precisa ser byte-idêntico entre os lotes de uma
    execução: só entra nele o que não muda de um lote para o outro.

    `quantos_estaveis`: None = todos os canônicos são estáveis (um bloco com
    cache); N = só os N primeiros são o prefixo estável e o resto (criados
    nesta execução) vai no bloco seguinte, sem cache; 0 = nada é estável
    (candidatos do pré-filtro por embedding mudam a cada lote), tudo num
    bloco só, sem cache.
    """
    if quantos_estaveis is None:
        quantos_estaveis = len(canonicos_existentes)
    base = canonicos_existentes[:quantos_estaveis]
    novos = canonicos_existentes[quantos_estaveis:]
    itens_texto = "\n".join(_texto_item(i) for i in itens)
    instrucao = "Retorne uma sugestão para cada item listado acima, copiando o indice de cada um."

    blocos: list[dict] = []
    texto_final = ""
    if base:
        blocos.append(
            {
                "type": "text",
                "text": "Produtos canônicos existentes:\n"
                + "\n".join(_texto_canonico(c) for c in base)
                + "\n\n",
                "cache_control": {"type": "ephemeral"},
            }
        )
    elif not novos:
        texto_final += "Produtos canônicos existentes:\n(nenhum produto canônico cadastrado ainda)\n\n"
    if novos:
        # Sem prefixo estável (modo 0) o título é o de sempre.
        titulo = "Produtos canônicos criados nesta execução" if base else "Produtos canônicos existentes"
        texto_final += f"{titulo}:\n" + "\n".join(_texto_canonico(c) for c in novos) + "\n\n"
    texto_final += f"Itens a normalizar:\n{itens_texto}\n\n{instrucao}"
    blocos.append({"type": "text", "text": texto_final})
    return blocos


def sugerir_normalizacao(
    itens: list[ItemParaNormalizar],
    canonicos_existentes: list[dict],
    *,
    quantos_estaveis: Optional[int] = None,
) -> list[SugestaoIA]:
    """
    Chama a IA para sugerir, para cada item em `itens`, um produto_canonico
    existente (por id) ou um novo produto canônico. A resposta casa com o item
    pelo `indice` de cada `ItemParaNormalizar` (quem chama faz o casamento).

    `canonicos_existentes` é uma lista de {"id": int, "nome_canonico": str,
    "categoria": str | None, "marca": str | None} usada como contexto de
    matching. `quantos_estaveis` diz quantos dos primeiros formam o prefixo
    estável entre os lotes (cacheado); ver _montar_blocos_usuario.
    """
    if not itens:
        return []

    client = _get_client()

    consumo = atual()
    if consumo is not None:
        consumo.tentativas_claude += 1
        consumo.descricoes_enviadas_ia += len(itens)
    modo_agente = settings.agente_modo
    max_tokens = _MAX_TOKENS if modo_agente == "desligado" else _MAX_TOKENS_COM_MAPEAMENTOS
    system_prompt = _SYSTEM_PROMPT if modo_agente == "desligado" else _SYSTEM_PROMPT_COM_MAPEAMENTOS
    tool_sugestoes = _TOOL_SUGESTOES if modo_agente == "desligado" else _TOOL_SUGESTOES_COM_MAPEAMENTOS
    response = _gerar_conteudo(
        client,
        model=settings.anthropic_model,
        max_tokens=max_tokens,
        # O breakpoint no system cobre também a tool (vem antes no prefixo).
        system=[{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}],
        thinking={"type": "disabled"},
        tools=[tool_sugestoes],
        tool_choice={"type": "tool", "name": _NOME_TOOL_SUGESTOES},
        messages=[
            {
                "role": "user",
                "content": _montar_blocos_usuario(itens, canonicos_existentes, quantos_estaveis),
            }
        ],
    )
    registrar_uso("normalizacao", response)

    # Conta antes da checagem de max_tokens: a resposta cortada também foi paga.
    if consumo is not None:
        consumo.respostas_claude += 1
        usage = getattr(response, "usage", None)
        consumo.tokens_entrada += getattr(usage, "input_tokens", 0) or 0
        consumo.tokens_saida += getattr(usage, "output_tokens", 0) or 0
        consumo.tokens_cache_criacao += getattr(usage, "cache_creation_input_tokens", 0) or 0
        consumo.tokens_cache_leitura += getattr(usage, "cache_read_input_tokens", 0) or 0

    if getattr(response, "stop_reason", None) == "max_tokens":
        # Resposta cortada: itens sem resposta aqui seriam marcados como
        # "sem_resposta" por engano. Falha a tentativa (o lote refaz a chamada).
        raise RuntimeError("Resposta da IA cortada por max_tokens; lote será tentado de novo")

    tool_use = next((bloco for bloco in response.content if bloco.type == "tool_use"), None)
    if tool_use is None:
        raise RuntimeError(
            "Resposta da IA sem bloco tool_use esperado "
            f"(stop_reason={response.stop_reason!r})"
        )

    resposta = _RespostaNormalizacao.model_validate(tool_use.input)
    return resposta.sugestoes
