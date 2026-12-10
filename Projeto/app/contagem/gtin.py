"""
Validação e normalização de GTIN (cEAN/cEANTrib da NF-e).

Só um GTIN completo, com dígito verificador GS1 correto e fora das faixas de
uso interno/restrito identifica um produto de verdade. Todo o resto ("SEM
GTIN", código de balança, código interno da loja) devolve None -- nunca se
liga duas notas pelo mesmo "código" que não é GTIN.

Regras, na ordem em que são aplicadas ao texto recebido (sem espaços nas
pontas):

1. Vazio, não numérico, ou tamanho diferente de 8/12/13/14 dígitos: recusa
   (inclui "SEM GTIN").
2. Só zeros: recusa.
3. Quatro ou mais zeros à esquerda no código ORIGINAL: recusa. É o padrão de
   código interno do emissor preenchido com zeros até 13/14 dígitos (ex:
   "0000000012345"). Um GTIN-12 (UPC) normal vira "00..." só ao ser
   normalizado, não no texto original, então não cai aqui.
4. Dígito verificador GS1 (módulo 10) inválido: recusa.
5. Uso restrito/interno (faixas GS1 que não identificam produto fora da
   empresa), olhando o GTIN-13 contido no código (os 13 últimos dígitos do
   normalizado em 14): recusa se ele começar com "2" (200-299, peso/preço
   variável e uso interno), "02" (020-029, distribuição restrita) ou "04"
   (040-049, uso interno da empresa). Num UPC-A (12 dígitos) isso equivale a
   começar com "2" ou "4". GTIN-8 não tem regra de faixa além das anteriores.

Normalização: o resultado é sempre o código com 14 dígitos (zfill(14)),
para que o mesmo produto escrito como GTIN-13 e como GTIN-14 com indicador 0
compare igual.

GTIN-14 de caixa: com indicador de 1 a 8 o código é a embalagem de um produto
que tem GTIN-13 próprio. O indicador é tirado, o dígito verificador é
recalculado sobre os 12 dígitos do corpo e o resultado é "0" + GTIN-13 do
produto, de modo que caixa e unidade comparam igual. As faixas restritas
(regra 5) são conferidas nesse GTIN-13 derivado. O indicador 9 (quantidade
variável) NÃO é derivado: só casa com o código exato, e o resultado é o
próprio código de 14 dígitos.
"""

from typing import Optional

_TAMANHOS_VALIDOS = {8, 12, 13, 14}
# Prefixos GS1 de uso restrito/interno no GTIN-13.
_PREFIXOS_RESTRITOS = ("2", "02", "04")


def _calcular_digito(corpo: str) -> int:
    """Módulo 10 do GS1: da direita para a esquerda (sem o verificador), pesos
    3, 1, 3, 1..."""
    soma = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(corpo)))
    return (10 - soma % 10) % 10


def _digito_verificador_ok(codigo: str) -> bool:
    return _calcular_digito(codigo[:-1]) == int(codigo[-1])


def gtin_valido(codigo: Optional[str]) -> Optional[str]:
    """Devolve o GTIN normalizado (14 dígitos) ou None se não for um GTIN
    utilizável. Ver as regras no docstring do módulo."""
    if codigo is None:
        return None
    bruto = codigo.strip()
    if not bruto or not bruto.isascii() or not bruto.isdigit():
        return None
    if len(bruto) not in _TAMANHOS_VALIDOS:
        return None
    if set(bruto) == {"0"}:
        return None
    if bruto.startswith("0000"):
        return None
    if not _digito_verificador_ok(bruto):
        return None

    if len(bruto) == 14 and bruto[0] in "12345678":
        # GTIN-14 de caixa: deriva o GTIN-13 do produto (corpo de 12 dígitos
        # sem o indicador, com o verificador recalculado).
        corpo = bruto[1:13]
        gtin13 = corpo + str(_calcular_digito(corpo))
        # Mesmas recusas do código direto, agora sobre o GTIN-13 derivado: só
        # zeros e zeros à esquerda (só a forma "00000" + GTIN-8 legítimo passa).
        if set(gtin13) == {"0"}:
            return None
        if gtin13.startswith("0000") and not (gtin13.startswith("00000") and not gtin13[5:].startswith("0000")):
            return None
        if gtin13.startswith(_PREFIXOS_RESTRITOS):
            return None
        return "0" + gtin13

    if len(bruto) >= 12:
        gtin13 = bruto.zfill(14)[1:]
        if gtin13.startswith(_PREFIXOS_RESTRITOS):
            return None

    return bruto.zfill(14)
