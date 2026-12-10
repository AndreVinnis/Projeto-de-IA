"""
Regras semânticas do SQL gerado pela IA no NL->SQL, separadas de
app/core/sql_seguranca.py (que cuida de segurança: somente leitura, whitelist,
escopo). Aqui o assunto é correção do número: nunca somar quantidades de
unidades diferentes (o erro B1 da auditoria de contagem: 50 CX + 1.000 KG
virava "1.050").

Regra: SUM/AVG sobre `quantidade`, `quantidade_convertida`, `quantidade_trib`
ou `quantidade_descontada` só passa quando a coluna de unidade correspondente
(`unidade`, `unidade_final`, `unidade_trib`, `unidade_final`) está no GROUP BY
do mesmo SELECT, ou é fixada por igualdade num filtro do WHERE (`unidade =
'KG'`). O escopo é por SELECT: cada subconsulta é analisada com o próprio
GROUP BY/WHERE. Pura, sem IA nem banco: string in, exceção ou None out.
É um filtro de erro da IA, não uma fronteira de segurança. As análises de
ids de canônicos e unidade fixada leem só a cadeia AND do WHERE externo,
para avisos determinísticos, sem reescrever o SQL.
"""

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

# coluna de quantidade -> coluna de unidade que a acompanha
COLUNAS_UNIDADE = {
    "quantidade": "unidade",
    "quantidade_convertida": "unidade_final",
    "quantidade_trib": "unidade_trib",
    "quantidade_descontada": "unidade_final",
}

_AGREGADOS = (exp.Sum, exp.Avg)


class RegraConsultaViolada(ValueError):
    """Levantada quando o SQL gerado viola uma regra semântica da consulta."""


def _filhos_no_escopo(no: exp.Expression):
    """Descendentes de `no` sem entrar em SELECTs aninhados (cada SELECT é
    analisado no próprio escopo)."""
    pilha = list(no.iter_expressions())
    while pilha:
        atual = pilha.pop()
        if isinstance(atual, exp.Select):
            continue
        yield atual
        pilha.extend(atual.iter_expressions())


def _tabelas_do_escopo(select: exp.Select) -> dict[str, str]:
    """alias (ou nome) em minúsculas -> nome real da tabela, só deste SELECT."""
    mapa: dict[str, str] = {}
    for no in _filhos_no_escopo(select):
        if isinstance(no, exp.Table) and no.name:
            mapa[(no.alias_or_name or "").lower()] = no.name.lower()
    return mapa


def _resolver_agrupamento(expressao: exp.Expression, select: exp.Select) -> exp.Expression:
    """GROUP BY pode citar posição (`GROUP BY 2`) ou alias de coluna do
    SELECT; devolve a expressão real."""
    if isinstance(expressao, exp.Literal) and not expressao.is_string and expressao.is_int:
        posicao = int(expressao.this) - 1
        if 0 <= posicao < len(select.expressions):
            expressao = select.expressions[posicao]
    elif isinstance(expressao, exp.Column) and not expressao.table:
        for item in select.expressions:
            if isinstance(item, exp.Alias) and item.alias.lower() == expressao.name.lower():
                expressao = item
                break
    return expressao.this if isinstance(expressao, exp.Alias) else expressao


def _conjuntos(condicao: exp.Expression | None):
    """Achata uma cadeia de AND em termos; OR não é achatado (um OR não fixa a
    unidade: `unidade = 'KG' OR 1 = 1`)."""
    if condicao is None:
        return
    pilha = [condicao]
    while pilha:
        atual = pilha.pop()
        if isinstance(atual, exp.Paren):
            pilha.append(atual.this)
        elif isinstance(atual, exp.And):
            pilha.extend([atual.left, atual.right])
        else:
            yield atual


def _mesmo_qualificador(a: exp.Column, b: exp.Column) -> bool:
    return not a.table or not b.table or a.table.lower() == b.table.lower()


def _unidades_fixadas(select: exp.Select) -> list[exp.Column]:
    """Colunas fixadas por `coluna = literal/placeholder` no WHERE do SELECT."""
    onde = select.args.get("where")
    fixadas: list[exp.Column] = []
    for termo in _conjuntos(onde.this if onde is not None else None):
        if not isinstance(termo, exp.EQ):
            continue
        for coluna, valor in ((termo.left, termo.right), (termo.right, termo.left)):
            if isinstance(coluna, exp.Column) and isinstance(valor, (exp.Literal, exp.Placeholder)):
                fixadas.append(coluna)
    return fixadas


def _unidades_agrupadas(select: exp.Select) -> list[exp.Column]:
    grupo = select.args.get("group")
    if grupo is None:
        return []
    resolvidas = (_resolver_agrupamento(e, select) for e in grupo.expressions)
    return [e for e in resolvidas if isinstance(e, exp.Column)]


def validar_regras_contagem(sql: str) -> None:
    """
    Levanta RegraConsultaViolada quando algum SELECT (inclusive subconsulta)
    soma/tira média de uma coluna de quantidade sem a unidade correspondente
    no GROUP BY ou fixada por igualdade no WHERE.
    """
    try:
        arvore = sqlglot.parse_one(sql, read="mysql")
    except SqlglotError as exc:
        raise RegraConsultaViolada("SQL não reconhecido pelo validador de regras.") from exc

    for select in arvore.find_all(exp.Select):
        agregados = [no for no in _filhos_no_escopo(select) if isinstance(no, _AGREGADOS)]
        if not agregados:
            continue
        tabelas = _tabelas_do_escopo(select)
        agrupadas = _unidades_agrupadas(select)
        fixadas = _unidades_fixadas(select)

        for agregado in agregados:
            for coluna in agregado.find_all(exp.Column):
                nome = coluna.name.lower()
                unidade = COLUNAS_UNIDADE.get(nome)
                if unidade is None:
                    continue
                # Só as colunas das tabelas de quantidade (ou de origem
                # desconhecida, como derivada) entram na regra: uma coluna com
                # esse nome em tabela não prevista não é o nosso caso.
                real = tabelas.get(coluna.table.lower()) if coluna.table else None
                if real is not None and real not in ("itens_nota", "contagem_itens"):
                    continue
                if any(
                    c.name.lower() == unidade and _mesmo_qualificador(c, coluna)
                    for c in (*agrupadas, *fixadas)
                ):
                    continue
                raise RegraConsultaViolada(
                    f"{agregado.key.upper()} sobre '{nome}' sem a unidade: inclua "
                    f"'{unidade}' no GROUP BY (e no SELECT) ou filtre por uma "
                    f"única unidade no WHERE. Quantidades de unidades diferentes "
                    f"não podem ser somadas."
                )


def _select_externo(sql: str) -> exp.Select | None:
    try:
        arvore = sqlglot.parse_one(sql, read="mysql")
    except SqlglotError:
        return None
    return arvore if isinstance(arvore, exp.Select) else None


def ids_de_canonico_filtrados(sql: str) -> frozenset[int] | None:
    """Interseção dos filtros literais inteiros de canônico no WHERE externo.

    OR, NOT, ON e subconsultas não estabelecem um filtro para este diagnóstico.
    """
    select = _select_externo(sql)
    if select is None:
        return None
    tabelas = _tabelas_do_escopo(select)

    def coluna_de_canonico(coluna: exp.Expression) -> bool:
        if not isinstance(coluna, exp.Column):
            return False
        nome = coluna.name.lower()
        tabela = tabelas.get(coluna.table.lower())
        return (
            nome == "produto_canonico_id"
            and (not coluna.table or tabela in ("contagem_itens", "itens_nota"))
        ) or (nome == "id" and tabela == "produtos_canonicos")

    def inteiro(valor: exp.Expression) -> bool:
        return isinstance(valor, exp.Literal) and not valor.is_string and valor.is_int

    onde = select.args.get("where")
    ids: frozenset[int] | None = None
    for termo in _conjuntos(onde.this if onde is not None else None):
        encontrados = None
        if isinstance(termo, exp.EQ):
            for coluna, valor in ((termo.left, termo.right), (termo.right, termo.left)):
                if coluna_de_canonico(coluna) and inteiro(valor):
                    encontrados = frozenset({int(valor.this)})
        elif (
            isinstance(termo, exp.In)
            and coluna_de_canonico(termo.this)
            and not termo.args.get("query")
            and termo.expressions
            and all(inteiro(valor) for valor in termo.expressions)
        ):
            encontrados = frozenset(int(valor.this) for valor in termo.expressions)
        if encontrados is not None:
            ids = encontrados if ids is None else ids & encontrados
    return ids


def unidade_fixada(sql: str, coluna_unidade: str) -> str | None:
    """Único literal string fixado por igualdade na cadeia AND do WHERE externo."""
    select = _select_externo(sql)
    if select is None:
        return None
    onde = select.args.get("where")
    valores = set()
    for termo in _conjuntos(onde.this if onde is not None else None):
        if not isinstance(termo, exp.EQ):
            continue
        for coluna, valor in ((termo.left, termo.right), (termo.right, termo.left)):
            if (
                isinstance(coluna, exp.Column)
                and coluna.name.lower() == coluna_unidade.lower()
                and isinstance(valor, exp.Literal)
                and valor.is_string
            ):
                valores.add(valor.this.strip())
    return next(iter(valores)) if len(valores) == 1 else None
