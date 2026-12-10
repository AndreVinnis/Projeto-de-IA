from decimal import Decimal
from pathlib import Path

from app.parsers.nfe_parser import NFeParseError, classificar_tipo, parse_nfe_xml

FIXTURE = Path(__file__).parent / "fixtures" / "nfe_exemplo.xml"


def test_parse_nfe_basico():
    nota = parse_nfe_xml(FIXTURE)

    assert nota.chave_acesso == "35240512345678000199550010000001231234567890"
    assert nota.numero == "123"
    assert nota.emitente_cnpj == "12345678000199"
    assert nota.destinatario_cnpj == "98765432000188"
    assert nota.valor_total == 415
    assert len(nota.itens) == 2

    item1 = nota.itens[0]
    assert item1.descricao_original == "ARROZ TIO JOAO 5KG"
    assert item1.ncm == "10063021"
    assert item1.quantidade == 10
    assert item1.valor_total == 255


def test_classificar_tipo_entrada():
    nota = parse_nfe_xml(FIXTURE)
    assert classificar_tipo(nota, "98765432000188") == "entrada"


def test_classificar_tipo_saida():
    nota = parse_nfe_xml(FIXTURE)
    assert classificar_tipo(nota, "12345678000199") == "saida"


def test_parse_nfe_sem_namespace_default(tmp_path):
    """Alguns exportadores de terceiros remontam o XML e descartam o
    xmlns default do nfeProc/NFe, mesmo as tags existindo -- o parser
    precisa cair para busca sem namespace nesse caso."""
    xml_sem_namespace = """<?xml version="1.0" encoding="UTF-8"?>
<nfeProc versao="4.00">
  <NFe>
    <infNFe Id="NFe35240512345678000199550010000001231234567890" versao="4.00">
      <ide>
        <nNF>123</nNF>
        <serie>1</serie>
        <dhEmi>2024-05-10T14:32:10-03:00</dhEmi>
      </ide>
      <emit>
        <CNPJ>12345678000199</CNPJ>
        <xNome>FORNECEDOR EXEMPLO LTDA</xNome>
      </emit>
      <dest>
        <CNPJ>98765432000188</CNPJ>
        <xNome>CLIENTE EXEMPLO LTDA</xNome>
      </dest>
      <det nItem="1">
        <prod>
          <cProd>001</cProd>
          <xProd>ARROZ TIO JOAO 5KG</xProd>
          <NCM>10063021</NCM>
          <CFOP>5102</CFOP>
          <uCom>UN</uCom>
          <qCom>10.0000</qCom>
          <vUnCom>25.5000</vUnCom>
          <vProd>255.00</vProd>
        </prod>
      </det>
      <total>
        <ICMSTot>
          <vNF>255.00</vNF>
        </ICMSTot>
      </total>
    </infNFe>
  </NFe>
</nfeProc>
"""
    xml_path = tmp_path / "sem_namespace.xml"
    xml_path.write_text(xml_sem_namespace, encoding="utf-8")

    nota = parse_nfe_xml(xml_path)

    assert nota.chave_acesso == "35240512345678000199550010000001231234567890"
    assert nota.numero == "123"
    assert nota.emitente_cnpj == "12345678000199"
    assert nota.destinatario_cnpj == "98765432000188"
    assert nota.valor_total == Decimal("255.00")
    assert len(nota.itens) == 1
    assert nota.itens[0].descricao_original == "ARROZ TIO JOAO 5KG"


def test_parse_bloqueia_entidade_externa_xxe(tmp_path):
    """XML com DOCTYPE/ENTITY tentando ler um arquivo local (XXE) não deve
    vazar o conteúdo desse arquivo para o resultado do parsing."""
    segredo = tmp_path / "segredo.txt"
    segredo.write_text("CONTEUDO_SECRETO_XXE")

    xml_malicioso = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE nfeProc [
  <!ENTITY xxe SYSTEM "file://{segredo.as_posix()}">
]>
<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe">
  <NFe>
    <infNFe Id="NFe35240512345678000199550010000001231234567890" versao="4.00">
      <ide>
        <nNF>123</nNF>
        <serie>1</serie>
        <dhEmi>2024-05-10T14:32:10-03:00</dhEmi>
      </ide>
      <emit>
        <CNPJ>12345678000199</CNPJ>
        <xNome>FORNECEDOR EXEMPLO LTDA</xNome>
      </emit>
      <dest>
        <CNPJ>98765432000188</CNPJ>
        <xNome>&xxe;</xNome>
      </dest>
      <det nItem="1">
        <prod>
          <cProd>001</cProd>
          <xProd>ARROZ TIO JOAO 5KG</xProd>
          <NCM>10063021</NCM>
          <CFOP>5102</CFOP>
          <uCom>UN</uCom>
          <qCom>10.0000</qCom>
          <vUnCom>25.5000</vUnCom>
          <vProd>255.00</vProd>
        </prod>
      </det>
      <total>
        <ICMSTot>
          <vNF>255.00</vNF>
        </ICMSTot>
      </total>
    </infNFe>
  </NFe>
</nfeProc>
"""
    xml_path = tmp_path / "malicioso.xml"
    xml_path.write_text(xml_malicioso, encoding="utf-8")

    try:
        nota = parse_nfe_xml(xml_path)
    except NFeParseError:
        return  # bloquear com erro de parsing também é um resultado aceitável

    campos = [nota.destinatario_nome, nota.emitente_nome, nota.numero, nota.serie]
    assert all(campo is None or "CONTEUDO_SECRETO_XXE" not in campo for campo in campos)


FIXTURE_SEM_NS_COMPLETA = Path(__file__).parent / "fixtures" / "nfe_sem_namespace_completa.xml"
FIXTURE_COMPLETA = Path(__file__).parent / "fixtures" / "nfe_completa_exemplo.xml"


def test_parse_nfe_completa_sem_namespace_extrai_campos_de_auditoria():
    nota = parse_nfe_xml(FIXTURE_SEM_NS_COMPLETA)

    assert nota.chave_acesso == "25240812345678000199550010000004561234567895"
    assert nota.tp_nf == 0
    assert nota.fin_nfe == 4
    assert nota.natureza_operacao == "DEVOLUCAO DE COMPRA PARA COMERCIALIZACAO"
    assert nota.modalidade_frete == 0
    assert nota.tem_transporte is True
    assert nota.chaves_referenciadas == [
        "25240699999999000199550010000000111111111111",
        "25240699999999000199550010000000222222222222",
    ]

    carre = nota.itens[0]
    assert carre.cean == "7891234567895"
    assert carre.cean_trib == "SEM GTIN"  # como veio; a limpeza é de contagem/gtin.py
    assert carre.unidade == "CX"
    assert carre.quantidade == Decimal("50")
    assert carre.unidade_trib == "KG"
    assert carre.quantidade_trib == Decimal("1000.0000")
    assert isinstance(carre.quantidade_trib, Decimal)


def test_parse_nfe_campos_de_auditoria_ausentes_ficam_none():
    nota = parse_nfe_xml(FIXTURE_SEM_NS_COMPLETA)
    item_sem_campos = nota.itens[1]
    assert item_sem_campos.cean is None
    assert item_sem_campos.cean_trib is None
    assert item_sem_campos.unidade_trib is None
    assert item_sem_campos.quantidade_trib is None

    # fixture mínima: sem ide/tpNF, sem transp, sem NFref
    minima = parse_nfe_xml(FIXTURE)
    assert minima.fin_nfe is None
    assert minima.natureza_operacao is None
    assert minima.modalidade_frete is None
    assert minima.tem_transporte is None
    assert minima.chaves_referenciadas == []


def test_parse_nfe_completa_com_namespace_extrai_campos_de_auditoria():
    nota = parse_nfe_xml(FIXTURE_COMPLETA)
    assert nota.tp_nf == 1
    assert nota.fin_nfe == 1
    assert nota.natureza_operacao == "VENDA DE MERCADORIA"
    assert nota.itens[0].cean == "SEM GTIN"
    assert nota.itens[0].unidade_trib == "UN"
    assert nota.itens[0].quantidade_trib == Decimal("10")


def test_parse_nfe_transp_sem_transportador_nem_veiculo(tmp_path):
    xml = FIXTURE_SEM_NS_COMPLETA.read_text(encoding="utf-8")
    inicio = xml.index("<transporta>")
    fim = xml.index("</veicTransp>") + len("</veicTransp>")
    xml_path = tmp_path / "sem_transportador.xml"
    xml_path.write_text(xml[:inicio] + xml[fim:], encoding="utf-8")

    nota = parse_nfe_xml(xml_path)

    assert nota.tem_transporte is False
    assert nota.modalidade_frete == 0


def test_parse_nfe_reboque_conta_como_transporte(tmp_path):
    xml = FIXTURE_SEM_NS_COMPLETA.read_text(encoding="utf-8")
    inicio = xml.index("<transporta>")
    fim = xml.index("</veicTransp>") + len("</veicTransp>")
    xml_path = tmp_path / "reboque.xml"
    xml_path.write_text(
        xml[:inicio] + "<reboque><placa>XYZ9A87</placa></reboque>" + xml[fim:], encoding="utf-8"
    )

    assert parse_nfe_xml(xml_path).tem_transporte is True
