"""
Validação de segurança do SQL gerado por IA (app/ai/consulta_nl_sql.py) antes
de qualquer execução no banco -- ver RNF-003 em docs/visao-geral/instrucoes-do-projeto.md
e docs/seguranca/seguranca.md. Pura e testável sem IA/banco: só string in,
string (ou exceção) out.

A análise estrutural usa um parser SQL de verdade (sqlglot, dialeto MySQL),
não regex: a versão anterior só enxergava a tabela logo depois de FROM/JOIN,
e `FROM notas, usuarios` (join por vírgula) passava direto pela whitelist.
O SQL devolvido continua sendo a string original (sem re-emitir pelo
sqlglot), para o texto auditado em logs_auditoria ser exatamente o que rodou.

A política de canceladas exige a forma escolhida no WHERE de cada SELECT
que lê notas. Com incluir/somente, a leitura sem notas só passa quando vem
da contagem no SELECT raiz, com os itens ligados a ela, ou só do catálogo.
CTE, LATERAL, JSON_TABLE, JOIN com USING/NATURAL e fontes que diferem
só na caixa são recusados.
A observação na resposta exige ainda a prova das ligações item-nota e
contagem-item em cada escopo, e a análise de LIMIT/OFFSET sobre a situação.

Esta validação é a primeira camada. A segunda é a conexão da consulta, que
usa um usuário MySQL só com SELECT nas quatro tabelas permitidas
(app/core/database.py::SessionConsulta, quando DATABASE_URL_CONSULTA está
configurada).

Limitação conhecida e aceita: a checagem de :cliente_caso_id é de presença,
não de semântica -- `... WHERE situacao = 'autorizada' OR cliente_caso_id =
:cliente_caso_id` passa e devolve dados de outros casos. Isso é coerente com
a decisão deliberada de não haver isolamento por caso entre usuários (ver
CLAUDE.md); o parâmetro existe para escopo de pergunta, não de acesso.
"""


import re
from typing import Iterator, Literal

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError
from sqlglot.tokens import TokenType

TABELAS_PERMITIDAS = {"notas", "itens_nota", "produtos_canonicos", "contagem_itens"}

PALAVRAS_PROIBIDAS = [
    "INSERT",
    "UPDATE",
    "DELETE",
    "DROP",
    "ALTER",
    "CREATE",
    "TRUNCATE",
    "REPLACE",
    "GRANT",
    "REVOKE",
    "ATTACH",
    "EXEC",
    "EXECUTE",
    "CALL",
    "MERGE",
    "OUTFILE",
    "LOAD_FILE",
    "INFORMATION_SCHEMA",
    "PRAGMA",
    "INTO",
    "DUMPFILE",
    "HANDLER",
    "LOCK",
]

_REGEX_PALAVRA_PROIBIDA = re.compile(
    r"\b(" + "|".join(PALAVRAS_PROIBIDAS) + r")\b", re.IGNORECASE
)

# Funções que vazam informação do servidor ou servem para DoS/canal lateral
# (SLEEP/BENCHMARK). Checadas duas vezes: por regex no texto (com os
# literais mascarados) e pelo nome de cada função na árvore, que pega também
# a grafia entre crases (`sleep`(600)), invisível para a regex. O sqlglot
# normaliza algumas para nós próprios (DATABASE() vira CurrentSchema,
# VERSION() vira CurrentVersion), cobertos em _NOS_PROIBIDOS. Nenhuma dessas
# checagens é o controle de DoS de verdade: esse é o max_execution_time da
# conexão de consulta (app/core/database.py).
FUNCOES_PROIBIDAS = [
    "SLEEP",
    "BENCHMARK",
    "LOAD_FILE",
    "GET_LOCK",
    "RELEASE_LOCK",
    "IS_FREE_LOCK",
    "USER",
    "CURRENT_USER",
    "SESSION_USER",
    "SYSTEM_USER",
    "DATABASE",
    "SCHEMA",
    "VERSION",
    "CONNECTION_ID",
    # Esperas de replicação: podem segurar a conexão por tempo arbitrário.
    "WAIT_FOR_EXECUTED_GTID_SET",
    "WAIT_UNTIL_SQL_THREAD_AFTER_GTIDS",
    "SOURCE_POS_WAIT",
    "MASTER_POS_WAIT",
]
_REGEX_FUNCAO_PROIBIDA = re.compile(
    r"\b(" + "|".join(FUNCOES_PROIBIDAS) + r")\s*\(", re.IGNORECASE
)
_NOS_PROIBIDOS = (exp.CurrentUser, exp.CurrentSchema, exp.CurrentVersion, exp.SessionParameter)

_TOKENS_LITERAL = {
    TokenType.STRING,
    TokenType.NATIONAL_STRING,
    TokenType.RAW_STRING,
    TokenType.BIT_STRING,
    TokenType.HEX_STRING,
    TokenType.BYTE_STRING,
    TokenType.UNICODE_STRING,
    TokenType.HEREDOC_STRING,
}

LIMIT_PADRAO = 200

EscolhaCanceladas = Literal["excluir", "incluir", "somente"]
ESCOLHAS_CANCELADAS = ("excluir", "incluir", "somente")
ROTULO_ESCOLHA_CANCELADAS = {"excluir": "Sem canceladas", "incluir": "Incluir canceladas", "somente": "Só canceladas"}
_VALORES_DA_ESCOLHA = {
    "excluir": frozenset({"autorizada"}),
    "incluir": frozenset({"autorizada", "cancelada"}),
    "somente": frozenset({"cancelada"}),
}
_FORMA_DA_ESCOLHA = {
    "excluir": "n.situacao = 'autorizada'",
    "incluir": "n.situacao IN ('autorizada', 'cancelada')",
    "somente": "n.situacao = 'cancelada'",
}
MOTIVOS_SEM_PROVA = (
    "consulta_composta",
    "sem_notas",
    "calculo_separado",
    "itens_sem_nota",
    "contagem_sem_nota",
    "limite_sobre_situacao",
    "erro",
)
_JOINS_INTERNOS = ("", "INNER", "CROSS", "STRAIGHT_JOIN")
_COLUNAS_DE_SITUACAO = ("situacao", "cancelada_em")


class SqlInseguro(ValueError):
    """Levantada quando o SQL gerado pela IA reprova na validação de segurança."""


def _mascarar_literais(sql: str) -> str:
    """
    Troca o conteúdo de cada literal de texto por espaços, mantendo as
    posições. As checagens por texto (comentário, `@`, palavras e funções
    proibidas, placeholder) rodam sobre esta versão: sem isso, uma busca
    legítima como `LIKE '%#80%'` (lixa nº 80) era recusada como comentário, e
    um `':cliente_caso_id'` entre aspas contaria como filtro. O tokenizer do
    sqlglot trata o escape com barra invertida igual ao MySQL (sql_mode sem
    NO_BACKSLASH_ESCAPES).
    """
    try:
        tokens = sqlglot.tokenize(sql, read="mysql")
    except SqlglotError as exc:
        raise SqlInseguro("SQL não reconhecido pelo validador.") from exc
    caracteres = list(sql)
    for token in tokens:
        if token.token_type in _TOKENS_LITERAL:
            for posicao in range(token.start, token.end + 1):
                caracteres[posicao] = " "
    return "".join(caracteres)


def _menciona_situacao(arvore: exp.Expression, tabela_alvo: str) -> bool:
    """True se a árvore tem uma coluna `situacao` qualificada por um alias (ou
    pelo nome) da tabela `tabela_alvo`."""
    qualificadores = {
        (tabela.alias_or_name or "").lower()
        for tabela in arvore.find_all(exp.Table)
        if tabela.name.lower() == tabela_alvo
    }
    return any(
        coluna.name.lower() == "situacao" and coluna.table.lower() in qualificadores
        for coluna in arvore.find_all(exp.Column)
    )


def _menciona_situacao_da_contagem(arvore: exp.Expression) -> bool:
    """Consulta que usa contagem_itens SEM notas: a `situacao` da contagem
    (entrou/devolucao_descontada/saiu/fora) é o que separa o que conta do que
    não conta. Sem notas na consulta, só contagem_itens tem essa coluna entre
    as tabelas permitidas, então a coluna sem qualificador também vale; o que
    não vale é só citar a palavra (ex.: dentro de um alias ou de outra tabela)."""
    if _menciona_situacao(arvore, "contagem_itens"):
        return True
    return any(
        coluna.name.lower() == "situacao" and not coluna.table
        for coluna in arvore.find_all(exp.Column)
    )


def _termos_and(no: exp.Expression | None) -> Iterator[exp.Expression]:
    """Termos obrigatórios do WHERE/ON, sem entrar em OR, NOT ou subconsulta."""
    if isinstance(no, exp.Paren):
        yield from _termos_and(no.this)
    elif isinstance(no, exp.And):
        yield from _termos_and(no.left)
        yield from _termos_and(no.right)
    elif no is not None:
        yield no


def _filhos_no_escopo(no: exp.Expression) -> Iterator[exp.Expression]:
    for filho in no.iter_expressions():
        if not isinstance(filho, exp.Select):
            yield filho
            yield from _filhos_no_escopo(filho)


def _tabelas_do_escopo(select: exp.Select) -> list[exp.Table]:
    return [no for no in _filhos_no_escopo(select) if isinstance(no, exp.Table) and no.name]


def _referencia(no: exp.Expression) -> tuple[str, str] | None:
    if isinstance(no, exp.Column) and not no.db and not no.catalog:
        return no.table, no.name.lower()
    return None


def _nomes_de_fonte(arvore: exp.Expression) -> set[str]:
    return {
        tabela.alias_or_name for tabela in arvore.find_all(exp.Table) if tabela.alias_or_name
    } | {alias.name for alias in arvore.find_all(exp.TableAlias) if alias.name}


def _ocorrencias_de_notas(
    arvore: exp.Expression,
) -> list[tuple[exp.Select, str, frozenset[str] | None, set[int]]]:
    ocorrencias = []
    for select in arvore.find_all(exp.Select):
        tabelas = _tabelas_do_escopo(select)
        notas = [t for t in tabelas if t.name.lower() == "notas"]
        origem = select.args.get("from_")
        fontes = ([origem.this] if origem is not None else []) + [
            join.this for join in select.args.get("joins", [])
        ]
        sem_qualificador = (
            len(notas) == 1
            and not any(t.name.lower() == "contagem_itens" for t in tabelas)
            and all(isinstance(fonte, exp.Table) for fonte in fontes)
        )
        onde = select.args.get("where")
        termos = list(_termos_and(onde.this if onde is not None else None))
        for tabela in notas:
            q = tabela.alias_or_name
            alvos = {(q, "situacao")}
            if sem_qualificador:
                alvos.add(("", "situacao"))
            valores = None
            ids_de_politica = set()
            for termo in termos:
                coluna = None
                literais = []
                if isinstance(termo, exp.EQ):
                    for lado, valor in ((termo.left, termo.right), (termo.right, termo.left)):
                        if _referencia(lado) in alvos and isinstance(valor, exp.Literal) and valor.is_string:
                            coluna, literais = lado, [valor]
                            break
                elif (
                    isinstance(termo, exp.In)
                    and _referencia(termo.this) in alvos
                    and not any(termo.args.get(arg) for arg in ("query", "unnest", "field"))
                    and termo.expressions
                    and all(isinstance(v, exp.Literal) and v.is_string for v in termo.expressions)
                ):
                    coluna, literais = termo.this, termo.expressions
                encontrados = frozenset(v.this.lower() for v in literais)
                if coluna is not None and encontrados <= _VALORES_DA_ESCOLHA["incluir"]:
                    valores = encontrados if valores is None else valores & encontrados
                    ids_de_politica.add(id(coluna))
            ocorrencias.append((select, q, valores, ids_de_politica))
    return ocorrencias


def _outra_restricao(
    select: exp.Select, q: str, ids_de_politica: set[int], raiz: exp.Select | None
) -> bool:
    def colunas(no: exp.Expression | None) -> Iterator[exp.Column]:
        if no is None:
            return
        if isinstance(no, exp.Select) and no is not select:
            if any(t.alias_or_name == q for t in _tabelas_do_escopo(no)) or any(
                isinstance(fonte, (exp.Subquery, exp.Lateral)) and fonte.alias == q
                for fonte in _filhos_no_escopo(no)
            ):
                # Sem qualificador, a coluna ainda pode resolver na nota externa.
                yield from (
                    coluna for coluna in no.find_all(exp.Column)
                    if not coluna.table and coluna.name.lower() in _COLUNAS_DE_SITUACAO
                )
                return
        if isinstance(no, exp.Column):
            yield no
        for filho in no.iter_expressions():
            yield from colunas(filho)

    def alvo(coluna: exp.Column) -> bool:
        return (
            coluna.name.lower() in _COLUNAS_DE_SITUACAO
            and coluna.table.lower() in (q.lower(), "")
            and id(coluna) not in ids_de_politica
        )

    filtros = [select.args.get("where"), select.args.get("having")]
    filtros.extend(join.args.get("on") for join in select.args.get("joins", []))
    if any(alvo(coluna) for filtro in filtros for coluna in colunas(filtro)):
        return True
    aliases_de_situacao = set()
    for expressao in select.expressions:
        if select is not raiz and expressao.is_star:
            return True
        contem_alvo = any(alvo(coluna) for coluna in colunas(expressao))
        if contem_alvo and expressao.alias:
            aliases_de_situacao.add(expressao.alias.lower())
        simples = isinstance(expressao, exp.Column) or (
            isinstance(expressao, exp.Alias) and isinstance(expressao.this, exp.Column)
        )
        if contem_alvo and not (select is raiz and simples):
            return True
    return any(
        not coluna.table and coluna.name.lower() in aliases_de_situacao
        for coluna in colunas(select.args.get("having"))
    )


def _notas_no_select_externo(arvore: exp.Expression) -> bool:
    return isinstance(arvore, exp.Select) and any(
        t.name.lower() == "notas" for t in _tabelas_do_escopo(arvore)
    )


def _pares_de_ligacao(select: exp.Select) -> set[frozenset[tuple[str, str]]]:
    onde = select.args.get("where")
    termos = list(_termos_and(onde.this if onde is not None else None))
    for join in select.args.get("joins", []):
        if (
            not join.args.get("side")
            and not join.args.get("method")
            and (join.args.get("kind") or "").upper() in _JOINS_INTERNOS
        ):
            termos.extend(_termos_and(join.args.get("on")))
    pares = set()
    for termo in termos:
        if isinstance(termo, exp.EQ):
            esquerda, direita = _referencia(termo.left), _referencia(termo.right)
            if esquerda and direita and esquerda[0] and direita[0]:
                pares.add(frozenset({esquerda, direita}))
    return pares


def _consulta_da_contagem(arvore: exp.Expression) -> bool:
    if not isinstance(arvore, exp.Select) or not any(
        t.name.lower() == "contagem_itens" for t in _tabelas_do_escopo(arvore)
    ):
        return False
    for select in arvore.find_all(exp.Select):
        tabelas = _tabelas_do_escopo(select)
        contagem = {t.alias_or_name for t in tabelas if t.name.lower() == "contagem_itens"}
        itens = {t.alias_or_name for t in tabelas if t.name.lower() == "itens_nota"}
        pares = _pares_de_ligacao(select)
        if not all(
            any(frozenset({(qc, "item_nota_id"), (qi, "id")}) in pares for qc in contagem)
            for qi in itens
        ):
            return False
    return True


def _ligacoes_do_escopo(select: exp.Select) -> tuple[bool, bool, bool]:
    tabelas = _tabelas_do_escopo(select)
    notas = {t.alias_or_name for t in tabelas if t.name.lower() == "notas"}
    itens = {t.alias_or_name for t in tabelas if t.name.lower() == "itens_nota"}
    contagem = {t.alias_or_name for t in tabelas if t.name.lower() == "contagem_itens"}
    pares = _pares_de_ligacao(select)
    ligados = {
        qi for qi in itens
        if any(frozenset({(qi, "nota_id"), (qn, "id")}) in pares for qn in notas)
    }
    return (
        itens == ligados,
        all(
            any(frozenset({(qc, "item_nota_id"), (qi, "id")}) in pares for qi in ligados)
            for qc in contagem
        ),
        bool(contagem),
    )


def _limite_sobre_situacao(select: exp.Select, raiz: exp.Select) -> bool:
    limite = select.args.get("limit")
    if limite is None:
        return False

    def inteiro(no: exp.Expression | None) -> bool:
        return isinstance(no, exp.Literal) and not no.is_string and no.is_int

    offset = select.args.get("offset")
    if (
        select is raiz and inteiro(limite.expression) and int(limite.expression.this) >= LIMIT_PADRAO
        and (offset is None or (inteiro(offset.expression) and int(offset.expression.this) == 0))
    ):
        return False

    def cita_situacao(no: exp.Expression) -> bool:
        return any(c.name.lower() in _COLUNAS_DE_SITUACAO for c in no.find_all(exp.Column))

    aliases = {e.alias.lower() for e in select.expressions if e.alias and cita_situacao(e)}
    grupo, ordem = select.args.get("group"), select.args.get("order")
    expressoes = list(grupo.expressions) if grupo is not None else []
    if ordem is not None:
        expressoes.extend(ordenado.this for ordenado in ordem.expressions)
    tem_asterisco = any(e.is_star for e in select.expressions)
    for expressao in expressoes:
        if inteiro(expressao):
            k = int(expressao.this)
            # O ordinal pode apontar para situação dentro das colunas expandidas por *.
            if k >= 1 and (tem_asterisco or (
                k <= len(select.expressions) and cita_situacao(select.expressions[k - 1])
            )):
                return True
        if cita_situacao(expressao) or any(
            not c.table and c.name.lower() in aliases for c in expressao.find_all(exp.Column)
        ):
            return True
    return False


def motivo_sem_prova_da_situacao(sql: str) -> str | None:
    """Prova adicional da observação, sobre SQL já validado: ligações e LIMIT."""
    try:
        raiz = sqlglot.parse_one(sql, read="mysql")
        if not isinstance(raiz, exp.Select):
            return "consulta_composta"
        if not _notas_no_select_externo(raiz):
            return "sem_notas"
        externos = [*raiz.expressions, raiz.args.get("having"), raiz.args.get("order")]
        if any(no is not None and any(True for _ in no.find_all(exp.Select)) for no in externos):
            return "calculo_separado"
        selects = list(raiz.find_all(exp.Select))
        ligacoes = [_ligacoes_do_escopo(s) for s in selects]
        if not all(itens for itens, _, _ in ligacoes):
            return "itens_sem_nota"
        if not all(contagem for _, contagem, _ in ligacoes):
            return "contagem_sem_nota"
        if any(_limite_sobre_situacao(s, raiz) for s in selects):
            return "limite_sobre_situacao"
        return None
    except Exception:
        return "erro"


def situacao_das_notas_provada(sql: str) -> bool:
    return motivo_sem_prova_da_situacao(sql) is None


def contagem_sem_notas(sql: str) -> bool:
    """Contagem sem ligação à nota no próprio SELECT, inclusive em subconsultas."""
    try:
        arvore = sqlglot.parse_one(sql, read="mysql")
        return any(tem and not ligada for _, ligada, tem in map(_ligacoes_do_escopo, arvore.find_all(exp.Select)))
    except Exception:
        return False


def le_so_catalogo(sql: str) -> bool:
    try:
        arvore = sqlglot.parse_one(sql, read="mysql")
        return {t.name.lower() for t in arvore.find_all(exp.Table)} == {"produtos_canonicos"}
    except Exception:
        return False


def validar_e_finalizar_sql(sql: str, canceladas: EscolhaCanceladas | None = None) -> str:
    """
    Valida `sql` contra a whitelist de tabelas/colunas e a política de
    somente-leitura, e devolve a versão final (com LIMIT garantido) pronta
    para execução. Levanta SqlInseguro (fail-closed) em qualquer reprovação.
    """
    if canceladas is not None and canceladas not in ESCOLHAS_CANCELADAS:
        raise SqlInseguro("Opção de notas canceladas inválida.")
    sql_limpo = sql.strip().rstrip(";").strip()

    if not sql_limpo:
        raise SqlInseguro("SQL vazio.")

    # Todas as checagens por texto olham a versão com literais mascarados;
    # o parse e a string devolvida continuam sendo a original.
    texto = _mascarar_literais(sql_limpo)

    if ";" in texto:
        raise SqlInseguro("Apenas um único comando SQL é permitido.")

    if not re.match(r"^SELECT\b", texto, re.IGNORECASE):
        raise SqlInseguro("Apenas comandos SELECT são permitidos.")

    match_proibida = _REGEX_PALAVRA_PROIBIDA.search(texto)
    if match_proibida:
        raise SqlInseguro(f"Palavra-chave não permitida: {match_proibida.group(1)}")

    # Comentário não tem uso legítimo aqui e já serviu de bypass: o
    # placeholder dentro de `-- :cliente_caso_id` passava na checagem de
    # presença e ainda comentava o LIMIT acrescentado em seguida.
    if "--" in texto or "#" in texto or "/*" in texto:
        raise SqlInseguro("Comentários não são permitidos no SQL.")

    # `@` cobre variáveis de sessão/sistema (@@version, @@datadir) e
    # variáveis de usuário (@x := ...).
    if "@" in texto:
        raise SqlInseguro("Variáveis (@) não são permitidas no SQL.")

    match_funcao = _REGEX_FUNCAO_PROIBIDA.search(texto)
    if match_funcao:
        raise SqlInseguro(f"Função não permitida: {match_funcao.group(1).upper()}")

    try:
        arvores = sqlglot.parse(sql_limpo, read="mysql")
    except SqlglotError as exc:
        raise SqlInseguro("SQL não reconhecido pelo validador.") from exc

    if len(arvores) != 1 or arvores[0] is None:
        raise SqlInseguro("Apenas um único comando SQL é permitido.")
    arvore = arvores[0]
    if not isinstance(arvore, (exp.Select, exp.Union)):
        raise SqlInseguro("Apenas comandos SELECT são permitidos.")

    if any(True for _ in arvore.find_all(*_NOS_PROIBIDOS)):
        raise SqlInseguro("Função ou variável de sistema não permitida.")

    if any(True for _ in arvore.find_all(exp.CTE, exp.With)):
        raise SqlInseguro("CTE (WITH) não é permitida em nenhuma posição do SQL.")
    if any(True for _ in arvore.find_all(exp.Lateral)):
        raise SqlInseguro("Subconsulta LATERAL não é permitida em nenhuma posição do SQL.")
    if any(True for _ in arvore.find_all(exp.JSONTable)):
        raise SqlInseguro("JSON_TABLE não é permitida em nenhuma posição do SQL.")
    if any(
        join.args.get("using") or (join.args.get("method") or "").upper() == "NATURAL"
        for join in arvore.find_all(exp.Join)
    ):
        raise SqlInseguro("JOIN com USING ou NATURAL não é permitido em nenhuma posição do SQL.")

    for funcao in arvore.find_all(exp.Anonymous):
        if funcao.name.upper() in FUNCOES_PROIBIDAS:
            raise SqlInseguro(f"Função não permitida: {funcao.name.upper()}")

    # FOR SHARE / FOR UPDATE: leitura com trava, sem uso numa consulta de
    # relatório (FOR UPDATE já cai em UPDATE acima; FOR SHARE, não).
    if any(select.args.get("locks") for select in arvore.find_all(exp.Select)):
        raise SqlInseguro("Leitura com trava (FOR SHARE/FOR UPDATE) não é permitida.")

    # Toda tabela da árvore -- FROM, JOIN, join por vírgula, subquery,
    # UNION -- precisa estar na whitelist. CTE, inclusive dentro de um
    # SELECT, já foi recusada pela árvore acima.
    tabelas: set[str] = set()
    for tabela in arvore.find_all(exp.Table):
        if tabela.args.get("db") or tabela.args.get("catalog"):
            raise SqlInseguro(
                f"Tabela com schema qualificado não é permitida: {tabela.sql(dialect='mysql')}"
            )
        nome = tabela.name.lower()
        if nome:
            tabelas.add(nome)
    if not tabelas:
        raise SqlInseguro("A consulta precisa ler de pelo menos uma tabela permitida.")
    tabelas_fora_da_whitelist = tabelas - TABELAS_PERMITIDAS
    if tabelas_fora_da_whitelist:
        raise SqlInseguro(
            f"Tabela(s) não permitida(s): {', '.join(sorted(tabelas_fora_da_whitelist))}"
        )

    # A forma da opção é obrigatória no WHERE de cada SELECT que lê notas.
    # Contagem e catálogo têm a exceção explícita de leitura sem notas;
    # a observação exige ainda as ligações e a conferência do LIMIT.
    try:
        nomes_por_caixa: dict[str, set[str]] = {}
        for nome in _nomes_de_fonte(arvore):
            nomes_por_caixa.setdefault(nome.lower(), set()).add(nome)
        colisoes = {nome for grupo in nomes_por_caixa.values() if len(grupo) > 1 for nome in grupo}
        if colisoes:
            raise SqlInseguro(
                "A consulta usa nomes de tabela ou alias que diferem só em maiúsculas e minúsculas "
                f"({', '.join(sorted(colisoes))}) -- use um nome único para cada fonte."
            )
        if ":cliente_caso_id" not in texto:
            raise SqlInseguro(
                "A consulta precisa filtrar por :cliente_caso_id para não vazar dados de outro caso."
            )

        if (
            canceladas in ("incluir", "somente")
            and not _notas_no_select_externo(arvore)
            and not _consulta_da_contagem(arvore)
            and tabelas != {"produtos_canonicos"}
        ):
            raise SqlInseguro(
                f'Com a opção "{ROTULO_ESCOLHA_CANCELADAS[canceladas]}" marcada, toda consulta precisa ler '
                "a tabela notas no FROM ou num JOIN do SELECT principal, com "
                f"{_FORMA_DA_ESCOLHA[canceladas]} no WHERE -- junte itens_nota por i.nota_id = n.id."
            )
        if "notas" in tabelas:
            ocorrencias = _ocorrencias_de_notas(arvore)
            total_notas = sum(t.name.lower() == "notas" for t in arvore.find_all(exp.Table))
            ids_de_politica = set().union(*(ids for _, _, _, ids in ocorrencias))
            raiz = arvore if isinstance(arvore, exp.Select) else None
            confere = len(ocorrencias) == total_notas and all(
                valores
                and (canceladas is None or valores == _VALORES_DA_ESCOLHA[canceladas])
                and (canceladas != "incluir" or not _outra_restricao(select, q, ids_de_politica, raiz))
                for select, q, valores, _ in ocorrencias
            )
            if not confere:
                if canceladas is None:
                    mensagem = (
                        "A consulta usa a tabela notas sem declarar a situação da nota no WHERE de cada SELECT -- "
                        "use, qualificada pelo alias de notas e ligada aos demais filtros por AND, uma destas formas: "
                        "n.situacao = 'autorizada' (exclui canceladas), "
                        "n.situacao IN ('autorizada', 'cancelada') (inclui canceladas) ou "
                        "n.situacao = 'cancelada' (só canceladas)."
                    )
                else:
                    mensagem = (
                        "A consulta usa a tabela notas sem a forma da opção marcada "
                        f"({ROTULO_ESCOLHA_CANCELADAS[canceladas]}) no WHERE de cada SELECT -- "
                        "use, qualificada pelo alias de notas e ligada aos demais filtros por AND: "
                        f"{_FORMA_DA_ESCOLHA[canceladas]}"
                    )
                    if canceladas == "incluir":
                        mensagem += (
                            ", sem outra condição sobre a situação ou cancelada_em dessa nota, "
                            "nem no SELECT de subconsulta ou tabela derivada, nem no HAVING"
                        )
                    mensagem += "."
                raise SqlInseguro(mensagem)
    except SqlInseguro:
        raise
    except Exception as exc:
        raise SqlInseguro("Não foi possível conferir a situação das notas neste SQL.") from exc

    # Sem notas na consulta, o filtro de cancelada vem de contagem_itens
    # (a nota cancelada vira 'fora' no cálculo): exigir a situacao da contagem
    # evita somar, por exemplo, 'fora' e devoluções junto com o que entrou.
    if "contagem_itens" in tabelas and "notas" not in tabelas:
        if not _menciona_situacao_da_contagem(arvore):
            raise SqlInseguro(
                "A consulta usa contagem_itens sem a tabela notas, mas não filtra "
                "pela situacao da contagem (ex.: c.situacao = 'entrou') -- declare "
                "explicitamente quais situações entram na conta."
            )

    # Só o LIMIT do comando externo conta: um LIMIT dentro de subquery não
    # limita o que volta para a API.
    limite = arvore.args.get("limit")
    if limite is None:
        return f"{sql_limpo} LIMIT {LIMIT_PADRAO}"

    valor = limite.expression
    # is_int também recusa 2.5 e 1e3, que antes estouravam ValueError no
    # int() abaixo, viravam 500 e escapavam do registro de auditoria.
    if not isinstance(valor, exp.Literal) or valor.is_string or not valor.is_int:
        raise SqlInseguro("O LIMIT precisa ser um número inteiro literal.")
    if int(valor.this) > LIMIT_PADRAO:
        raise SqlInseguro(f"O LIMIT não pode passar de {LIMIT_PADRAO} linhas.")

    return sql_limpo
