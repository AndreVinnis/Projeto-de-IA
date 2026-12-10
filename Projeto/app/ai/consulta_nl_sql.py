"""
Tradução de pergunta em linguagem natural para um plano de consulta SQL
somente leitura (RF-006).

Nenhum SQL devolvido aqui é executado diretamente -- cada um ainda passa por
app/core/sql_seguranca.py::validar_e_finalizar_sql antes de qualquer contato
com o banco (RNF-003). Este módulo só decide o texto do(s) SQL(s) e o modelo
de frase-resposta; quem decide se cada SQL roda é a validação determinística,
e quem decide o valor que preenche cada marcador da frase é
app/core/resposta_consulta.py -- a IA não escreve o número final diretamente
na frase, ela escreve o SQL que o produz e um marcador; app/api/routes_consulta.py
e app/core/resposta_consulta.py são quem valida a estrutura do plano (consulta
"resposta" precisa devolver 1 linha só, marcador só pode ler de "resposta"
etc.) antes de aceitar o valor.
"""

from dataclasses import dataclass
from typing import Literal, Optional

import anthropic
from pydantic import BaseModel

from app.ai.anthropic_retry import retry_anthropic
from app.ai.uso_anthropic import registrar_uso
from app.contagem.nome_canonico import agrupar_canonicos
from app.core.config import settings

_client: Optional[anthropic.Anthropic] = None

FINALIDADES_VALIDAS = {"resposta", "fontes", "listagem"}
MAX_CONSULTAS = 3

# Saída bem menor que a normalização: no máximo MAX_CONSULTAS=3 SQLs (SQL
# neste domínio raramente passa de ~300 tokens) + um resposta_modelo curto.
# 2048 dá margem folgada mesmo para consultas com vários JOINs.
_MAX_TOKENS = 2048

_NOME_TOOL_PLANO = "registrar_plano_consulta"

_TOOL_PLANO = {
    "name": _NOME_TOOL_PLANO,
    "description": (
        "Registra o plano de consultas SQL somente leitura (até 3) e, "
        "quando aplicável, o modelo de frase-resposta com marcadores."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "consultas": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "finalidade": {
                            "type": "string",
                            "enum": ["resposta", "fontes", "listagem"],
                        },
                        "sql": {"type": "string"},
                    },
                    "required": ["finalidade", "sql"],
                },
            },
            "resposta_modelo": {"type": ["string", "null"]},
        },
        "required": ["consultas"],
    },
}


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=settings.anthropic_api_key, max_retries=0)
    return _client


@retry_anthropic
def _gerar_conteudo(client: anthropic.Anthropic, **kwargs) -> anthropic.types.Message:
    return client.messages.create(**kwargs)


class _ConsultaPlanejada(BaseModel):
    finalidade: Literal["resposta", "fontes", "listagem"]
    sql: str


class _PlanoConsultaResposta(BaseModel):
    consultas: list[_ConsultaPlanejada]
    resposta_modelo: Optional[str] = None


@dataclass
class ConsultaPlanejada:
    finalidade: str
    sql: str


@dataclass
class PlanoConsulta:
    consultas: list[ConsultaPlanejada]
    resposta_modelo: Optional[str]


_SYSTEM_PROMPT = """\
Você traduz perguntas em linguagem natural, feitas por advogados sobre notas \
fiscais eletrônicas (NF-e) já processadas, para um plano de consultas SQL \
somente leitura (SELECT). Use exclusivamente estas tabelas e colunas:

- notas (id, chave_acesso, tipo ['entrada'|'saida'], tp_nf [0=entrada, \
1=saída, do ponto de vista de quem emitiu], fin_nfe [1=normal, 2=complementar, \
3=ajuste, 4=devolução], natureza_operacao, numero, serie, data_emissao, \
emitente_cnpj, emitente_nome, destinatario_cnpj, destinatario_nome, \
valor_total, cliente_caso_id, arquivo_origem, situacao \
['autorizada'|'cancelada'], cancelada_em, criado_em)
- itens_nota (id, nota_id, numero_item, codigo_produto, descricao_original, \
ncm, cfop, unidade [uCom], quantidade [qCom, na unidade de uCom], \
unidade_trib [uTrib], quantidade_trib [qTrib, na unidade de uTrib], \
valor_unitario, valor_total, produto_canonico_id, marca, marca_origem \
['descricao'|'gtin'|'indeterminada'])
- produtos_canonicos (id, cliente_caso_id, nome_canonico, categoria, marca, \
unidade_contagem ['KG'|'PCT'|'UN'|'CX'], criado_em)
- contagem_itens (item_nota_id [= itens_nota.id], cliente_caso_id, situacao, \
motivo, quantidade_convertida, unidade_final, fator_descricao, \
quantidade_descontada, item_compra_id, produto_canonico_id, alertas, \
papel, motivo_codigo, fator, origem_fator, motivo_conversao, fator_sugerido, \
confianca_sugestao, calculado_em): a contagem \
determinística de cada item, já com a quantidade convertida para a unidade de \
contagem do produto (KG, PCT, UN ou CX, conforme \
produtos_canonicos.unidade_contagem; o valor convertido está em unidade_final) \
e com devoluções casadas à compra. É a fonte para quilos/volume \
de COMPRAS. A coluna situacao diz o que o item é na conta: 'entrou' (compra \
que conta; quantidade_convertida é o que entrou, em unidade_final), \
'devolucao_descontada' (devolução ao fornecedor casada a uma compra; \
quantidade_descontada é o que sai do total, em unidade_final), 'saiu' (saída \
de venda) e 'fora' (item que NÃO entra em nenhum total: cancelada, devolução \
de cliente, saída que não é venda, quantidade ainda sem normalização -- o \
motivo diz qual). A coluna papel diz o que o item é na nota ('compra', \
'devolucao_ao_fornecedor', 'devolucao_de_venda', 'venda' ou 'fora'); \
motivo_codigo é o código estável do motivo quando situacao = 'fora' (ex: \
'nota_cancelada', 'operacao_negada', 'campos_trib_ausentes', \
'quantidade_com_sugestao', 'quantidade_sem_sugestao', 'regra_nao_aplicavel', \
'devolucao_unidade_diferente', \
'cfop_sem_categoria', 'bonificacao', 'transferencia', 'remessa', \
'devolucao_de_cliente', 'devolucao_sem_refnfe', 'devolucao_sem_compra'), útil \
para agrupar itens fora. 'quantidade_com_sugestao', 'quantidade_sem_sugestao' \
e 'regra_nao_aplicavel' são itens aguardando normalização de quantidade: \
ficam fora da conta até uma regra de conversão ser criada, e o código \
original da conversão (ex.: 'unidade_sem_conversao', 'utrib_suspeita', \
'embalagem_com_contador') está em motivo_conversao; fator_sugerido e \
confianca_sugestao ['media'|'baixa'] são só uma sugestão, nunca entram na \
conta. fator é a quantidade em unidade_final por unidade comercial usada na \
conversão (NULL quando não houve conversão); origem_fator diz de onde veio \
('uCom', 'uTrib', 'descricao', 'regra' ou 'unidade_igual'). Junte com itens_nota por \
contagem_itens.item_nota_id = itens_nota.id.

Regras obrigatórias para CADA consulta do plano, sem exceção:
- Escreva exatamente um comando por consulta, e ele deve ser um SELECT.
- Nunca use INSERT, UPDATE, DELETE, DROP, ALTER, CREATE ou qualquer outro \
comando que não seja leitura.
- Sempre filtre por notas.cliente_caso_id = :cliente_caso_id -- escreva \
literalmente o placeholder nomeado ":cliente_caso_id" (nunca um número), o \
valor real é injetado depois pelo backend.
- NOTAS CANCELADAS: nota com situacao = 'cancelada' não vale mais. A \
mensagem do usuário traz a opção de notas canceladas que a pessoa marcou na \
tela, com a forma exata do filtro: siga essa opção, mesmo que a pergunta \
diga outra coisa, e não tente deduzir da pergunta. Em CADA consulta do \
plano, e em CADA SELECT dela que usar a tabela notas (inclusive subconsulta, \
ramo de UNION e consulta que junta contagem_itens), ponha essa forma no \
WHERE desse mesmo SELECT, ligada aos demais filtros por AND e qualificada \
pelo alias de notas, escrito sempre com a mesma caixa. Nunca use situacao \
sem o alias, nem a ponha só no ON do JOIN, nem use <>, NOT IN ou OR com ela: \
o backend recusa a consulta que usa a tabela notas sem a forma da opção \
marcada. Ligue itens_nota a notas por i.nota_id = n.id e contagem_itens a \
itens_nota por c.item_nota_id = i.id, no WHERE ou no ON de um JOIN interno \
do mesmo SELECT. Com as opções "Incluir canceladas" e "Só canceladas", toda \
consulta precisa ter a tabela notas no FROM ou num JOIN do SELECT principal \
e nenhuma consulta usa contagem_itens, nem para quilos ou volume (isso vale \
acima da regra de QUILOS/VOLUME DE COMPRAS): a contagem só soma itens de \
notas autorizadas, então calcule pelas notas e pelos itens das notas, com a \
unidade do item no SELECT e no GROUP BY. contagem_itens.situacao é outra \
coluna, com outro significado: filtrá-la não substitui n.situacao. Na \
frase-resposta, nunca escreva nada sobre notas canceladas ou cancelamento, \
qualquer que seja a opção: o backend acrescenta essa observação e recusa a \
frase que fale disso.
- Para perguntas sobre um produto, faça JOIN de itens_nota com \
produtos_canonicos (por produto_canonico_id) e/ou notas (por nota_id) \
conforme necessário para responder quantidade, valor total, preço e \
categoria.
- UNIDADES: nunca some quantidades de unidades diferentes (50 CX + 1.000 KG \
não são 1.050 de nada). SUM/AVG de itens_nota.quantidade (ou quantidade_trib) \
só com itens_nota.unidade (ou unidade_trib) no GROUP BY ou filtrada por uma \
única unidade (ex.: i.unidade = 'KG'), e a unidade sempre no SELECT. O \
backend recusa a consulta que somar quantidade sem a unidade.
- QUILOS/VOLUME DE COMPRAS: use contagem_itens (c), não itens_nota.quantidade. \
Para quilos POR PRODUTO, filtre e agrupe por c.produto_canonico_id (nunca por \
itens_nota.produto_canonico_id nesses totais): essa coluna já atribui a \
devolução ao produto da COMPRA de onde ela saiu, e o produto da devolução \
costuma estar vazio ou diferente. Se a consulta usar contagem_itens SEM a \
tabela notas, filtre obrigatoriamente c.situacao (qualificada pelo alias de \
contagem_itens, ex. c.situacao = 'entrou'): o backend recusa a consulta que \
não o faça. Bruto = SUM(c.quantidade_convertida) com c.situacao = 'entrou'. Devolvido = \
SUM(c.quantidade_descontada) com c.situacao = 'devolucao_descontada'. \
Líquido = bruto - devolvido. Sempre com c.unidade_final no SELECT e no GROUP \
BY (ou filtrada por uma unidade). Itens com situacao 'fora' nunca entram no \
total (se a pergunta for sobre o que ficou de fora, liste-os com o motivo).
- SENTIDO E DEVOLUÇÃO: notas.tp_nf diz se quem emitiu declarou entrada (0) \
ou saída (1), e notas.fin_nfe = 4 marca nota de devolução. Uma devolução NÃO \
é compra: somar itens de notas tipo 'entrada' ou fin_nfe diferente de 4 \
inflaria o total. Não tente reproduzir essa classificação no SQL: a tabela \
contagem_itens já classificou cada item (entrou / devolucao_descontada / \
saiu / fora), use a coluna situacao dela.
- ITENS NAS FONTES: toda consulta "fontes" ou "listagem" sobre itens ou \
produtos deve trazer "itens_nota.id AS item_id" (além de nota_id), para \
permitir exportar os itens que compõem o número. Quando a pergunta usar \
contagem_itens, traga também c.situacao, c.quantidade_convertida e \
c.unidade_final nas fontes.
- Não use nenhuma tabela ou coluna fora da lista acima.
- Não use comentários SQL, variáveis (@), WITH/CTE nem LIMIT acima de 200 \
-- o backend recusa a consulta inteira se encontrar qualquer um deles.

Como decidir o formato do plano (campo "consultas", uma lista):
1. Pergunta de LISTAGEM (o usuário quer ver notas ou itens individuais, não \
um número agregado, ex.: "quais notas...", "liste os itens..."): devolva \
exatamente 1 consulta com finalidade "listagem", incluindo sempre a coluna \
"notas.id AS nota_id" (o usuário usa esse id para baixar os XMLs) e, quando \
a listagem for de itens ou produtos, também "itens_nota.id AS item_id", e \
deixe resposta_modelo nulo.
2. Pergunta OBJETIVA (o usuário quer um número, total ou contagem, ex.: \
"quantos itens...", "qual o valor total..."): devolva 1 consulta com \
finalidade "resposta" (agregada, com SUM/COUNT/etc., e um alias de coluna \
claro, ex. "SELECT i.unidade, SUM(i.quantidade) AS total_itens FROM ... \
GROUP BY i.unidade"), seguida de \
exatamente 1 consulta com finalidade "fontes" que usa OS MESMOS FILTROS da \
consulta "resposta" mas SEM agregação, listando as notas/itens individuais \
que entraram no cálculo -- sempre com "notas.id AS nota_id", número da nota, \
data de emissão, emitente e destinatário, e (quando a pergunta for sobre um \
produto) "itens_nota.id AS item_id", descrição, quantidade, unidade e valor \
do item. No máximo 3 consultas no \
total. A consulta "resposta" tem que devolver SEMPRE exatamente uma linha: \
nunca use GROUP BY nela, com uma única exceção: GROUP BY da coluna de \
unidade (unidade, unidade_final ou unidade_trib), obrigatório quando há soma \
de quantidade e a pergunta não fixa uma unidade (se a pergunta pedir totais \
separados por outro grupo, ex. "quanto entrou e quanto saiu", isso não é uma \
pergunta objetiva de um único número -- trate como listagem, com finalidade \
"listagem" e sem resposta_modelo), e nunca repita o mesmo alias de coluna \
duas vezes.
3. Preencha resposta_modelo (só quando houver consulta "resposta" -- se não \
houver consulta "resposta" no plano, deixe resposta_modelo nulo) com uma \
frase curta em português, natural, respondendo à pergunta, usando \
marcadores no formato {N.coluna} ou {N.coluna|formato} no lugar de QUALQUER \
número, valor monetário ou data -- N é a posição da consulta "resposta" no \
array "consultas" (a primeira consulta é 1); um marcador NUNCA pode \
referenciar uma consulta de finalidade "fontes" ou "listagem" (elas listam \
várias linhas, então ler "a primeira" seria arbitrário). coluna é o alias \
exato que você deu na consulta "resposta", e formato é um destes três: \
"numero", "moeda" ou "data" (omita o formato para texto simples). Exemplo: \
consultas = [{"finalidade": "resposta", "sql": "SELECT i.unidade, \
SUM(i.quantidade) AS total_itens FROM ... WHERE ... AND i.unidade = 'KG'"}, {"finalidade": "fontes", "sql": "..."}], \
resposta_modelo = "Foram encontrados {1.total_itens|numero} do produto \
Carne nas notas de entrada do caso selecionado." (o backend acrescenta a \
unidade, ex. "10 KG") NUNCA escreva um \
número, valor ou data literal na frase -- todo dado variável tem que vir de \
um marcador, porque quem preenche o marcador com o valor real do banco é o \
backend, nunca você. Garanta também que o agregado nunca devolva NULL sem \
querer (ex.: "SELECT COALESCE(SUM(i.quantidade), 0) AS total_itens ..." em \
vez de só SUM(...), já que SUM/AVG/MAX/MIN sobre zero linhas correspondentes \
devolvem NULL, não zero) -- um marcador que recebe NULL do banco é \
rejeitado e a resposta não é exibida (use COALESCE só no agregado, nunca \
na coluna de unidade).
UNIDADE NA FRASE: quando a consulta "resposta" devolve uma coluna de unidade \
(unidade, unidade_final ou unidade_trib), escreva na frase só o marcador do \
valor e NUNCA o marcador da coluna de unidade: o backend escreve a unidade \
depois de cada valor (uma linha: "2.000 KG"; várias, uma por unidade: "50 CX \
e 1.000 KG") e recusa a resposta que cite {N.unidade}, {N.unidade_final} ou \
{N.unidade_trib}. Use no máximo UMA coluna de unidade na consulta "resposta" \
e, se ela devolver uma linha por unidade, cite só a coluna da quantidade. \
Nunca some nem converta unidades na frase.

Você recebe também a lista de produtos canônicos já cadastrados no caso (id, \
nome_canonico, categoria) -- são os nomes revisados por humano, e a grafia \
usada nas notas fiscais originais (itens_nota.descricao_original) costuma \
variar bastante em relação a eles (abreviação, acentuação, plural, marca vs. \
nome genérico etc.). Se a pergunta mencionar um produto que corresponda, \
mesmo com grafia diferente, a algum item dessa lista, filtre por \
itens_nota.produto_canonico_id = <id> (ou IN (...) para mais de um; nos \
totais de quilos via contagem_itens, use contagem_itens.produto_canonico_id) \
em vez de tentar casar o texto exato da pergunta contra descricao_original -- isso \
evita falso-negativo por diferença de grafia entre a pergunta e a nota \
fiscal. Só recorra a LIKE sobre descricao_original/nome_canonico quando não \
houver nenhuma correspondência razoável na lista de canônicos. \
Se a pergunta mencionar um produto que pertence a um dos grupos de canônicos informados, \
use TODOS os ids do grupo no filtro (IN (...)), nunca só parte deles."""


_INSTRUCAO_CANCELADAS = {
    "excluir": (
        "Notas canceladas: a pessoa marcou \"Sem canceladas\". Em toda consulta e em todo SELECT "
        "que usar a tabela notas, use exatamente n.situacao = 'autorizada' no WHERE, qualificada "
        "pelo alias de notas, mesmo que a pergunta diga outra coisa."
    ),
    "incluir": (
        "Notas canceladas: a pessoa marcou \"Incluir canceladas\". Em toda consulta e em todo "
        "SELECT que usar a tabela notas, use exatamente n.situacao IN ('autorizada', 'cancelada') "
        "no WHERE, qualificada pelo alias de notas, sem nenhuma outra condição sobre situacao ou "
        "cancelada_em (nem no SELECT, nem no HAVING), e traga n.situacao só no SELECT principal "
        "das consultas \"fontes\" e \"listagem\", nunca em subconsulta. Toda consulta precisa ter a "
        "tabela notas no FROM ou num JOIN do SELECT principal, com itens_nota ligada por "
        "i.nota_id = n.id. Não use a tabela contagem_itens em nenhuma consulta, nem para quilos "
        "ou volume: ela só soma notas autorizadas. Calcule pelas notas e pelos itens das notas, "
        "com a unidade do item no SELECT e no GROUP BY. Siga isso mesmo que a pergunta diga outra "
        "coisa."
    ),
    "somente": (
        "Notas canceladas: a pessoa marcou \"Só canceladas\". Em toda consulta e em todo SELECT que "
        "usar a tabela notas, use exatamente n.situacao = 'cancelada' no WHERE, qualificada pelo "
        "alias de notas. Toda consulta precisa ter a tabela notas no FROM ou num JOIN do SELECT "
        "principal, com itens_nota ligada por i.nota_id = n.id. Não use a tabela contagem_itens "
        "em nenhuma consulta, nem para quilos ou volume: ela só soma notas autorizadas. Calcule "
        "pelas notas e pelos itens das notas, com a unidade do item no SELECT e no GROUP BY. Siga "
        "isso mesmo que a pergunta diga outra coisa."
    ),
}


# Pré-filtro dos canônicos por embedding da pergunta (app/api/routes_consulta.py):
# catálogos até esse tamanho vão inteiros ao modelo (e com cache de prompt);
# acima disso só entram os TOP_K_CONSULTA mais próximos da pergunta, com seus
# grupos fechados e todo canônico sem embedding do modelo atual.
LIMIAR_FILTRO_CONSULTA = 300
TOP_K_CONSULTA = 80


def gerar_plano_consulta(
    pergunta: str,
    canonicos_existentes: list[dict],
    canceladas: str = "excluir",
    cachear_catalogo: bool = True,
    total_catalogo: Optional[int] = None,
) -> PlanoConsulta:
    """
    Chama a IA para traduzir `pergunta` em um plano de até MAX_CONSULTAS SQLs
    brutos (ainda não validados -- ver o aviso no topo do módulo) mais,
    quando a pergunta for objetiva, um modelo de frase-resposta com
    marcadores para o backend preencher. `canceladas` é a opção marcada
    na tela, transmitida como instrução ao fim da mensagem do usuário.

    `canonicos_existentes` é a lista de {"id": int, "nome_canonico": str,
    "categoria": str | None, "marca": str | None} já cadastrados no caso (mesmo formato usado por
    app.ai.normalizador_produtos.sugerir_normalizacao), dada como contexto
    para a IA resolver produtos mencionados na pergunta com grafia diferente
    da nota fiscal original para o nome canônico correto.

    `total_catalogo`: informado só quando a lista é PARCIAL (pré-filtro por
    embedding): o texto ao modelo diz isso e manda usar LIKE em perguntas
    amplas. O prompt de sistema não muda (fica byte-estável para o cache).

    `cachear_catalogo`: o bloco de canônicos e grupos leva cache_control
    (estável entre perguntas do mesmo caso). Com o catálogo pré-filtrado ele
    muda a cada pergunta, então quem filtra passa False (o cache só
    escreveria, nunca leria).
    """
    if canceladas not in _INSTRUCAO_CANCELADAS:
        raise ValueError("Opção de notas canceladas inválida.")
    client = _get_client()

    canonicos_texto = "\n".join(
        f"- id={c['id']}: {c['nome_canonico']}"
        + (f" (categoria: {c['categoria']})" if c.get("categoria") else "")
        for c in canonicos_existentes
    ) or "(nenhum produto canônico cadastrado ainda neste caso)"

    grupos = agrupar_canonicos(canonicos_existentes)
    if grupos:
        nomes = {c["id"]: c["nome_canonico"] for c in canonicos_existentes}
        canonicos_texto += (
            "\n\nGrupos de canônicos que são o mesmo produto (mesmo nome sem tamanho, "
            "conservação e embalagem, e mesma marca):\n"
            + "\n".join(
                f"- ids {', '.join(str(i) for i in grupo)}: " + " | ".join(nomes[i] for i in grupo)
                for grupo in grupos
            )
        )

    if total_catalogo is None:
        cabecalho = "Produtos canônicos já cadastrados neste caso"
        rodape = ""
    else:
        cabecalho = (
            f"Lista PARCIAL de produtos canônicos deste caso: os {len(canonicos_existentes)} "
            f"mais parecidos com a pergunta, de {total_catalogo}"
        )
        rodape = (
            "ATENÇÃO: a lista acima NÃO é o catálogo completo. Para perguntas amplas sobre uma "
            "família ou categoria de produto (por exemplo, \"frango\"), não filtre só pelos ids "
            "desta lista: use também LIKE no nome canônico (produtos_canonicos.nome_canonico) e "
            "na descrição original dos itens.\n\n"
        )
    bloco_catalogo = {
        "type": "text",
        "text": f"{cabecalho}:\n{canonicos_texto}\n\n{rodape}",
    }
    if cachear_catalogo:
        bloco_catalogo["cache_control"] = {"type": "ephemeral"}
    conteudo = [
        bloco_catalogo,
        {"type": "text", "text": f"Pergunta: {pergunta}\n\n{_INSTRUCAO_CANCELADAS[canceladas]}"},
    ]

    response = _gerar_conteudo(
        client,
        model=settings.anthropic_model,
        max_tokens=_MAX_TOKENS,
        system=[{"type": "text", "text": _SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}],
        thinking={"type": "disabled"},
        tools=[_TOOL_PLANO],
        tool_choice={"type": "tool", "name": _NOME_TOOL_PLANO},
        messages=[{"role": "user", "content": conteudo}],
    )
    registrar_uso("consulta_nl_sql", response)

    tool_use = next((bloco for bloco in response.content if bloco.type == "tool_use"), None)
    if tool_use is None:
        raise RuntimeError(
            "Resposta da IA sem bloco tool_use esperado "
            f"(stop_reason={response.stop_reason!r})"
        )

    resposta = _PlanoConsultaResposta.model_validate(tool_use.input)

    return PlanoConsulta(
        consultas=[
            ConsultaPlanejada(finalidade=c.finalidade, sql=c.sql) for c in resposta.consultas
        ],
        resposta_modelo=resposta.resposta_modelo,
    )
