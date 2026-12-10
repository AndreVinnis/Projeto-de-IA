"""
Códigos estáveis dos motivos pelos quais um item fica FORA da conta
(`contagem_itens.motivo_codigo`) e o rótulo curto de cada um.

O texto completo do motivo (`contagem_itens.motivo`) pode citar CFOP, chave,
unidade etc. e muda com o item; o código não muda, então serve para agrupar
("itens fora por motivo") e para o NL->SQL. Todo código usado pelo motor,
por `sentido.py` e por `conversao.py` vem das constantes abaixo, e `ROTULOS`
precisa cobrir todas (há teste para isso).
"""

NOTA_CANCELADA = "nota_cancelada"
OPERACAO_NEGADA = "operacao_negada"
UNIDADE_SEM_CONVERSAO = "unidade_sem_conversao"
CAMPOS_TRIB_AUSENTES = "campos_trib_ausentes"
UTRIB_SUSPEITA = "utrib_suspeita"
EMBALAGEM_COM_CONTADOR = "embalagem_com_contador"
TPNF_AUSENTE = "tpnf_ausente"
TPNF_INESPERADO = "tpnf_inesperado"
TIPO_NOTA_DESCONHECIDO = "tipo_nota_desconhecido"
CFOP_NAO_VENDA = "cfop_nao_venda"
CFOP_SEM_CATEGORIA = "cfop_sem_categoria"
BONIFICACAO = "bonificacao"
TRANSFERENCIA = "transferencia"
REMESSA = "remessa"
DEVOLUCAO_DE_CLIENTE = "devolucao_de_cliente"
ENTRADA_SEM_DEVOLUCAO = "entrada_do_fornecedor_sem_devolucao"
ENTRADA_PROPRIA_SEM_DEVOLUCAO = "entrada_propria_sem_devolucao"
DEVOLUCAO_SEM_REFNFE = "devolucao_sem_refnfe"
DEVOLUCAO_SEM_COMPRA = "devolucao_sem_compra"
DEVOLUCAO_SEM_ITEM = "devolucao_sem_item"
DEVOLUCAO_CANONICO_DIFERENTE = "devolucao_canonico_diferente"
# Normalização de quantidade (fila): o item fica fora até um humano criar uma
# regra de conversão. Os códigos antigos de conversão (unidade_sem_conversao,
# utrib_suspeita, embalagem_com_contador) passam a ir em
# contagem_itens.motivo_conversao, mas continuam aqui para as linhas antigas.
QUANTIDADE_COM_SUGESTAO = "quantidade_com_sugestao"
QUANTIDADE_SEM_SUGESTAO = "quantidade_sem_sugestao"
REGRA_NAO_APLICAVEL = "regra_nao_aplicavel"
DEVOLUCAO_UNIDADE_DIFERENTE = "devolucao_unidade_diferente"
# Produto que conta em PCT/UN/CX e item em outra unidade, sem regra que ligue as duas.
UNIDADE_DIFERENTE_DA_CONTAGEM = "unidade_diferente_da_contagem"

# Motivos que colocam o item na fila "aguardando normalização de quantidade".
CODIGOS_AGUARDANDO_QUANTIDADE = frozenset(
    {QUANTIDADE_COM_SUGESTAO, QUANTIDADE_SEM_SUGESTAO, REGRA_NAO_APLICAVEL}
)

ROTULOS: dict[str, str] = {
    NOTA_CANCELADA: "Nota cancelada",
    OPERACAO_NEGADA: "Destinatário negou a operação",
    UNIDADE_SEM_CONVERSAO: "Unidade sem conversão para KG",
    CAMPOS_TRIB_AUSENTES: "uTrib/qTrib não importados (reprocessar campos de auditoria)",
    UTRIB_SUSPEITA: "Unidade tributável suspeita",
    EMBALAGEM_COM_CONTADOR: "Embalagem com número colado ambíguo",
    TPNF_AUSENTE: "Sentido da nota indeterminado",
    TPNF_INESPERADO: "tpNF inesperado",
    TIPO_NOTA_DESCONHECIDO: "Tipo de nota desconhecido",
    CFOP_NAO_VENDA: "CFOP que não é venda",
    CFOP_SEM_CATEGORIA: "CFOP sem categoria definida",
    BONIFICACAO: "Bonificação",
    TRANSFERENCIA: "Transferência",
    REMESSA: "Remessa",
    DEVOLUCAO_DE_CLIENTE: "Devolução de cliente",
    ENTRADA_SEM_DEVOLUCAO: "Entrada do fornecedor sem finalidade de devolução",
    ENTRADA_PROPRIA_SEM_DEVOLUCAO: "Entrada própria sem finalidade de devolução",
    DEVOLUCAO_SEM_REFNFE: "Devolução sem refNFe",
    DEVOLUCAO_SEM_COMPRA: "Devolução sem compra correspondente",
    DEVOLUCAO_SEM_ITEM: "Devolução sem item correspondente",
    DEVOLUCAO_CANONICO_DIFERENTE: "Devolução com produto normalizado diferente",
    QUANTIDADE_COM_SUGESTAO: "Aguardando normalização de quantidade, com sugestão",
    QUANTIDADE_SEM_SUGESTAO: "Aguardando normalização de quantidade, sem sugestão",
    REGRA_NAO_APLICAVEL: "Regra de conversão não aplicável ao item",
    DEVOLUCAO_UNIDADE_DIFERENTE: "Devolução em unidade diferente da compra",
    UNIDADE_DIFERENTE_DA_CONTAGEM: "Unidade diferente da unidade de contagem do produto",
}


def todos_os_codigos() -> set[str]:
    """Todos os códigos declarados neste módulo (as constantes em maiúsculas)."""
    return {
        valor
        for nome, valor in globals().items()
        if nome.isupper() and nome != "ROTULOS" and isinstance(valor, str)
    }
