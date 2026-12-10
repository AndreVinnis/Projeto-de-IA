"""
Preenchimento determinístico do modelo de frase-resposta da consulta NL→SQL
(app/ai/consulta_nl_sql.py) com os valores reais devolvidos pelo banco.

A IA não escreve o número final diretamente na frase -- ela escreve o SQL que
o produz (consulta de finalidade "resposta") e um modelo com marcadores; quem
extrai o valor do resultado já validado e executado, e decide como exibi-lo,
é este módulo. Fail-closed: qualquer marcador que não bata exatamente com o
que foi executado -- consulta errada, coluna ambígua/inexistente, mais de uma
linha, valor nulo -- derruba a resposta (RespostaInvalida) em vez de arriscar
mostrar um número errado ao advogado, no mesmo espírito de
app/core/sql_seguranca.py.
"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from numbers import Number
from typing import Any, Optional

from app.core.regras_consulta import unidade_fixada
from app.core.sql_seguranca import MOTIVOS_SEM_PROVA, ROTULO_ESCOLHA_CANCELADAS

_REGEX_MARCADOR = re.compile(r"\{(\d+)\.([a-zA-Z_][a-zA-Z0-9_]*)(?:\|([a-zA-Z_]+))?\}")
_REGEX_DIGITO_FORA_DE_MARCADOR = re.compile(r"\d")

FORMATOS_CONHECIDOS = {"numero", "moeda", "data"}

# Colunas que carregam a unidade de uma quantidade (itens_nota.unidade,
# contagem_itens.unidade_final, itens_nota.unidade_trib).
COLUNAS_DE_UNIDADE = ("unidade", "unidade_final", "unidade_trib")


class RespostaInvalida(ValueError):
    """Levantada quando o modelo de resposta não pode ser preenchido com segurança."""


@dataclass
class ResultadoSql:
    """Uma das consultas já executadas, na ordem em que aparecem no plano (1-based).

    `finalidade` é o que veio do plano da IA ("resposta"/"fontes"/"listagem") --
    um marcador só pode ler de uma consulta "resposta": "fontes"/"listagem"
    listam várias notas/itens, então ler a primeira linha delas daria um
    número arbitrário, não o resultado da pergunta.
    """

    finalidade: str
    colunas: list[str]
    linhas: list[list[Any]]
    sql: Optional[str] = None


def _indices_de_unidade(colunas: list[str]) -> list[int]:
    return [i for i, c in enumerate(colunas) if c.lower() in COLUNAS_DE_UNIDADE]


def unidades_do_resultado(resultado: ResultadoSql) -> list[str]:
    """Unidades distintas (ordem de aparição, sem nulos nem vazias) presentes
    nas colunas de unidade do resultado. Lista vazia se não houver coluna de
    unidade."""
    vistas: list[str] = []
    for indice in _indices_de_unidade(resultado.colunas):
        for linha in resultado.linhas:
            valor = linha[indice]
            texto = str(valor).strip() if valor is not None else ""
            if texto and texto not in vistas:
                vistas.append(texto)
    return vistas


def _valor_numerico(valor: Any) -> Decimal:
    if valor is None:
        raise RespostaInvalida(
            "O banco devolveu NULL para este marcador. Ajuste o SQL para nunca "
            "devolver NULL aqui (ex.: COALESCE(SUM(...), 0) quando zero for o "
            "valor esperado sem dados correspondentes) -- NULL não pode virar "
            "'0' silenciosamente, seria um dado inventado."
        )
    if isinstance(valor, Decimal):
        return valor
    if isinstance(valor, (int, float)):
        return Decimal(str(valor))
    raise RespostaInvalida(f"Valor '{valor}' não é numérico.")


def _formatar_numero(valor: Any) -> str:
    numero = _valor_numerico(valor)
    sinal = "-" if numero < 0 else ""
    numero = abs(numero).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    if numero == 0:
        sinal = ""

    texto = f"{numero:,.4f}"
    parte_inteira, _, parte_decimal = texto.partition(".")
    parte_decimal = parte_decimal.rstrip("0")
    parte_inteira = parte_inteira.replace(",", ".")

    if not parte_decimal:
        return f"{sinal}{parte_inteira}"
    return f"{sinal}{parte_inteira},{parte_decimal}"


def _formatar_moeda(valor: Any) -> str:
    numero = _valor_numerico(valor).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    negativo = numero < 0
    numero = abs(numero)
    if numero == 0:
        negativo = False
    inteiro_str = f"{numero:,.2f}"
    parte_inteira, _, parte_decimal = inteiro_str.partition(".")
    parte_inteira_ptbr = parte_inteira.replace(",", ".")
    sinal = "-" if negativo else ""
    return f"{sinal}R$ {parte_inteira_ptbr},{parte_decimal}"


def _formatar_data(valor: Any) -> str:
    if valor is None:
        return "—"
    if isinstance(valor, (datetime, date)):
        return valor.strftime("%d/%m/%Y")
    if isinstance(valor, str):
        for formato in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(valor[: len(formato) + 2], formato).strftime("%d/%m/%Y")
            except ValueError:
                continue
        raise RespostaInvalida(f"Data '{valor}' em formato não reconhecido.")
    raise RespostaInvalida(f"Valor '{valor}' não é uma data.")


def _formatar_valor(valor: Any, formato: Optional[str]) -> str:
    if formato is None:
        if valor is None:
            return "—"
        if isinstance(valor, Decimal):
            return _formatar_numero(valor)
        return str(valor)
    if formato == "numero":
        return _formatar_numero(valor)
    if formato == "moeda":
        return _formatar_moeda(valor)
    if formato == "data":
        return _formatar_data(valor)
    raise RespostaInvalida(f"Formato de marcador desconhecido: '{formato}'.")


def _remover_mencoes_de_catalogo(texto: str, canonicos_existentes: list[dict]) -> str:
    """Remove do texto qualquer menção literal a nome_canonico/categoria (ex.:
    "Arroz 5kg") antes de checar dígitos soltos -- assim um dígito de
    embalagem só é liberado quando o produto é citado por extenso, nunca por
    estar em algum lugar do catálogo do caso (evita que o dígito de um
    produto qualquer libere um número sem relação nenhuma com ele em outro
    ponto da frase)."""
    for canonico in canonicos_existentes:
        for campo in ("nome_canonico", "categoria"):
            valor = canonico.get(campo)
            if valor:
                texto = re.sub(re.escape(valor), "", texto, flags=re.IGNORECASE)
    return texto


def _validar_sem_numero_inventado(
    modelo: str, pergunta: str, canonicos_existentes: list[dict]
) -> None:
    """
    Garante que nenhum dígito literal fora de um marcador tenha sido
    escrito pela IA sem vir da pergunta do usuário ou de uma menção literal a
    um produto do catálogo (trava contra número de resultado inventado na
    frase -- rede de segurança adicional; a defesa principal é exigir que
    todo valor variável venha de marcador, ver `montar_resposta`).
    """
    texto = _REGEX_MARCADOR.sub("", modelo)
    texto = _remover_mencoes_de_catalogo(texto, canonicos_existentes)

    if not _REGEX_DIGITO_FORA_DE_MARCADOR.search(texto):
        return

    permitidos = set(re.findall(r"\d+", pergunta))
    numeros_no_texto = set(re.findall(r"\d+", texto))
    numeros_nao_permitidos = numeros_no_texto - permitidos
    if numeros_nao_permitidos:
        raise RespostaInvalida(
            "O modelo de resposta contém número fora de marcador que não "
            f"aparece na pergunta nem em menção literal a um produto do catálogo: "
            f"{', '.join(sorted(numeros_nao_permitidos))}."
        )


def _eh_quantidade(valor: Any, formato: Optional[str]) -> bool:
    """Valor que o backend trata como quantidade (recebe a unidade depois):
    numérico, exibido como número simples. Moeda, data e texto nunca recebem
    unidade."""
    return (
        formato in (None, "numero")
        and isinstance(valor, (int, float, Decimal))
        and not isinstance(valor, bool)
    )


def _formatar_por_unidade(
    resultado: ResultadoSql,
    indice_coluna: int,
    indice_unidade: int,
    formato: Optional[str],
    indice_consulta: int,
) -> str:
    """Consulta "resposta" agrupada por unidade (várias linhas, uma por
    unidade): o marcador vira uma parcela por unidade, "10 CX e 20 KG". Nunca
    soma unidades diferentes nem cala uma delas."""
    parcelas: list[str] = []
    unidades_vistas: set[str] = set()
    for linha in resultado.linhas:
        unidade = linha[indice_unidade]
        unidade_texto = str(unidade).strip() if unidade is not None else ""
        if not unidade_texto or unidade_texto in unidades_vistas:
            raise RespostaInvalida(
                f"A consulta {indice_consulta} devolveu mais de uma linha sem uma "
                "unidade distinta em cada uma -- revise o SQL."
            )
        unidades_vistas.add(unidade_texto)
        valor = linha[indice_coluna]
        _valor_numerico(valor)  # NULL/não numérico derruba a resposta
        if not _eh_quantidade(valor, formato):
            raise RespostaInvalida(
                f"Na consulta {indice_consulta}, agrupada por unidade, o marcador "
                "precisa ser uma quantidade numérica (sem formato 'moeda'/'data')."
            )
        parcelas.append(f"{_formatar_valor(valor, formato)} {unidade_texto}")
    return " e ".join(parcelas) if len(parcelas) < 3 else ", ".join(parcelas[:-1]) + " e " + parcelas[-1]


def montar_resposta(
    modelo: str,
    resultados: list[ResultadoSql],
    pergunta: str,
    canonicos_existentes: list[dict],
    truncado: Optional[list[bool]] = None,
) -> str:
    """
    Substitui cada marcador `{N.coluna}` ou `{N.coluna|formato}` de `modelo`
    pelo valor real da consulta N (1-based, finalidade "resposta") em
    `resultados`, formatado em PT-BR. Levanta RespostaInvalida (fail-closed)
    quando: a consulta referenciada não existe ou não é de finalidade
    "resposta"; a coluna não existe ou é ambígua (duplicada); a consulta não
    devolveu exatamente uma linha (uma consulta "resposta" é sempre um
    agregado escalar -- SUM/COUNT/etc. sem GROUP BY -- então mais de uma
    linha indica um SQL malformado, e zero linhas nunca deveria acontecer
    para um agregado sem GROUP BY); o valor é NULL; o formato é desconhecido;
    ou sobra um número literal fora de marcador não rastreável até a
    pergunta/catálogo.

    Zero sem linhas, ou com unidade vazia em uma linha numérica zero, recebe
    a unidade fixada no WHERE, só nos formatos padrão/numero. Moeda e data
    mantêm as regras próprias.

    Unidade: quando a consulta "resposta" tem coluna de unidade, o backend
    escreve a unidade depois de cada valor de quantidade (uma linha: "2.000
    KG"; várias, uma parcela por unidade: "50 CX e 1.000 KG") e RECUSA o
    marcador da própria coluna de unidade na frase. Fail-closed também quando:
    há mais de uma coluna de unidade; a consulta multilinha foi truncada
    (`truncado[i]`, por consulta) ou tem outro marcador além da coluna de
    quantidade expandida. Zero linhas com coluna de unidade vira "0" sem
    unidade apenas quando o WHERE não fixa uma unidade.
    """
    if not modelo or not modelo.strip():
        raise RespostaInvalida("Modelo de resposta vazio.")

    _validar_sem_numero_inventado(modelo, pergunta, canonicos_existentes)

    def _substituir(match: re.Match) -> str:
        indice_consulta = int(match.group(1))
        nome_coluna = match.group(2)
        formato = match.group(3)

        if formato is not None and formato not in FORMATOS_CONHECIDOS:
            raise RespostaInvalida(f"Formato de marcador desconhecido: '{formato}'.")

        posicao = indice_consulta - 1
        if posicao < 0 or posicao >= len(resultados):
            raise RespostaInvalida(
                f"Marcador referencia a consulta {indice_consulta}, mas só há "
                f"{len(resultados)} consulta(s) executada(s)."
            )
        resultado = resultados[posicao]

        if resultado.finalidade != "resposta":
            raise RespostaInvalida(
                f"Marcador referencia a consulta {indice_consulta}, mas ela tem "
                f"finalidade '{resultado.finalidade}' -- só é permitido referenciar "
                "uma consulta de finalidade 'resposta' (uma consulta 'fontes'/"
                "'listagem' lista várias linhas; ler a primeira seria arbitrário)."
            )

        colunas_lower = [c.lower() for c in resultado.colunas]
        ocorrencias = colunas_lower.count(nome_coluna.lower())
        if ocorrencias == 0:
            raise RespostaInvalida(
                f"Coluna '{nome_coluna}' não existe no resultado da consulta {indice_consulta} "
                f"(colunas disponíveis: {', '.join(resultado.colunas)})."
            )
        if ocorrencias > 1:
            raise RespostaInvalida(
                f"Coluna '{nome_coluna}' aparece mais de uma vez no resultado da "
                f"consulta {indice_consulta} -- use um alias único no SQL."
            )
        indice_coluna = colunas_lower.index(nome_coluna.lower())

        indices_unidade = _indices_de_unidade(resultado.colunas)
        if len(indices_unidade) > 1:
            raise RespostaInvalida(
                f"A consulta {indice_consulta} devolve mais de uma coluna de unidade "
                f"({', '.join(resultado.colunas[i] for i in indices_unidade)}): não há "
                "como saber a qual delas a quantidade se refere -- use uma só."
            )
        if indices_unidade and indice_coluna == indices_unidade[0]:
            raise RespostaInvalida(
                f"O marcador {{{indice_consulta}.{nome_coluna}}} é a coluna de unidade: "
                "o backend já escreve a unidade depois de cada valor de quantidade, "
                "não cite a unidade na frase."
            )

        if indices_unidade and len(resultado.linhas) > 1:
            if truncado is not None and posicao < len(truncado) and truncado[posicao]:
                raise RespostaInvalida(
                    f"A consulta {indice_consulta} foi truncada pelo LIMIT: faltariam "
                    "unidades na frase."
                )
            colunas_citadas = {
                m.group(2).lower()
                for m in _REGEX_MARCADOR.finditer(modelo)
                if int(m.group(1)) == indice_consulta
            }
            if len(colunas_citadas) > 1:
                raise RespostaInvalida(
                    f"A consulta {indice_consulta} devolve uma linha por unidade: a frase "
                    "só pode citar a coluna de quantidade, e citou "
                    f"{', '.join(sorted(colunas_citadas))}."
                )
            return _formatar_por_unidade(
                resultado, indice_coluna, indices_unidade[0], formato, indice_consulta
            )

        if indices_unidade and not resultado.linhas:
            # Sem itens: a unidade só é conhecida se estiver fixada no WHERE.
            if formato in (None, "numero"):
                unidade = (
                    unidade_fixada(resultado.sql, resultado.colunas[indices_unidade[0]])
                    if resultado.sql else None
                )
                return f"0 {unidade}" if unidade else "0"
            if formato == "moeda":
                return _formatar_moeda(Decimal(0))
            raise RespostaInvalida(
                f"A consulta {indice_consulta} não devolveu linhas para o formato '{formato}'."
            )

        if len(resultado.linhas) != 1:
            raise RespostaInvalida(
                f"A consulta {indice_consulta} (finalidade 'resposta') devolveu "
                f"{len(resultado.linhas)} linha(s), mas precisa devolver exatamente "
                "uma para ser usada na resposta -- revise o SQL (ex.: remova "
                "GROUP BY, ou adicione um filtro que reduza a um único grupo)."
            )

        valor = resultado.linhas[0][indice_coluna]
        texto = _formatar_valor(valor, formato)
        if indices_unidade and _eh_quantidade(valor, formato):
            unidade = resultado.linhas[0][indices_unidade[0]]
            unidade_texto = str(unidade).strip() if unidade is not None else ""
            if not unidade_texto and valor == 0 and resultado.sql:
                unidade_texto = unidade_fixada(resultado.sql, resultado.colunas[indices_unidade[0]]) or ""
            if not unidade_texto:
                raise RespostaInvalida(
                    f"A consulta {indice_consulta} devolveu a quantidade sem unidade "
                    "(coluna de unidade vazia)."
                )
            return f"{texto} {unidade_texto}"
        return texto

    resultado_final = _REGEX_MARCADOR.sub(_substituir, modelo)
    if "{" in resultado_final or "}" in resultado_final:
        raise RespostaInvalida(
            "O modelo de resposta tem chave '{' ou '}' sobrando fora de um "
            "marcador válido (formato esperado: {N.coluna} ou {N.coluna|formato})."
        )
    return resultado_final


def resposta_zerada(resultados: list[ResultadoSql]) -> bool:
    """Resposta sem linhas ou só com NULL/zero numérico; listagem só se vazia."""
    respostas = [r for r in resultados if r.finalidade == "resposta"]
    if respostas:
        return all(
            valor is None or (isinstance(valor, Number) and not isinstance(valor, bool) and valor == 0)
            for resultado in respostas
            for linha in resultado.linhas
            for indice, valor in enumerate(linha)
            if indice not in _indices_de_unidade(resultado.colunas)
        )
    listagens = [r for r in resultados if r.finalidade == "listagem"]
    return bool(listagens) and all(not r.linhas for r in listagens)


OBSERVACAO_CANCELADAS = {
    "excluir": " (notas canceladas excluídas)",
    "incluir": " (notas canceladas incluídas no escopo)",
    "somente": " (somente notas canceladas)",
}

AVISO_DIVERGENCIA = 'A pergunta parece pedir "{pedido}", mas a opção marcada é "{marcada}". A consulta foi gerada com a opção marcada.'
AVISO_MENCAO = 'A pergunta fala de notas canceladas ou de cancelamento. A consulta foi gerada com a opção marcada ("{marcada}").'
COMPLEMENTO_BLOQUEIO_CANCELADAS = 'A pergunta parece pedir "{pedido}", mas a opção marcada é "{marcada}". Para seguir o que a pergunta pede, marque "{pedido}" e pergunte de novo.'
AVISO_CONTAGEM_COM_OPCAO = (
    'Esta consulta usou a contagem de itens, que não segue a opção "{marcada}". '
    "O resultado não foi conferido contra essa opção e pode incluir ou deixar de fora notas canceladas."
)
AVISO_OPCAO_NAO_SE_APLICA = (
    'A consulta gerada não lê notas fiscais, então a opção "{marcada}" não foi aplicada. '
    "Se a pergunta é sobre notas, reformule."
)
AVISO_CONTAGEM_SEM_NOTAS = (
    "Esta consulta usou a contagem de itens sem conferir a situação de cada nota. "
    "Uma nota cancelada depois do último recálculo continua contando até o próximo recálculo."
)
AVISO_NAO_CONFERIDA = 'Não foi possível conferir a opção "{marcada}" em toda a consulta, porque {motivo}. O resultado pode não seguir essa opção.'
MOTIVO_LEGIVEL = {
    "consulta_composta": "ela junta resultados de partes separadas",
    "sem_notas": "ela não parte das notas fiscais",
    "calculo_separado": "parte do resultado vem de um cálculo à parte, que não passa pela situação das notas",
    "itens_sem_nota": "parte dela lê itens sem ligar cada item à sua nota",
    "contagem_sem_nota": "parte dela lê a contagem de itens sem ligar cada linha ao seu item e à sua nota",
    "limite_sobre_situacao": "ela limita o número de linhas depois de ordenar ou agrupar pela situação da nota",
    "erro": "ela não pôde ser analisada",
}

_REGEX_CANCELAMENTO = r"\bcancel"


def _normalizar_texto_livre(texto: str) -> str:
    texto = "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)).lower()
    texto = re.sub(r"[^\w\s]+", " § ", texto)
    return " " + " ".join(texto.split()) + " "


def _sem_nomes_do_catalogo(texto: str, canonicos_existentes: list[dict]) -> str:
    for canonico in canonicos_existentes:
        for campo in ("nome_canonico", "categoria"):
            valor = canonico.get(campo)
            if valor:
                nome = _normalizar_texto_livre(valor).strip()
                if nome:
                    texto = re.sub(r"(?<!\w)" + re.escape(nome) + r"(?!\w)", " § ", texto)
    return texto


def acrescentar_observacao_de_canceladas(frase: str, escolha: str) -> str:
    if escolha not in OBSERVACAO_CANCELADAS:
        raise ValueError("Opção de notas canceladas inválida.")
    frase = frase.rstrip()
    corpo = frase.rstrip(".!?…")
    return corpo + OBSERVACAO_CANCELADAS[escolha] + frase[len(corpo):]


def verificar_texto_sobre_canceladas(texto: str, canonicos_existentes: list[dict]) -> None:
    """Confere a frase já montada, inclusive o conteúdo dos marcadores."""
    texto = _sem_nomes_do_catalogo(_normalizar_texto_livre(texto), canonicos_existentes)
    if re.search(_REGEX_CANCELAMENTO, texto):
        raise RespostaInvalida(
            "A frase da resposta fala de notas canceladas ou de cancelamento; "
            "quem descreve o tratamento das canceladas é o backend, a partir da opção marcada."
        )


_W = r"(?:\w+\s+){0,4}?"
_NEUTRA = r"(?:(?!(?:sem|nao|nunca|exceto|menos|excluindo|tirando)\b)\w+\s+)"
_CANC = r"cancelad[ao]s?\b"
_OBJ = r"(?:de\s+|das\s+|dos\s+)?(?:as\s+|os\s+)?(?:notas?\s+(?:fiscais\s+)?)?" + _CANC
_VERBO_INCLUIR = (
    r"(?:incluir|incluindo|inclua|incluam|considerar|considerando|considere|considerem"
    r"|contar|contando|conte|contem|somar|somando|some|somem)"
)
_VERBO_EXCLUIR = (
    r"(?:sem|excluindo|excluir|exclua|excluam|exceto|menos|tirando|tirar|tire|tirem"
    r"|retirando|retirar|retire|retirem|desconsiderando|desconsiderar|desconsidere|desconsiderem"
    r"|ignorando|ignorar|ignore|ignorem)"
)
_FORA = r"\b" + _CANC + r"\s+(?:\w+\s+){0,2}?(?:de\s+)?fora\b"
_ETAPAS = (
    ("incluir", (
        r"\bcom\s+(?:e|ou)\s+sem\s+" + _OBJ,
        r"\b" + _CANC + r"\s+(?:ou|e)\s+nao\b",
        r"\b" + _CANC + r"\s+e\s+" + _NEUTRA + r"{0,2}?nao\s+cancelad",
        r"\bautorizad[ao]s?\s+e\s+" + _NEUTRA + r"{0,2}?" + _CANC,
        r"\bnao\s+(?:\w+\s+){0,2}?(?:so|somente|apenas)\s+" + _OBJ,
    )),
    ("excluir", (
        r"\b(?:sem|nao|nunca)\s+(?:\w+\s+){0,3}?" + _VERBO_INCLUIR + r"\s+" + _W + _CANC,
        r"\b" + _VERBO_EXCLUIR + r"\s+" + _W + _CANC,
        r"\b" + _CANC + r"\s+(?:\w+\s+){0,2}?excluid",
        _FORA,
        r"\bnao\s+(?:foram\s+|sao\s+|estao\s+|esta\s+|foi\s+)?" + _CANC,
        r"\b" + _CANC + r"\s+nao\s+(?:devem\s+|deve\s+|podem\s+|pode\s+|vao\s+|precisam\s+)?"
        r"(?:entrar|contar|somar|ser\s+(?:incluid|considerad|contad|somad))",
    )),
    ("incluir", (
        r"\b" + _CANC + r"\s+e\s+" + _NEUTRA + r"{0,2}?autorizad",
        r"\b(?:incluindo|incluir|inclua|incluam|inclusive|com|mesmo|considerando|considerar|considere"
        r"|considerem|contando|contar|tambem)\s+" + _W + _CANC,
        r"\b" + _CANC + r"\s+(?:tambem|inclusive|incluid[ao]s?)\b",
    )),
    ("somente", (
        r"\b(?:so|somente|apenas|exclusivamente|unicamente)\s+" + _OBJ,
        r"\b(?:quais|quantas|quantos)\s+(?:\w+\s+){0,3}?" + _CANC,
    )),
)
_FRACOS = (
    r"\bnotas?\s+(?:fiscais\s+)?" + _CANC,
    r"\b(?:foram|foi|sido|sao|estao)\s+(?:as\s+)?(?:notas?\s+)?" + _CANC,
)
_NEGACAO = r"\b(?:nao|nem|nunca|sem)\b"
_INTERROGATIVA = r"[\s§]*(?:quais|quantas|quantos)\b"
_LISTAGEM = r"\b(?:liste|listar|mostre|mostrar)\b"


def intencoes_de_canceladas_na_pergunta(
    pergunta: str, canonicos_existentes: list[dict]
) -> tuple[set[str], bool]:
    """A intenção só gera aviso; nunca decide a política aplicada ao SQL."""
    texto = _sem_nomes_do_catalogo(_normalizar_texto_livre(pergunta), canonicos_existentes)
    mencao = bool(re.search(_REGEX_CANCELAMENTO, texto))
    negacao = bool(re.search(_NEGACAO, texto))
    interrogativa = bool(re.match(_INTERROGATIVA, texto))
    listagem = bool(re.search(_LISTAGEM, texto))
    intencoes = set()
    for escolha, padroes in _ETAPAS:
        for padrao in padroes:
            if padrao == _FORA and (interrogativa or listagem):
                continue
            texto, ocorrencias = re.subn(padrao, " § ", texto)
            if ocorrencias:
                intencoes.add(escolha)
    if not intencoes and mencao and not negacao and any(re.search(p, texto) for p in _FRACOS):
        intencoes.add("somente")
    return intencoes, mencao


def complemento_de_bloqueio_por_canceladas(
    pergunta: str, escolha: str, canonicos_existentes: list[dict]
) -> str | None:
    if escolha not in ROTULO_ESCOLHA_CANCELADAS:
        raise ValueError("Opção de notas canceladas inválida.")
    intencoes, mencao = intencoes_de_canceladas_na_pergunta(pergunta, canonicos_existentes)
    if mencao and len(intencoes) == 1 and intencoes != {escolha}:
        return COMPLEMENTO_BLOQUEIO_CANCELADAS.format(
            pedido=ROTULO_ESCOLHA_CANCELADAS[next(iter(intencoes))],
            marcada=ROTULO_ESCOLHA_CANCELADAS[escolha],
        )
    return None


def avisos_de_canceladas(
    pergunta: str,
    escolha: str,
    canonicos_existentes: list[dict],
    *,
    conferida: bool,
    usa_contagem: bool,
    contagem_sem_notas: bool,
    motivos: list[str],
    so_catalogo: bool = False,
) -> str | None:
    if escolha not in ROTULO_ESCOLHA_CANCELADAS:
        raise ValueError("Opção de notas canceladas inválida.")
    marcada = ROTULO_ESCOLHA_CANCELADAS[escolha]
    intencoes, mencao = intencoes_de_canceladas_na_pergunta(pergunta, canonicos_existentes)
    partes = []
    if mencao:
        if len(intencoes) == 1 and intencoes != {escolha}:
            partes.append(AVISO_DIVERGENCIA.format(
                pedido=ROTULO_ESCOLHA_CANCELADAS[next(iter(intencoes))], marcada=marcada
            ))
        else:
            partes.append(AVISO_MENCAO.format(marcada=marcada))
    if not conferida and not (escolha == "excluir" and so_catalogo):
        if so_catalogo:
            partes.append(AVISO_OPCAO_NAO_SE_APLICA.format(marcada=marcada))
        elif escolha != "excluir" and usa_contagem:
            partes.append(AVISO_CONTAGEM_COM_OPCAO.format(marcada=marcada))
        elif contagem_sem_notas:
            partes.append(AVISO_CONTAGEM_SEM_NOTAS)
        else:
            motivo = next((m for m in motivos if m in MOTIVOS_SEM_PROVA and m in MOTIVO_LEGIVEL), "erro")
            partes.append(AVISO_NAO_CONFERIDA.format(marcada=marcada, motivo=MOTIVO_LEGIVEL[motivo]))
    return " ".join(partes) or None
