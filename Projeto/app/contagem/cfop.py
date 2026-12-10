"""
Categoria de um CFOP para a contagem de produtos.

ATENÇÃO: as listas abaixo são a BASE DA REGRA DE NEGÓCIO da contagem (o que é
compra/venda, o que é devolução, o que nunca conta) e devem ser revisadas
pelo escritório antes de uso em peça jurídica. Um CFOP fora de todas as
listas cai em "outra" e, nas regras de app/contagem/sentido.py, o item fica
FORA da conta com o motivo -- nunca entra por omissão.

Categorias (precedência na ordem em que aparecem aqui):

- bonificacao: 5910, 6910, 1910, 2910.
- devolucao: 1201-1210, 1410-1411, 1553, 1660-1662, 2201-2210, 2410-2411,
  5201-5210, 5410-5413, 5553, 5556, 5660-5662, 6201-6210, 6410-6413, 6553,
  6556, 6660-6662.
- transferencia: 5151-5156, 6151-6156, 1151-1154, 2151-2154.
- venda: 5101-5106, 5109-5124, 5401-5405, 6101-6125, 6401-6405, 7101-7106.
  Revisar com o escritório: 5107, 5108, 5125 e 7127 não foram listados e
  ficam em "outra".
- remessa: os demais CFOPs de 1900-1999, 2900-2999, 5900-5999 e 6900-6999
  (remessa para conserto, demonstração, depósito, comodato etc.).
- outra: qualquer outro código, ou valor que não seja um CFOP de 4 dígitos.

O primeiro dígito indica a direção do CFOP: 1/2/3 = entrada, 5/6/7 = saída.
"""

from typing import Optional


def _faixa(inicio: int, fim: int) -> frozenset[int]:
    return frozenset(range(inicio, fim + 1))


_BONIFICACAO = frozenset({5910, 6910, 1910, 2910})

_DEVOLUCAO = (
    _faixa(1201, 1210)
    | _faixa(1410, 1411)
    | frozenset({1553})
    | _faixa(1660, 1662)
    | _faixa(2201, 2210)
    | _faixa(2410, 2411)
    | _faixa(5201, 5210)
    | _faixa(5410, 5413)
    | frozenset({5553, 5556})
    | _faixa(5660, 5662)
    | _faixa(6201, 6210)
    | _faixa(6410, 6413)
    | frozenset({6553, 6556})
    | _faixa(6660, 6662)
)

_TRANSFERENCIA = _faixa(5151, 5156) | _faixa(6151, 6156) | _faixa(1151, 1154) | _faixa(2151, 2154)

_VENDA = (
    _faixa(5101, 5106)
    | _faixa(5109, 5124)
    | _faixa(5401, 5405)
    | _faixa(6101, 6125)
    | _faixa(6401, 6405)
    | _faixa(7101, 7106)
)

_FAIXAS_REMESSA = (_faixa(1900, 1999), _faixa(2900, 2999), _faixa(5900, 5999), _faixa(6900, 6999))


def _como_inteiro(cfop) -> Optional[int]:
    if cfop is None:
        return None
    texto = "".join(ch for ch in str(cfop) if ch.isdigit())
    if len(texto) != 4:
        return None
    return int(texto)


def categoria_cfop(cfop) -> str:
    """'venda' | 'devolucao' | 'bonificacao' | 'transferencia' | 'remessa' |
    'outra'. Aceita str ou int ('5.102' e '5102' são o mesmo CFOP)."""
    codigo = _como_inteiro(cfop)
    if codigo is None:
        return "outra"
    if codigo in _BONIFICACAO:
        return "bonificacao"
    if codigo in _DEVOLUCAO:
        return "devolucao"
    if codigo in _TRANSFERENCIA:
        return "transferencia"
    if codigo in _VENDA:
        return "venda"
    if any(codigo in faixa for faixa in _FAIXAS_REMESSA):
        return "remessa"
    return "outra"


def direcao_cfop(cfop) -> Optional[int]:
    """tpNF implícito no primeiro dígito do CFOP: 0 (1/2/3, entrada), 1
    (5/6/7, saída) ou None se não for reconhecível."""
    codigo = _como_inteiro(cfop)
    if codigo is None:
        return None
    primeiro = codigo // 1000
    if primeiro in (1, 2, 3):
        return 0
    if primeiro in (5, 6, 7):
        return 1
    return None
