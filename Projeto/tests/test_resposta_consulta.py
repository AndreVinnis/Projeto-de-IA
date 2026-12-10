from datetime import date, datetime
from decimal import Decimal

import pytest

from app.core.resposta_consulta import (
    RespostaInvalida,
    ResultadoSql,
    montar_resposta,
    unidades_do_resultado,
)


def _resultado(colunas, linhas, finalidade="resposta"):
    return ResultadoSql(finalidade=finalidade, colunas=colunas, linhas=linhas)


def test_formato_numero_inteiro():
    resultados = [_resultado(["total_itens"], [[Decimal("1240")]])]
    texto = montar_resposta("Total: {1.total_itens|numero}.", resultados, "quantos itens?", [])
    assert texto == "Total: 1.240."


def test_formato_numero_com_casas_decimais():
    resultados = [_resultado(["media"], [[Decimal("1240.5")]])]
    texto = montar_resposta("Média: {1.media|numero}.", resultados, "qual a media?", [])
    assert texto == "Média: 1.240,5."


def test_formato_numero_arredonda_sem_deixar_virgula_pendurada():
    # 2.99999 arredonda para 3.0000 na 4ª casa -- não pode sobrar "3,".
    resultados = [_resultado(["v"], [[Decimal("2.99999")]])]
    texto = montar_resposta("{1.v|numero}", resultados, "?", [])
    assert texto == "3"


def test_formato_numero_negativo_proximo_de_zero_nao_vira_menos_zero():
    resultados = [_resultado(["v"], [[Decimal("-0.00001")]])]
    texto = montar_resposta("{1.v|numero}", resultados, "?", [])
    assert texto == "0"


def test_formato_moeda_arredonda_e_usa_padrao_ptbr():
    resultados = [_resultado(["valor"], [[Decimal("18600.005")]])]
    texto = montar_resposta("Total: {1.valor|moeda}.", resultados, "qual o valor?", [])
    assert texto == "Total: R$ 18.600,01."


def test_formato_moeda_com_milhar():
    resultados = [_resultado(["valor"], [[Decimal("3050")]])]
    texto = montar_resposta("Total: {1.valor|moeda}.", resultados, "qual o valor?", [])
    assert texto == "Total: R$ 3.050,00."


def test_formato_moeda_negativa_proxima_de_zero_nao_vira_menos_zero():
    resultados = [_resultado(["v"], [[Decimal("-0.001")]])]
    texto = montar_resposta("{1.v|moeda}", resultados, "?", [])
    assert texto == "R$ 0,00"


def test_formato_data():
    resultados = [_resultado(["data_emissao"], [[date(2026, 4, 15)]])]
    texto = montar_resposta("Emitida em {1.data_emissao|data}.", resultados, "qual data?", [])
    assert texto == "Emitida em 15/04/2026."


def test_formato_data_com_datetime_e_string():
    resultados = [_resultado(["a"], [[datetime(2026, 4, 15, 10, 30)]])]
    texto = montar_resposta("{1.a|data}", resultados, "?", [])
    assert texto == "15/04/2026"

    resultados_str = [_resultado(["a"], [["2026-04-15T10:30:00"]])]
    texto_str = montar_resposta("{1.a|data}", resultados_str, "?", [])
    assert texto_str == "15/04/2026"


def test_data_nula_vira_travessao():
    resultados = [_resultado(["a"], [[None]])]
    texto = montar_resposta("{1.a|data}", resultados, "?", [])
    assert texto == "—"


def test_zero_linhas_na_consulta_resposta_levanta_resposta_invalida():
    resultados = [_resultado(["total"], [])]
    with pytest.raises(RespostaInvalida, match="0 linha"):
        montar_resposta("Total: {1.total|numero} itens.", resultados, "quantos?", [])


def test_mais_de_uma_linha_na_consulta_resposta_levanta_resposta_invalida():
    # Ex.: SQL com GROUP BY que a IA deveria ter escrito sem agrupamento.
    resultados = [_resultado(["tipo", "total"], [["entrada", Decimal("100")], ["saida", Decimal("900")]])]
    with pytest.raises(RespostaInvalida, match="2 linha"):
        montar_resposta("Total: {1.total|moeda}.", resultados, "qual o valor total?", [])


def test_valor_nulo_para_numero_levanta_resposta_invalida():
    resultados = [_resultado(["total"], [[None]])]
    with pytest.raises(RespostaInvalida, match="NULL"):
        montar_resposta("Total: {1.total|numero}.", resultados, "quantos?", [])


def test_valor_nulo_para_moeda_levanta_resposta_invalida():
    resultados = [_resultado(["valor"], [[None]])]
    with pytest.raises(RespostaInvalida, match="NULL"):
        montar_resposta("Total: {1.valor|moeda}.", resultados, "quanto?", [])


def test_marcador_nao_pode_referenciar_consulta_de_fontes():
    resultados = [
        _resultado(["total"], [[Decimal("5")]], finalidade="resposta"),
        _resultado(["nota_id", "valor_total"], [[1, Decimal("5")]], finalidade="fontes"),
    ]
    with pytest.raises(RespostaInvalida, match="finalidade 'fontes'"):
        montar_resposta("Total: {2.valor_total|moeda}.", resultados, "?", [])


def test_marcador_nao_pode_referenciar_consulta_de_listagem():
    resultados = [_resultado(["nota_id"], [[1], [2]], finalidade="listagem")]
    with pytest.raises(RespostaInvalida, match="finalidade 'listagem'"):
        montar_resposta("{1.nota_id|numero}", resultados, "?", [])


def test_coluna_duplicada_levanta_resposta_invalida():
    resultados = [_resultado(["total", "TOTAL"], [[Decimal("1"), Decimal("2")]])]
    with pytest.raises(RespostaInvalida, match="mais de uma vez"):
        montar_resposta("{1.total|numero}", resultados, "?", [])


def test_coluna_e_case_insensitive():
    resultados = [_resultado(["TOTAL_ITENS"], [[Decimal("5")]])]
    texto = montar_resposta("{1.total_itens|numero}", resultados, "?", [])
    assert texto == "5"


def test_referencia_duas_consultas_na_mesma_frase():
    resultados = [
        _resultado(["total_entrada"], [[Decimal("10")]]),
        _resultado(["total_saida"], [[Decimal("20")]]),
    ]
    texto = montar_resposta(
        "Entrada: {1.total_entrada|numero}, saída: {2.total_saida|numero}.",
        resultados,
        "?",
        [],
    )
    assert texto == "Entrada: 10, saída: 20."


def test_marcador_sem_formato_usa_str_para_texto():
    resultados = [_resultado(["nome"], [["Arroz 5kg"]])]
    texto = montar_resposta("Produto: {1.nome}.", resultados, "?", [])
    assert texto == "Produto: Arroz 5kg."


def test_mencao_literal_ao_produto_do_catalogo_e_permitida():
    resultados = [_resultado(["total"], [[Decimal("1")]])]
    canonicos = [{"id": 1, "nome_canonico": "Arroz 5kg", "categoria": None}]
    texto = montar_resposta(
        "Sobre o produto Arroz 5kg: {1.total|numero} unidade(s) encontrada(s).",
        resultados,
        "quantos?",
        canonicos,
    )
    assert texto == "Sobre o produto Arroz 5kg: 1 unidade(s) encontrada(s)."


def test_digito_do_catalogo_sem_mencionar_o_produto_por_extenso_e_bloqueado():
    # "5" vem do catálogo ("Arroz 5kg"), mas a frase não cita o produto --
    # o dígito solto não pode ser reaproveitado fora do contexto do produto.
    resultados = [_resultado(["total"], [[Decimal("1")]])]
    canonicos = [{"id": 1, "nome_canonico": "Arroz 5kg", "categoria": None}]
    with pytest.raises(RespostaInvalida, match="número"):
        montar_resposta(
            "Encontrado no pacote de 5kg: {1.total|numero}.", resultados, "quantos?", canonicos
        )


def test_dado_permitido_por_vir_da_pergunta():
    resultados = [_resultado(["total"], [[Decimal("1")]])]
    texto = montar_resposta(
        "No mês de 2026: {1.total|numero}.", resultados, "e em 2026?", []
    )
    assert texto == "No mês de 2026: 1."


def test_consulta_inexistente_levanta_resposta_invalida():
    resultados = [_resultado(["total"], [[Decimal("1")]])]
    with pytest.raises(RespostaInvalida, match="consulta 2"):
        montar_resposta("{2.total|numero}", resultados, "?", [])


def test_coluna_inexistente_levanta_resposta_invalida():
    resultados = [_resultado(["total"], [[Decimal("1")]])]
    with pytest.raises(RespostaInvalida, match="não existe"):
        montar_resposta("{1.outra_coluna|numero}", resultados, "?", [])


def test_formato_desconhecido_levanta_resposta_invalida():
    resultados = [_resultado(["total"], [[Decimal("1")]])]
    with pytest.raises(RespostaInvalida, match="[Ff]ormato"):
        montar_resposta("{1.total|percentual}", resultados, "?", [])


def test_numero_inventado_fora_de_marcador_levanta_resposta_invalida():
    resultados = [_resultado(["total"], [[Decimal("1")]])]
    with pytest.raises(RespostaInvalida, match="número"):
        montar_resposta(
            "Foram encontrados 128 itens: {1.total|numero}.", resultados, "quantos?", []
        )


def test_numero_por_extenso_fora_de_marcador_nao_e_pego_pela_trava_mas_marcador_continua_a_defesa_principal():
    # A trava de dígito literal não pega numeral por extenso -- é uma rede
    # secundária, documentada como tal; a defesa real é que todo valor
    # variável precisa vir de um marcador (ver docstring do módulo).
    resultados = [_resultado(["total"], [[Decimal("2")]])]
    texto = montar_resposta(
        "Foram encontradas duas notas, somando {1.total|numero}.", resultados, "quantas notas?", []
    )
    assert texto == "Foram encontradas duas notas, somando 2."


def test_modelo_vazio_levanta_resposta_invalida():
    with pytest.raises(RespostaInvalida):
        montar_resposta("", [], "?", [])


def test_marcador_malformado_com_chave_sobrando_levanta_resposta_invalida():
    resultados = [_resultado(["total"], [[Decimal("1")]])]
    with pytest.raises(RespostaInvalida, match="chave"):
        montar_resposta("Total: {total}.", resultados, "quantos?", [])


def test_marcador_com_chaves_duplas_deixa_chave_sobrando_e_e_bloqueado():
    resultados = [_resultado(["total"], [[Decimal("1")]])]
    with pytest.raises(RespostaInvalida, match="chave"):
        montar_resposta("{{1.total|numero}}", resultados, "?", [])


def test_consulta_de_uma_linha_com_unidade_recebe_a_unidade_do_backend():
    resultados = [ResultadoSql("resposta", ["unidade", "total"], [["KG", Decimal("2000")]])]
    assert (
        montar_resposta("Entraram {1.total|numero}.", resultados, "quanto?", [])
        == "Entraram 2.000 KG."
    )


@pytest.mark.parametrize("coluna", ["unidade", "unidade_final", "unidade_trib"])
def test_marcador_da_coluna_de_unidade_e_recusado_com_uma_ou_varias_linhas(coluna):
    uma = [ResultadoSql("resposta", [coluna, "total"], [["KG", Decimal("2000")]])]
    with pytest.raises(RespostaInvalida, match="unidade"):
        montar_resposta(f"Entraram {{1.total}} {{1.{coluna}}}.", uma, "q", [])
    varias = [ResultadoSql("resposta", [coluna, "total"], [["CX", 1], ["KG", 2]])]
    with pytest.raises(RespostaInvalida, match="unidade"):
        montar_resposta(f"{{1.{coluna}}}", varias, "q", [])


def test_consulta_agrupada_por_unidade_vira_uma_parcela_por_unidade():
    resultados = [
        ResultadoSql("resposta", ["unidade", "total"], [["CX", Decimal("50")], ["KG", Decimal("1000")]])
    ]
    assert montar_resposta("Entraram {1.total|numero}.", resultados, "quanto?", []) == (
        "Entraram 50 CX e 1.000 KG."
    )


def test_consulta_agrupada_nao_aceita_unidade_repetida():
    repetida = [ResultadoSql("resposta", ["unidade", "total"], [["KG", 1], ["KG", 2]])]
    with pytest.raises(RespostaInvalida):
        montar_resposta("{1.total}", repetida, "q", [])


def test_mais_de_uma_coluna_de_unidade_e_recusada():
    resultados = [
        ResultadoSql(
            "resposta",
            ["unidade", "unidade_final", "total"],
            [["CX", "KG", Decimal("50")], ["KG", "KG", Decimal("1000")]],
        )
    ]
    with pytest.raises(RespostaInvalida, match="mais de uma coluna de unidade"):
        montar_resposta("Entraram {1.total|numero}.", resultados, "q", [])
    uma_linha = [ResultadoSql("resposta", ["unidade", "unidade_final", "total"], [["CX", "KG", 5]])]
    with pytest.raises(RespostaInvalida, match="mais de uma coluna de unidade"):
        montar_resposta("{1.total}", uma_linha, "q", [])


def test_multilinha_recusa_outro_marcador_alem_da_coluna_de_quantidade():
    resultados = [
        ResultadoSql(
            "resposta",
            ["unidade", "total", "notas"],
            [["CX", Decimal("50"), 3], ["KG", Decimal("1000"), 4]],
        )
    ]
    with pytest.raises(RespostaInvalida, match="só pode citar"):
        montar_resposta("{1.total} em {1.notas} notas.", resultados, "q", [])


def test_multilinha_recusa_expansao_de_coluna_nao_quantidade():
    resultados = [
        ResultadoSql("resposta", ["unidade", "total"], [["CX", Decimal("50")], ["KG", Decimal("1000")]])
    ]
    with pytest.raises(RespostaInvalida, match="quantidade"):
        montar_resposta("{1.total|moeda}", resultados, "q", [])


def test_multilinha_truncada_nao_e_expandida():
    resultados = [
        ResultadoSql("resposta", ["unidade", "total"], [["CX", Decimal("50")], ["KG", Decimal("1000")]])
    ]
    with pytest.raises(RespostaInvalida, match="truncada"):
        montar_resposta("{1.total}", resultados, "q", [], truncado=[True])
    assert montar_resposta("{1.total}", resultados, "q", [], truncado=[False]) == "50 CX e 1.000 KG"


def test_zero_linhas_com_coluna_de_unidade_responde_zero_sem_unidade():
    resultados = [ResultadoSql("resposta", ["unidade_final", "total"], [])]
    assert montar_resposta("Entraram {1.total|numero}.", resultados, "q", []) == "Entraram 0."


def test_uma_linha_com_data_ou_moeda_nao_recebe_unidade():
    resultados = [
        ResultadoSql("resposta", ["unidade", "valor"], [["KG", Decimal("10.5")]])
    ]
    assert montar_resposta("{1.valor|moeda}", resultados, "q", []) == "R$ 10,50"


def test_unidades_do_resultado_distintas_sem_nulos():
    resultado = ResultadoSql(
        "resposta", ["unidade_final", "x"], [["KG", 1], ["CX", 2], ["KG", 3], [None, 4]]
    )
    assert unidades_do_resultado(resultado) == ["KG", "CX"]
    assert unidades_do_resultado(ResultadoSql("resposta", ["x"], [[1]])) == []


@pytest.mark.parametrize("linhas", [[], [[Decimal(0), None]], [[0, ""]]])
@pytest.mark.parametrize("formato", ["", "|numero"])
def test_zero_recupera_unidade_fixada_no_sql(linhas, formato):
    r = ResultadoSql("resposta", ["total", "unidade_final"], linhas,
                     "SELECT 0 AS total, c.unidade_final FROM contagem_itens c WHERE c.unidade_final = 'KG'")
    assert montar_resposta("{1.total" + formato + "}", [r], "?", []) == "0 KG"


@pytest.mark.parametrize("sql", [None, "SELECT * FROM contagem_itens"])
def test_zero_sem_linhas_e_sem_unidade_fixada_mantem_zero(sql):
    r = ResultadoSql("resposta", ["total", "unidade_final"], [], sql)
    assert montar_resposta("{1.total|numero}", [r], "?", []) == "0"


@pytest.mark.parametrize("valor, sql", [
    (0, None), (0, "SELECT * FROM contagem_itens"),
    (5, "SELECT * FROM contagem_itens WHERE unidade_final = 'KG'"),
])
def test_unidade_vazia_nao_e_inventada(valor, sql):
    r = ResultadoSql("resposta", ["total", "unidade_final"], [[valor, None]], sql)
    with pytest.raises(RespostaInvalida, match="sem unidade"):
        montar_resposta("{1.total|numero}", [r], "?", [])


@pytest.mark.parametrize("linhas", [[], [[0, None]]])
def test_zero_com_unidade_fixada_nao_altera_moeda(linhas):
    r = ResultadoSql("resposta", ["total", "unidade_final"], linhas,
                     "SELECT * FROM contagem_itens WHERE unidade_final = 'KG'")
    assert montar_resposta("{1.total|moeda}", [r], "?", []) == "R$ 0,00"


@pytest.mark.parametrize("linhas, esperado", [
    ([], True), ([[0, "KG"]], True), ([[Decimal(0), None]], True),
    ([[None, "KG"]], True), ([[5, "KG"]], False), ([["0", "KG"]], False),
    ([[False, "KG"]], False), ([[0, "KG"], [5, "UN"]], False),
])
def test_resposta_zerada_considera_todos_os_valores(linhas, esperado):
    from app.core.resposta_consulta import resposta_zerada
    assert resposta_zerada([ResultadoSql("resposta", ["total", "unidade_final"], linhas)]) is esperado


def test_resposta_zerada_fontes_nao_interferem_e_listagem_exige_vazia():
    from app.core.resposta_consulta import resposta_zerada
    zero = ResultadoSql("resposta", ["total"], [[0]])
    fontes = ResultadoSql("fontes", ["nota_id"], [[3]])
    assert resposta_zerada([zero, fontes])
    assert not resposta_zerada([zero, ResultadoSql("resposta", ["total"], [[5]])])
    assert resposta_zerada([ResultadoSql("listagem", ["id"], [])])
    assert not resposta_zerada([ResultadoSql("listagem", ["id"], [[0]])])
    assert not resposta_zerada([fontes])


from app.core.resposta_consulta import (
    AVISO_CONTAGEM_COM_OPCAO,
    AVISO_CONTAGEM_SEM_NOTAS,
    AVISO_DIVERGENCIA,
    AVISO_MENCAO,
    AVISO_NAO_CONFERIDA,
    AVISO_OPCAO_NAO_SE_APLICA,
    COMPLEMENTO_BLOQUEIO_CANCELADAS,
    MOTIVO_LEGIVEL,
    OBSERVACAO_CANCELADAS,
    acrescentar_observacao_de_canceladas,
    avisos_de_canceladas,
    complemento_de_bloqueio_por_canceladas,
    intencoes_de_canceladas_na_pergunta,
    verificar_texto_sobre_canceladas,
)
from app.core.sql_seguranca import MOTIVOS_SEM_PROVA


@pytest.mark.parametrize("escolha, observacao", [
    ("excluir", " (notas canceladas excluídas)"),
    ("incluir", " (notas canceladas incluídas no escopo)"),
    ("somente", " (somente notas canceladas)"),
])
@pytest.mark.parametrize("final", [".", "!", "?", "...", "…", "?!", "", ".  ", "  "])
def test_observacao_de_canceladas_preserva_pontuacao(escolha, observacao, final):
    assert acrescentar_observacao_de_canceladas("Total: 10" + final, escolha) == "Total: 10" + observacao + final.rstrip()


def test_observacao_recusa_escolha_invalida():
    with pytest.raises(ValueError):
        acrescentar_observacao_de_canceladas("Total: 10.", "todas")


@pytest.mark.parametrize("texto", [
    "Total: 1.300, incluindo as canceladas.", "CANCELADAS", "cancelamento",
    "O fornecedor cancelou a compra.", "Os fornecedores cancelaram.",
    "Total: 10, incluindo as notas canceladas.", "É preciso cancelar.",
])
def test_texto_da_ia_nao_pode_descrever_cancelamento(texto):
    with pytest.raises(RespostaInvalida, match="quem descreve o tratamento das canceladas é o backend"):
        verificar_texto_sobre_canceladas(texto, [])


@pytest.mark.parametrize("campo, nome", [
    ("nome_canonico", "Produto Cancelado Teste"),
    ("categoria", "Categoria Cancelada"),
    ("nome_canonico", "Produto-Cancelado (Teste)"),
])
def test_nomes_inteiros_do_catalogo_nao_sao_cancelamento(campo, nome):
    verificar_texto_sobre_canceladas("Total: 10 de " + nome.lower() + ".", [{campo: nome}])
    with pytest.raises(RespostaInvalida):
        verificar_texto_sobre_canceladas("Total de " + nome + ", incluindo canceladas.", [{campo: nome}])


def test_texto_sem_cancelamento_e_aceito():
    verificar_texto_sobre_canceladas("Total: 10 de arroz.", [])


def _aviso_canceladas(pergunta="quanto entrou?", escolha="excluir", **kwargs):
    opcoes = dict(conferida=True, usa_contagem=False, contagem_sem_notas=False, motivos=[])
    opcoes.update(kwargs)
    return avisos_de_canceladas(pergunta, escolha, [], **opcoes)


def test_aviso_de_divergencia_e_texto_exato():
    assert _aviso_canceladas("Total incluindo as notas canceladas") == (
        'A pergunta parece pedir "Incluir canceladas", mas a opção marcada é "Sem canceladas". '
        "A consulta foi gerada com a opção marcada."
    )


@pytest.mark.parametrize("pergunta", [
    "Valor total sem as canceladas", "Liste as notas com cancelamento",
    "Total incluindo canceladas e sem as canceladas",
])
def test_mencao_sempre_avisa_inclusive_quando_concorda(pergunta):
    assert _aviso_canceladas(pergunta) == (
        'A pergunta fala de notas canceladas ou de cancelamento. A consulta foi gerada com a opção marcada ("Sem canceladas").'
    )


def test_sem_mencao_e_com_prova_nao_avisa():
    assert _aviso_canceladas() is None


@pytest.mark.parametrize("escolha, rotulo", [("incluir", "Incluir canceladas"), ("somente", "Só canceladas")])
def test_contagem_com_opcao_nao_afirma_quais_notas_entraram(escolha, rotulo):
    esperado = (
        f'Esta consulta usou a contagem de itens, que não segue a opção "{rotulo}". '
        "O resultado não foi conferido contra essa opção e pode incluir ou deixar de fora notas canceladas."
    )
    assert AVISO_CONTAGEM_COM_OPCAO.format(marcada=rotulo) == esperado
    assert _aviso_canceladas(escolha=escolha, conferida=False, usa_contagem=True, contagem_sem_notas=True) == esperado


def test_contagem_sem_notas_explica_recorte_do_ultimo_recalculo():
    assert _aviso_canceladas(conferida=False, usa_contagem=True, contagem_sem_notas=True) == (
        "Esta consulta usou a contagem de itens sem conferir a situação de cada nota. "
        "Uma nota cancelada depois do último recálculo continua contando até o próximo recálculo."
    )


@pytest.mark.parametrize("motivos, motivo", [
    (["itens_sem_nota"], "parte dela lê itens sem ligar cada item à sua nota"),
    (["desconhecido", "itens_sem_nota", "sem_notas"], "parte dela lê itens sem ligar cada item à sua nota"),
    ([], "ela não pôde ser analisada"),
    (["desconhecido"], "ela não pôde ser analisada"),
])
def test_nao_conferida_usa_primeiro_motivo_conhecido(motivos, motivo):
    assert _aviso_canceladas(conferida=False, motivos=motivos) == (
        f'Não foi possível conferir a opção "Sem canceladas" em toda a consulta, porque {motivo}. '
        "O resultado pode não seguir essa opção."
    )


def test_divergencia_vem_antes_do_aviso_de_nao_conferencia():
    assert _aviso_canceladas("Total incluindo canceladas", conferida=False, contagem_sem_notas=True) == (
        'A pergunta parece pedir "Incluir canceladas", mas a opção marcada é "Sem canceladas". '
        "A consulta foi gerada com a opção marcada. " + AVISO_CONTAGEM_SEM_NOTAS
    )


def test_aviso_recusa_escolha_invalida():
    with pytest.raises(ValueError):
        _aviso_canceladas(escolha="todas")


def test_textos_de_canceladas_nao_expoem_identificadores_internos():
    assert set(MOTIVO_LEGIVEL) == set(MOTIVOS_SEM_PROVA)
    textos = [
        *OBSERVACAO_CANCELADAS.values(), *MOTIVO_LEGIVEL.values(),
        AVISO_DIVERGENCIA, AVISO_MENCAO, AVISO_CONTAGEM_COM_OPCAO, AVISO_OPCAO_NAO_SE_APLICA,
        AVISO_CONTAGEM_SEM_NOTAS, AVISO_NAO_CONFERIDA, COMPLEMENTO_BLOQUEIO_CANCELADAS,
    ]
    for texto in textos:
        assert "_" not in texto and "situacao" not in texto and "contagem_itens" not in texto


def test_complemento_do_bloqueio_orienta_opcao_da_pergunta():
    assert complemento_de_bloqueio_por_canceladas("quanto entrou incluindo as notas canceladas?", "excluir", []) == (
        'A pergunta parece pedir "Incluir canceladas", mas a opção marcada é "Sem canceladas". '
        'Para seguir o que a pergunta pede, marque "Incluir canceladas" e pergunte de novo.'
    )


@pytest.mark.parametrize("pergunta, escolha", [
    ("quanto entrou incluindo as notas canceladas?", "incluir"),
    ("Liste as notas com cancelamento", "excluir"),
    ("Quanto entrou?", "excluir"),
    ("Total incluindo canceladas e sem as canceladas", "excluir"),
])
def test_bloqueio_sem_divergencia_unica_nao_ganha_complemento(pergunta, escolha):
    assert complemento_de_bloqueio_por_canceladas(pergunta, escolha, []) is None


@pytest.mark.parametrize("escolha, rotulo", [("incluir", "Incluir canceladas"), ("somente", "Só canceladas")])
def test_catalogo_avisa_sobre_a_consulta_gerada(escolha, rotulo):
    esperado = (
        f'A consulta gerada não lê notas fiscais, então a opção "{rotulo}" não foi aplicada. '
        "Se a pergunta é sobre notas, reformule."
    )
    assert AVISO_OPCAO_NAO_SE_APLICA.format(marcada=rotulo) == esperado
    assert _aviso_canceladas(escolha=escolha, conferida=False, so_catalogo=True, motivos=["sem_notas"]) == esperado


def test_catalogo_com_excluir_so_avisa_mencao():
    assert _aviso_canceladas(conferida=False, so_catalogo=True) is None
    assert _aviso_canceladas("Liste as notas com cancelamento", conferida=False, so_catalogo=True) == AVISO_MENCAO.format(marcada="Sem canceladas")


def test_catalogo_e_removido_por_palavra_inteira_na_intencao():
    catalogo = [{"nome_canonico": "Produto Cancelado Teste", "categoria": "Categoria-Cancelada"}]
    assert intencoes_de_canceladas_na_pergunta("Quanto de Produto Cancelado Teste?", catalogo) == (set(), False)
    assert intencoes_de_canceladas_na_pergunta("Quanto de Categoria-Cancelada?", catalogo) == (set(), False)
    assert intencoes_de_canceladas_na_pergunta("Quanto de Produto Cancelado Testes?", catalogo)[1] is True


@pytest.mark.parametrize("pergunta, intencoes, mencao", [
    ('Quantos kg de arroz entraram, incluindo as notas canceladas?', ['incluir'], True),
    ('Total de compras com canceladas', ['incluir'], True),
    ('Total de compras mesmo as canceladas', ['incluir'], True),
    ('Quantos kg entraram, inclusive de notas canceladas?', ['incluir'], True),
    ('Quanto entrou considerando também as canceladas?', ['incluir'], True),
    ('Valor total das notas, canceladas ou não', ['incluir'], True),
    ('Quanto comprou, com e sem canceladas?', ['incluir'], True),
    ('não só as canceladas, todas', ['incluir'], True),
    ('Quantas notas canceladas e quantas autorizadas?', ['incluir'], True),
    ('Compras de arroz com notas canceladas também', ['incluir'], True),
    ('Considere as notas canceladas', ['incluir'], True),
    ('Quantas canceladas e não canceladas?', ['incluir'], True),
    ('Não quero só as canceladas', ['incluir'], True),
    ('Total de compras sem devolução, incluindo canceladas', ['incluir'], True),
    ('Valor total sem as canceladas', ['excluir'], True),
    ('Valor total, não incluir notas canceladas', ['excluir'], True),
    ('Valor total excluindo notas fiscais canceladas', ['excluir'], True),
    ('Total sem contar as canceladas', ['excluir'], True),
    ('Total de compras sem incluir as canceladas', ['excluir'], True),
    ('Não quero incluir as notas canceladas no total', ['excluir'], True),
    ('Total desconsiderando as notas que foram canceladas', ['excluir'], True),
    ('Quanto entrou, desconsiderando notas com canceladas', ['excluir'], True),
    ('Valor das notas não canceladas', ['excluir'], True),
    ('Total, exceto quando a nota foi cancelada', ['excluir'], True),
    ('Quais notas não foram canceladas?', ['excluir'], True),
    ('Quantas notas não canceladas existem?', ['excluir'], True),
    ('Não considere as notas canceladas', ['excluir'], True),
    ('Ignore as notas canceladas', ['excluir'], True),
    ('Notas canceladas não devem entrar', ['excluir'], True),
    ('Total sem as canceladas e com as autorizadas', ['excluir'], True),
    ('Total com as autorizadas e sem as canceladas', ['excluir'], True),
    ('Desconsidere as canceladas', ['excluir'], True),
    ('Tire as notas canceladas do total', ['excluir'], True),
    ('Retire as canceladas', ['excluir'], True),
    ('Não conte as canceladas', ['excluir'], True),
    ('Não some as notas canceladas', ['excluir'], True),
    ('Valor total com as canceladas de fora', ['excluir'], True),
    ('Quais notas foram canceladas em 2023?', ['somente'], True),
    ('Quantas notas canceladas há no caso?', ['somente'], True),
    ('Liste só as canceladas', ['somente'], True),
    ('SOMENTE CANCELADAS, por favor', ['somente'], True),
    ('Qual o valor das notas canceladas?', ['somente'], True),
    ('Liste as notas canceladas de 2023', ['somente'], True),
    ('Notas canceladas em 2023', ['somente'], True),
    ('Quais foram as notas canceladas?', ['somente'], True),
    ('Quantas foram canceladas?', ['somente'], True),
    ('Quais notas canceladas ficaram de fora da contagem?', ['somente'], True),
    ('Liste as notas canceladas que ficaram fora da contagem', ['somente'], True),
    ('Total incluindo canceladas e sem as canceladas', ['incluir', 'excluir'], True),
    ('Compras com cancelamento posterior', [], True),
    ('Liste as notas com cancelamento', [], True),
    ('Quantas notas o fornecedor cancelou?', [], True),
    ('Quantas notas os fornecedores cancelaram em 2023?', [], True),
    ('Não quero notas canceladas', [], True),
    ('Quanto entrou de arroz, sem cancelar nada?', [], True),
    ('Quantos kg de carne entraram em 2022?', [], False),
    ('Quanto entrou de CANCELA FACIL?', [], False),
])
def test_intencoes_da_pergunta_respeitam_negacao_pontuacao_e_catalogo(pergunta, intencoes, mencao):
    catalogo = [{"nome_canonico": "Cancela Facil", "categoria": None}]
    assert intencoes_de_canceladas_na_pergunta(pergunta, catalogo) == (set(intencoes), mencao)


@pytest.mark.parametrize("texto", [
    "O fornecedor cancela a nota.",
    "Notas que cancelam a compra.",
    "Cancelei nada.",
    "canceled",
])
def test_prefixo_cancel_cobre_flexoes_e_ingles(texto):
    with pytest.raises(RespostaInvalida, match="quem descreve o tratamento das canceladas é o backend"):
        verificar_texto_sobre_canceladas(texto, [])
    assert intencoes_de_canceladas_na_pergunta(texto, []) == (set(), True)


def test_prefixo_cancel_preserva_nome_do_catalogo():
    catalogo = [{"nome_canonico": "Cancela Facil", "categoria": None}]
    verificar_texto_sobre_canceladas("Total: 10 de Cancela Facil.", catalogo)
    assert intencoes_de_canceladas_na_pergunta("Quanto de Cancela Facil?", catalogo) == (set(), False)
