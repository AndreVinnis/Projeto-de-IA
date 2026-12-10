"""
Construtor de XML de NF-e (nfeProc, layout 4.00) para os testes de auditoria
da contagem. Tudo sintético: os XML são gerados em tempo de execução (tmp_path)
e nada aqui é dado real.

- `chave_nfe(...)` monta a chave de 44 dígitos com o dígito verificador
  módulo 11 correto.
- `cnpj_valido(base12)` completa um CNPJ de 12 dígitos com os dois DV.
- `gtin13(prefixo12)` completa um GTIN-13 com o DV GS1.
- `construir_nfe(...)` devolve (chave, xml) de uma nota, com ou sem xmlns.
- `construir_evento_cancelamento(...)` devolve o XML do evento 110111
  homologado (cStat 135, ambiente de produção).
- `construir_evento_410300(...)` devolve o XML do evento 410300 (NF-e
  referenciada) homologado, com protocolo escolhido pelo teste.
"""

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Optional

NS = "http://www.portalfiscal.inf.br/nfe"


def _dv_modulo11(digitos: str) -> int:
    soma = 0
    peso = 2
    for d in reversed(digitos):
        soma += int(d) * peso
        peso = 2 if peso == 9 else peso + 1
    resto = soma % 11
    return 0 if resto < 2 else 11 - resto


def cnpj_valido(base12: str) -> str:
    """CNPJ de 14 dígitos a partir dos 12 primeiros (DV oficial)."""
    assert len(base12) == 12 and base12.isdigit()

    def dv(corpo: str, pesos: list[int]) -> str:
        soma = sum(int(c) * p for c, p in zip(corpo, pesos))
        resto = soma % 11
        return "0" if resto < 2 else str(11 - resto)

    d1 = dv(base12, [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    d2 = dv(base12 + d1, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    return base12 + d1 + d2


def gtin13(prefixo12: str) -> str:
    """GTIN-13 a partir de 12 dígitos (DV GS1, módulo 10)."""
    assert len(prefixo12) == 12 and prefixo12.isdigit()
    soma = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(prefixo12)))
    return prefixo12 + str((10 - soma % 10) % 10)


def chave_nfe(uf: str, aamm: str, cnpj: str, modelo: str, serie: int, numero: int,
              tp_emis: str = "1", codigo_numerico: Optional[int] = None) -> str:
    codigo = f"{(codigo_numerico if codigo_numerico is not None else numero) % 10**8:08d}"
    corpo = f"{uf}{aamm}{cnpj}{modelo}{serie:03d}{numero:09d}{tp_emis}{codigo}"
    assert len(corpo) == 43
    return corpo + str(_dv_modulo11(corpo))


@dataclass
class Parte:
    cnpj: str
    nome: str


@dataclass
class ItemXml:
    cprod: str
    xprod: str
    cfop: str
    ucom: str
    qcom: Decimal
    vprod: Decimal
    ncm: str = "16010000"
    cean: str = "SEM GTIN"
    vuncom: Optional[Decimal] = None
    utrib: Optional[str] = None
    qtrib: Optional[Decimal] = None
    ceantrib: Optional[str] = None


@dataclass
class NotaXml:
    emitente: Parte
    destinatario: Parte
    data: datetime
    numero: int
    itens: list[ItemXml]
    tp_nf: int = 1
    fin_nfe: int = 1
    nat_op: str = "VENDA DE MERCADORIA"
    refs: list[str] = field(default_factory=list)
    serie: int = 1
    uf: str = "25"
    modelo: str = "55"
    transporte: bool = False
    com_namespace: bool = True


def _fmt(valor: Decimal, casas: int) -> str:
    return f"{valor:.{casas}f}"


def construir_nfe(nota: NotaXml) -> tuple[str, str]:
    """(chave de acesso, XML) da nota."""
    chave = chave_nfe(
        nota.uf, nota.data.strftime("%y%m"), nota.emitente.cnpj, nota.modelo, nota.serie, nota.numero
    )
    xmlns = f' xmlns="{NS}"' if nota.com_namespace else ""

    refs = "".join(f"<NFref><refNFe>{r}</refNFe></NFref>" for r in nota.refs)
    dets = []
    total_produtos = Decimal(0)
    for n, it in enumerate(nota.itens, start=1):
        total_produtos += it.vprod
        vuncom = it.vuncom if it.vuncom is not None else (it.vprod / it.qcom if it.qcom else Decimal(0))
        utrib = it.utrib or it.ucom
        qtrib = it.qtrib if it.qtrib is not None else it.qcom
        ceantrib = it.ceantrib or it.cean
        dets.append(
            f'<det nItem="{n}"><prod>'
            f"<cProd>{it.cprod}</cProd><cEAN>{it.cean}</cEAN><xProd>{it.xprod}</xProd>"
            f"<NCM>{it.ncm}</NCM><CFOP>{it.cfop}</CFOP><uCom>{it.ucom}</uCom>"
            f"<qCom>{_fmt(it.qcom, 4)}</qCom><vUnCom>{_fmt(vuncom, 10)}</vUnCom>"
            f"<vProd>{_fmt(it.vprod, 2)}</vProd><cEANTrib>{ceantrib}</cEANTrib>"
            f"<uTrib>{utrib}</uTrib><qTrib>{_fmt(qtrib, 4)}</qTrib>"
            f"<vUnTrib>{_fmt(vuncom, 10)}</vUnTrib><indTot>1</indTot>"
            f"</prod></det>"
        )

    if nota.transporte:
        transp = (
            "<transp><modFrete>0</modFrete><transporta><CNPJ>11222333000181</CNPJ>"
            "<xNome>TRANSPORTADORA FICTICIA</xNome></transporta></transp>"
        )
    else:
        transp = "<transp><modFrete>9</modFrete></transp>"

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<nfeProc{xmlns} versao="4.00"><NFe><infNFe Id="NFe{chave}" versao="4.00">'
        f"<ide><cUF>{nota.uf}</cUF><natOp>{nota.nat_op}</natOp><mod>{nota.modelo}</mod>"
        f"<serie>{nota.serie}</serie><nNF>{nota.numero}</nNF>"
        f"<dhEmi>{nota.data.strftime('%Y-%m-%dT%H:%M:%S')}-03:00</dhEmi>"
        f"<tpNF>{nota.tp_nf}</tpNF><tpAmb>1</tpAmb><finNFe>{nota.fin_nfe}</finNFe>{refs}</ide>"
        f"<emit><CNPJ>{nota.emitente.cnpj}</CNPJ><xNome>{nota.emitente.nome}</xNome></emit>"
        f"<dest><CNPJ>{nota.destinatario.cnpj}</CNPJ><xNome>{nota.destinatario.nome}</xNome></dest>"
        f"{''.join(dets)}"
        f"<total><ICMSTot><vNF>{_fmt(total_produtos, 2)}</vNF></ICMSTot></total>"
        f"{transp}"
        "</infNFe></NFe></nfeProc>"
    )
    return chave, xml


def construir_evento_cancelamento(chave: str, cnpj_emitente: str, data: datetime) -> str:
    """Evento 110111 homologado (retEvento cStat 135, tpAmb 1)."""
    dh = data.strftime("%Y-%m-%dT%H:%M:%S") + "-03:00"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<procEventoNFe versao="1.00" xmlns="{NS}"><evento versao="1.00">'
        f'<infEvento Id="ID110111{chave}01"><cOrgao>25</cOrgao><tpAmb>1</tpAmb>'
        f"<CNPJ>{cnpj_emitente}</CNPJ><chNFe>{chave}</chNFe><dhEvento>{dh}</dhEvento>"
        "<tpEvento>110111</tpEvento><nSeqEvento>1</nSeqEvento><verEvento>1.00</verEvento>"
        '<detEvento versao="1.00"><descEvento>Cancelamento</descEvento>'
        "<nProt>125000000000001</nProt><xJust>Erro na emissao do documento fiscal</xJust>"
        "</detEvento></infEvento></evento>"
        '<retEvento versao="1.00"><infEvento><tpAmb>1</tpAmb><cOrgao>25</cOrgao><cStat>135</cStat>'
        f"<xMotivo>Evento registrado e vinculado a NF-e</xMotivo><chNFe>{chave}</chNFe>"
        f"<tpEvento>110111</tpEvento><nSeqEvento>1</nSeqEvento><dhRegEvento>{dh}</dhRegEvento>"
        "<nProt>125000000000002</nProt></infEvento></retEvento></procEventoNFe>"
    )


def construir_evento_410300(
    chave_compra: str, chave_referenciadora: str, cnpj_emitente: str, data: datetime, protocolo: str
) -> str:
    """Evento 410300 (NF-e referenciada) homologado (cStat 135, tpAmb 1). O
    chNFe do evento é a COMPRA citada; a nota que a cita (a devolução) vai na
    tag da chave referenciadora do detEvento (a primeira de
    TAGS_CHAVE_REFERENCIADORA do evento_parser). Cada protocolo gera um
    evento distinto, mesmo com o mesmo chNFe, tipo, sequência e cStat."""
    from app.parsers.evento_parser import TAGS_CHAVE_REFERENCIADORA

    tag = TAGS_CHAVE_REFERENCIADORA[0]
    dh = data.strftime("%Y-%m-%dT%H:%M:%S") + "-03:00"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<procEventoNFe versao="1.00" xmlns="{NS}"><evento versao="1.00">'
        f'<infEvento Id="ID410300{chave_compra}01"><cOrgao>25</cOrgao><tpAmb>1</tpAmb>'
        f"<CNPJ>{cnpj_emitente}</CNPJ><chNFe>{chave_compra}</chNFe><dhEvento>{dh}</dhEvento>"
        "<tpEvento>410300</tpEvento><nSeqEvento>1</nSeqEvento><verEvento>1.00</verEvento>"
        f'<detEvento versao="1.00"><descEvento>NF-e Referenciada</descEvento>'
        f"<{tag}>{chave_referenciadora}</{tag}></detEvento></infEvento></evento>"
        '<retEvento versao="1.00"><infEvento><tpAmb>1</tpAmb><cOrgao>25</cOrgao><cStat>135</cStat>'
        f"<xMotivo>Evento registrado e vinculado a NF-e</xMotivo><chNFe>{chave_compra}</chNFe>"
        f"<tpEvento>410300</tpEvento><nSeqEvento>1</nSeqEvento><dhRegEvento>{dh}</dhRegEvento>"
        f"<nProt>{protocolo}</nProt></infEvento></retEvento></procEventoNFe>"
    )
