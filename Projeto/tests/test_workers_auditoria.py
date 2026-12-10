"""
Fase 0 (auditoria da contagem): o worker grava os campos novos da nota/item,
as referências (refNFe), o protocolo/chave referenciadora dos eventos e
explica em ArquivoLote.motivo_erro o que aconteceu com DUPLICADO e EVENTO.
"""

from pathlib import Path

from app.models.models import (
    ArquivoLote,
    EventoNFe,
    ItemNota,
    Lote,
    Nota,
    NotaReferencia,
    SituacaoNota,
    StatusProcessamento,
)
from app.workers.tasks import processar_xml_nfe
from tests.test_workers_processar_evento import (
    CHAVE,
    CNPJ_CLIENTE,
    XML_NOTA_TEMPLATE,
    _criar_arquivo_lote,
    _criar_caso,
    _criar_lote,
    _criar_usuario,
    _xml_evento_cancelamento,
)
from tests.test_workers_processar_xml_nfe import XML_TEMPLATE

FIXTURE_COMPLETA = Path(__file__).parent / "fixtures" / "nfe_sem_namespace_completa.xml"
CHAVE_REFERENCIADORA = "35240699999999000199550010000009991234567891"


def _xml_evento_410300(chave, protocolo, chave_referenciadora=CHAVE_REFERENCIADORA):
    """410300 da mesma chave com protocolos diferentes: mesmo tipo, sequência 1
    e cStat 135 -- o caso que a unique antiga confundia com duplicado."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<procEventoNFe versao="1.00" xmlns="http://www.portalfiscal.inf.br/nfe">
  <evento versao="1.00">
    <infEvento Id="ID410300{chave}001">
      <tpAmb>1</tpAmb>
      <chNFe>{chave}</chNFe>
      <dhEvento>2024-05-15T10:00:00-03:00</dhEvento>
      <tpEvento>410300</tpEvento>
      <nSeqEvento>1</nSeqEvento>
      <detEvento versao="1.00">
        <descEvento>NF-e Referenciada</descEvento>
        <chNFeRefte>{chave_referenciadora}</chNFeRefte>
      </detEvento>
    </infEvento>
  </evento>
  <retEvento versao="1.00">
    <infEvento>
      <tpAmb>1</tpAmb>
      <cStat>135</cStat>
      <xMotivo>Evento registrado e vinculado a NF-e</xMotivo>
      <chNFe>{chave}</chNFe>
      <tpEvento>410300</tpEvento>
      <nSeqEvento>1</nSeqEvento>
      <nProt>{protocolo}</nProt>
    </infEvento>
  </retEvento>
</procEventoNFe>
"""


def _preparar(db_session_factory, lote_id, nomes, nome_caso="Cliente Teste"):
    session = db_session_factory()
    caso = _criar_caso(session, nome_caso)
    usuario = _criar_usuario(session, f"{lote_id}@x.com")
    lote = _criar_lote(session, caso.id, usuario.id, lote_id)
    arquivos = [_criar_arquivo_lote(session, lote.id, nome) for nome in nomes]
    session.close()
    return caso, arquivos


def test_processar_xml_grava_campos_de_auditoria_e_referencias(db_session_factory):
    caso, (arquivo,) = _preparar(db_session_factory, "lote-auditoria", ["nota.xml"])

    resultado = processar_xml_nfe(str(FIXTURE_COMPLETA), CNPJ_CLIENTE, caso.id, arquivo.id)
    assert resultado["status"] == "ok"

    session = db_session_factory()
    nota = session.query(Nota).one()
    assert (nota.tp_nf, nota.fin_nfe, nota.modalidade_frete) == (0, 4, 0)
    assert nota.natureza_operacao == "DEVOLUCAO DE COMPRA PARA COMERCIALIZACAO"
    assert nota.tem_transporte is True

    referencias = {
        r.chave_referenciada for r in session.query(NotaReferencia).filter_by(nota_id=nota.id)
    }
    assert referencias == {
        "25240699999999000199550010000000111111111111",
        "25240699999999000199550010000000222222222222",
    }

    carre = session.query(ItemNota).filter_by(nota_id=nota.id, numero_item=1).one()
    assert carre.cean == "7891234567895"
    assert carre.cean_trib == "SEM GTIN"
    assert carre.unidade_trib == "KG"
    assert str(carre.quantidade_trib) == "1000.0000"
    sem_campos = session.query(ItemNota).filter_by(nota_id=nota.id, numero_item=2).one()
    assert sem_campos.cean is None and sem_campos.quantidade_trib is None


def test_nota_sem_campos_novos_no_xml_grava_none(db_session_factory, tmp_path):
    caso, (arquivo,) = _preparar(db_session_factory, "lote-minimo", ["nota.xml"])
    xml_path = tmp_path / "nota.xml"
    xml_path.write_text(XML_TEMPLATE.format(chave="4" * 44), encoding="utf-8")

    processar_xml_nfe(str(xml_path), CNPJ_CLIENTE, caso.id, arquivo.id)

    session = db_session_factory()
    nota = session.query(Nota).one()
    assert nota.tp_nf is None and nota.fin_nfe is None and nota.tem_transporte is None
    assert session.query(NotaReferencia).count() == 0


def test_duplicado_de_nota_diz_qual_nota_e_caso_ja_tinham_a_chave(db_session_factory, tmp_path):
    session = db_session_factory()
    caso_a = _criar_caso(session, "Caso A")
    caso_b = _criar_caso(session, "Caso B")
    usuario = _criar_usuario(session)
    lote_a = _criar_lote(session, caso_a.id, usuario.id, "lote-a")
    lote_b = _criar_lote(session, caso_b.id, usuario.id, "lote-b")
    arquivo_a = _criar_arquivo_lote(session, lote_a.id)
    arquivo_b = _criar_arquivo_lote(session, lote_b.id)
    session.close()

    xml_path = tmp_path / "nota.xml"
    xml_path.write_text(XML_TEMPLATE.format(chave="3" * 44), encoding="utf-8")
    processar_xml_nfe(str(xml_path), CNPJ_CLIENTE, caso_a.id, arquivo_a.id)
    processar_xml_nfe(str(xml_path), CNPJ_CLIENTE, caso_b.id, arquivo_b.id)

    session = db_session_factory()
    nota = session.query(Nota).one()
    duplicado = session.get(ArquivoLote, arquivo_b.id)
    assert duplicado.status == StatusProcessamento.DUPLICADO
    assert duplicado.motivo_erro == f"Chave já importada (nota id {nota.id}, caso {caso_a.id})"
    assert session.get(ArquivoLote, arquivo_a.id).motivo_erro is None


def test_dois_410300_com_protocolos_diferentes_sao_gravados(db_session_factory, tmp_path):
    caso, (a1, a2) = _preparar(db_session_factory, "lote-410300", ["e1.xml", "e2.xml"])

    ev1 = tmp_path / "e1.xml"
    ev1.write_text(_xml_evento_410300(CHAVE, "135240000000001"), encoding="utf-8")
    ev2 = tmp_path / "e2.xml"
    ev2.write_text(
        _xml_evento_410300(CHAVE, "135240000000002", "35240699999999000199550010000008881234567892"),
        encoding="utf-8",
    )

    assert processar_xml_nfe(str(ev1), CNPJ_CLIENTE, caso.id, a1.id)["status"] == "evento"
    assert processar_xml_nfe(str(ev2), CNPJ_CLIENTE, caso.id, a2.id)["status"] == "evento"

    session = db_session_factory()
    eventos = session.query(EventoNFe).filter_by(chave_acesso=CHAVE).order_by(EventoNFe.id).all()
    assert [e.protocolo for e in eventos] == ["135240000000001", "135240000000002"]
    assert eventos[0].chave_referenciadora == CHAVE_REFERENCIADORA
    assert eventos[1].chave_referenciadora.endswith("8881234567892")
    assert session.get(ArquivoLote, a1.id).status == StatusProcessamento.EVENTO
    assert session.get(ArquivoLote, a2.id).status == StatusProcessamento.EVENTO
    assert (
        session.get(ArquivoLote, a1.id).motivo_erro
        == f"Evento 410300 (NF-e referenciada por {CHAVE_REFERENCIADORA}) registrado"
    )


def test_410300_reenviado_igual_vira_duplicado_com_motivo(db_session_factory, tmp_path):
    caso, (a1, a2) = _preparar(db_session_factory, "lote-410300-dup", ["e1.xml", "e2.xml"])
    ev = tmp_path / "e.xml"
    ev.write_text(_xml_evento_410300(CHAVE, "135240000000001"), encoding="utf-8")

    processar_xml_nfe(str(ev), CNPJ_CLIENTE, caso.id, a1.id)
    r2 = processar_xml_nfe(str(ev), CNPJ_CLIENTE, caso.id, a2.id)
    assert r2["status"] == "ja_existente"

    session = db_session_factory()
    assert session.query(EventoNFe).filter_by(chave_acesso=CHAVE).count() == 1
    arquivo_2 = session.get(ArquivoLote, a2.id)
    assert arquivo_2.status == StatusProcessamento.DUPLICADO
    assert arquivo_2.motivo_erro == (
        f"Evento já importado (tipo 410300, chave {CHAVE}, protocolo 135240000000001)"
    )


def test_evento_sem_protocolo_grava_string_vazia(db_session_factory, tmp_path):
    caso, (a1,) = _preparar(db_session_factory, "lote-sem-prot", ["e.xml"])
    ev = tmp_path / "e.xml"
    ev.write_text(_xml_evento_cancelamento(CHAVE, com_ret_evento=False), encoding="utf-8")

    processar_xml_nfe(str(ev), CNPJ_CLIENTE, caso.id, a1.id)

    session = db_session_factory()
    evento = session.query(EventoNFe).filter_by(chave_acesso=CHAVE).one()
    assert evento.protocolo == ""
    assert evento.chave_referenciadora == ""


def test_motivo_do_cancelamento_aguardando_nota_e_depois_aplicado(db_session_factory, tmp_path):
    caso, (a_ev, a_nota, a_ev2) = _preparar(
        db_session_factory, "lote-motivo-cancel", ["ev.xml", "nota.xml", "ev2.xml"]
    )

    ev = tmp_path / "ev.xml"
    ev.write_text(_xml_evento_cancelamento(CHAVE), encoding="utf-8")
    processar_xml_nfe(str(ev), CNPJ_CLIENTE, caso.id, a_ev.id)

    session = db_session_factory()
    assert session.get(ArquivoLote, a_ev.id).motivo_erro == "Evento 110111 registrado, aguardando nota"
    session.close()

    nota = tmp_path / "nota.xml"
    nota.write_text(XML_NOTA_TEMPLATE.format(chave=CHAVE), encoding="utf-8")
    processar_xml_nfe(str(nota), CNPJ_CLIENTE, caso.id, a_nota.id)

    # um segundo cancelamento (outra sequência) com a nota já importada
    ev2 = tmp_path / "ev2.xml"
    ev2.write_text(_xml_evento_cancelamento(CHAVE, n_seq=2), encoding="utf-8")
    processar_xml_nfe(str(ev2), CNPJ_CLIENTE, caso.id, a_ev2.id)

    session = db_session_factory()
    nota_db = session.query(Nota).filter_by(chave_acesso=CHAVE).one()
    assert nota_db.situacao == SituacaoNota.CANCELADA
    assert (
        session.get(ArquivoLote, a_ev2.id).motivo_erro
        == f"Evento 110111 (Cancelamento) aplicado à nota id {nota_db.id}"
    )


def test_motivo_do_evento_rejeitado_nao_diz_que_cancelou(db_session_factory, tmp_path):
    caso, (a_nota, a_ev) = _preparar(db_session_factory, "lote-motivo-rej", ["nota.xml", "ev.xml"])
    nota = tmp_path / "nota.xml"
    nota.write_text(XML_NOTA_TEMPLATE.format(chave=CHAVE), encoding="utf-8")
    processar_xml_nfe(str(nota), CNPJ_CLIENTE, caso.id, a_nota.id)
    ev = tmp_path / "ev.xml"
    ev.write_text(_xml_evento_cancelamento(CHAVE, cstat="573"), encoding="utf-8")
    processar_xml_nfe(str(ev), CNPJ_CLIENTE, caso.id, a_ev.id)

    session = db_session_factory()
    motivo = session.get(ArquivoLote, a_ev.id).motivo_erro
    assert "sem efeito" in motivo and "573" in motivo
    assert session.query(Nota).filter_by(chave_acesso=CHAVE).one().situacao == SituacaoNota.AUTORIZADA


def test_motivo_de_evento_duplicado_de_cancelamento(db_session_factory, tmp_path):
    caso, (a1, a2) = _preparar(db_session_factory, "lote-motivo-dup", ["e1.xml", "e2.xml"])
    ev = tmp_path / "ev.xml"
    ev.write_text(_xml_evento_cancelamento(CHAVE), encoding="utf-8")
    processar_xml_nfe(str(ev), CNPJ_CLIENTE, caso.id, a1.id)
    processar_xml_nfe(str(ev), CNPJ_CLIENTE, caso.id, a2.id)

    session = db_session_factory()
    assert session.get(ArquivoLote, a2.id).motivo_erro == (
        f"Evento já importado (tipo 110111, chave {CHAVE}, protocolo 135240000000001)"
    )
