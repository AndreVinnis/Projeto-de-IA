"""
Papel de um item de NF-e na contagem de compras do cliente.

Lógica pura (sem banco, sem IA). Recebe o sentido da nota em relação ao
cliente ('entrada' = cliente é destinatário, 'saida' = cliente é emitente), o
tpNF e o finNFe da nota, o CFOP do item e a situação, e devolve o papel:

- 'compra': entrada de mercadoria por compra (conta como "entrou").
- 'devolucao_ao_fornecedor': o cliente devolveu mercadoria ao fornecedor
  (desconta da compra original, ver app/contagem/motor.py).
- 'devolucao_de_venda': o cliente recebeu de volta uma venda sua. Fora da
  conta de compras.
- 'venda': saída do cliente por venda.
- 'fora': não entra em conta nenhuma, com o motivo.

Regras (tpNF: 0 = entrada, 1 = saída do ponto de vista do emitente;
finNFe 4 = devolução):

1. Nota cancelada: fora.
2. tpNF/finNFe ausentes (nota importada antes dos campos existirem e ainda
   não reprocessada): derivados do CFOP (1/2/3 -> tpNF 0; 5/6/7 -> tpNF 1;
   categoria 'devolucao' -> finNFe 4, senão 1) e marcados em
   `derivado_do_cfop`.
3. Entrada (cliente destinatário):
   - finNFe 4 e tpNF 0: devolução ao fornecedor (o emitente é o fornecedor
     recebendo de volta e documentando a entrada);
   - finNFe 4 e tpNF 1: devolução de cliente do cliente, desfaz uma venda e
     não uma compra: fora;
   - tpNF 1 e CFOP de venda: compra;
   - tpNF 1 e CFOP de bonificação/transferência/remessa/outra: fora;
   - tpNF 0 sem finalidade de devolução: fora.
4. Saída (cliente emitente):
   - finNFe 4 e tpNF 1: devolução ao fornecedor emitida pelo cliente;
   - finNFe 4 e tpNF 0: devolução de venda (nota de entrada própria): papel
     'devolucao_de_venda', fora da conta de compras;
   - tpNF 1 e CFOP de venda: venda;
   - demais: fora com o motivo da categoria.

Todo "fora" traz um código estável do motivo (`Classificacao.codigo`, ver
app/contagem/motivos.py). O CFOP de categoria "outra" (fora da tabela) tem o
código `cfop_sem_categoria`, separado do `cfop_nao_venda`.

Revisar com o escritório: nota complementar/de ajuste (finNFe 2 ou 3) com
CFOP de venda é tratada como compra/venda comum.
"""

from dataclasses import dataclass
from typing import Optional

from app.contagem import motivos
from app.contagem.cfop import categoria_cfop, direcao_cfop

PAPEIS = ("compra", "devolucao_ao_fornecedor", "devolucao_de_venda", "venda", "fora")

_NOME_CATEGORIA = {
    "bonificacao": "bonificação",
    "transferencia": "transferência",
    "remessa": "remessa",
}


@dataclass(frozen=True)
class Classificacao:
    papel: str
    motivo: Optional[str]
    derivado_do_cfop: bool = False
    # Código estável do motivo (app/contagem/motivos.py); None sem motivo.
    codigo: Optional[str] = None


def _fora(motivo: str, derivado: bool, codigo: str) -> Classificacao:
    return Classificacao("fora", motivo, derivado, codigo)


def _codigo_categoria(categoria: str) -> str:
    """Código do motivo de um CFOP que não é venda: a categoria conhecida
    (bonificação, transferência, remessa), 'cfop_sem_categoria' para a "outra"
    (CFOP fora da tabela, a definir pelo escritório) e 'cfop_nao_venda' para o
    resto (ex: CFOP de devolução numa nota que não é devolução)."""
    if categoria in _NOME_CATEGORIA:
        return categoria
    if categoria == "outra":
        return motivos.CFOP_SEM_CATEGORIA
    return motivos.CFOP_NAO_VENDA


def _motivo_categoria(prefixo: str, categoria: str, cfop: Optional[str], complemento: str) -> str:
    cfop_txt = f" (CFOP {cfop})" if cfop else ""
    if categoria in _NOME_CATEGORIA:
        return f"{prefixo} por {_NOME_CATEGORIA[categoria]}{cfop_txt}, {complemento}"
    return f"{prefixo} com CFOP {cfop or 'ausente'} que não é venda, {complemento}"


def classificar_item(
    tipo: str,
    tp_nf: Optional[int],
    fin_nfe: Optional[int],
    cfop: Optional[str],
    situacao: Optional[str] = None,
) -> Classificacao:
    """Classifica um item. `tipo` e `situacao` aceitam str ou o Enum (que é
    str) -- 'entrada'/'saida' e 'autorizada'/'cancelada'."""
    tipo_txt = getattr(tipo, "value", tipo)
    situacao_txt = getattr(situacao, "value", situacao)

    if situacao_txt == "cancelada":
        return _fora("nota cancelada", False, motivos.NOTA_CANCELADA)

    categoria = categoria_cfop(cfop)
    derivado = False
    if tp_nf is None:
        tp_nf = direcao_cfop(cfop)
        derivado = tp_nf is not None
    if fin_nfe is None:
        if tp_nf is not None and direcao_cfop(cfop) is not None:
            fin_nfe = 4 if categoria == "devolucao" else 1
            derivado = True
    if tp_nf is None:
        return _fora(
            "tpNF ausente e CFOP não permite derivar o sentido da nota", derivado, motivos.TPNF_AUSENTE
        )
    if fin_nfe is None:
        fin_nfe = 1  # CFOP ilegível mas tpNF conhecido: sem como saber que é devolução

    if tipo_txt == "entrada":
        if fin_nfe == 4:
            if tp_nf == 0:
                return Classificacao("devolucao_ao_fornecedor", None, derivado)
            if tp_nf == 1:
                return _fora(
                    "devolução de cliente do cliente: desfaz uma venda, não uma compra",
                    derivado,
                    motivos.DEVOLUCAO_DE_CLIENTE,
                )
        if tp_nf == 1:
            if categoria == "venda":
                return Classificacao("compra", None, derivado)
            return _fora(
                _motivo_categoria("entrada", categoria, cfop, "não é compra"),
                derivado,
                _codigo_categoria(categoria),
            )
        if tp_nf == 0:
            return _fora(
                "nota de entrada emitida pelo fornecedor sem finalidade de devolução",
                derivado,
                motivos.ENTRADA_SEM_DEVOLUCAO,
            )
        return _fora(f"tpNF {tp_nf} inesperado", derivado, motivos.TPNF_INESPERADO)

    if tipo_txt == "saida":
        if fin_nfe == 4:
            if tp_nf == 1:
                return Classificacao("devolucao_ao_fornecedor", None, derivado)
            if tp_nf == 0:
                return Classificacao(
                    "devolucao_de_venda",
                    "devolução de venda recebida pelo cliente: fora da conta de compras",
                    derivado,
                    motivos.DEVOLUCAO_DE_CLIENTE,
                )
        if tp_nf == 1:
            if categoria == "venda":
                return Classificacao("venda", None, derivado)
            return _fora(
                _motivo_categoria("saída", categoria, cfop, "não é venda"),
                derivado,
                _codigo_categoria(categoria),
            )
        if tp_nf == 0:
            return _fora(
                "nota de entrada emitida pelo próprio cliente sem finalidade de devolução",
                derivado,
                motivos.ENTRADA_PROPRIA_SEM_DEVOLUCAO,
            )
        return _fora(f"tpNF {tp_nf} inesperado", derivado, motivos.TPNF_INESPERADO)

    return _fora(f"tipo de nota '{tipo_txt}' desconhecido", derivado, motivos.TIPO_NOTA_DESCONHECIDO)
