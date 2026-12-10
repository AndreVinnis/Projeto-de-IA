import shutil
from pathlib import Path

import pytest

from datetime import datetime

from app.models.models import ClienteCaso, EventoNFe, ItemNota, Nota, NotaReferencia, TipoNota
from app.workers import tasks
from tests.fixtures.auditoria.gerar import construir_evento_410300
from app.scripts.reprocessar_campos_auditoria import reprocessar_campos_auditoria

FIXTURE = Path(__file__).parent / "fixtures" / "nfe_sem_namespace_completa.xml"
CHAVE = "25240812345678000199550010000004561234567895"


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    """UPLOAD_DIR de mentira: _caminho_xml_seguro só aceita arquivo dentro dele."""
    pasta = tmp_path / "uploads"
    pasta.mkdir()
    monkeypatch.setattr("app.api.routes_upload.UPLOAD_DIR", pasta)
    return pasta


def _caso(session, nome="Caso"):
    caso = ClienteCaso(nome_cliente=nome)
    session.add(caso)
    session.commit()
    return caso


def _nota_antiga(session, caso, chave, arquivo_origem):
    """Nota como era importada antes da Fase 0: sem nenhum campo novo."""
    nota = Nota(
        chave_acesso=chave,
        tipo=TipoNota.ENTRADA,
        cliente_caso_id=caso.id,
        arquivo_origem=str(arquivo_origem) if arquivo_origem else None,
    )
    session.add(nota)
    session.flush()
    session.add(ItemNota(nota_id=nota.id, numero_item=1, descricao_original="CARRE", unidade="CX"))
    session.add(ItemNota(nota_id=nota.id, numero_item=2, descricao_original="OUTRO", unidade="UN"))
    session.commit()
    return nota


def test_preenche_so_os_campos_novos_e_e_idempotente(db_session_factory, uploads):
    xml = uploads / "nota.xml"
    shutil.copy(FIXTURE, xml)
    session = db_session_factory()
    caso = _caso(session)
    nota = _nota_antiga(session, caso, CHAVE, xml)
    itens_antes = [i.id for i in session.query(ItemNota).order_by(ItemNota.id)]
    session.close()

    resultado = reprocessar_campos_auditoria()
    assert resultado["processadas"] == 1 and resultado["problemas"] == []
    assert resultado["casos_recalculados"] == [caso.id]
    # segunda rodada: nada muda nem duplica
    assert reprocessar_campos_auditoria()["processadas"] == 1

    session = db_session_factory()
    nota_db = session.get(Nota, nota.id)
    assert (nota_db.tp_nf, nota_db.fin_nfe, nota_db.modalidade_frete) == (0, 4, 0)
    assert nota_db.tem_transporte is True
    assert session.query(NotaReferencia).filter_by(nota_id=nota.id).count() == 2

    assert [i.id for i in session.query(ItemNota).order_by(ItemNota.id)] == itens_antes  # não recriou
    item1 = session.query(ItemNota).filter_by(nota_id=nota.id, numero_item=1).one()
    assert item1.cean == "7891234567895"
    assert item1.unidade_trib == "KG"
    assert str(item1.quantidade_trib) == "1000.0000"
    # campos que o script não toca continuam como estavam
    assert item1.descricao_original == "CARRE"
    assert item1.unidade == "CX"
    assert item1.marca is None
    assert nota_db.numero is None


def test_lista_notas_com_arquivo_ausente_ou_invalido(db_session_factory, uploads, capsys):
    xml_ruim = uploads / "ruim.xml"
    xml_ruim.write_text("<nfeProc><NFe>", encoding="utf-8")
    fora = uploads.parent / "fora_do_diretorio.xml"
    shutil.copy(FIXTURE, fora)

    session = db_session_factory()
    caso = _caso(session)
    sem_arquivo = _nota_antiga(session, caso, "1" * 44, None)
    arquivo_sumiu = _nota_antiga(session, caso, "2" * 44, uploads / "sumiu.xml")
    nao_parseia = _nota_antiga(session, caso, "3" * 44, xml_ruim)
    fora_do_dir = _nota_antiga(session, caso, "4" * 44, fora)
    session.close()

    resultado = reprocessar_campos_auditoria()

    assert resultado["processadas"] == 0
    ids_com_problema = {nota_id for nota_id, _, _ in resultado["problemas"]}
    assert ids_com_problema == {sem_arquivo.id, arquivo_sumiu.id, nao_parseia.id, fora_do_dir.id}

    session = db_session_factory()
    assert session.get(Nota, nao_parseia.id).tp_nf is None


def test_chave_do_xml_diferente_da_nota_vai_para_problemas(db_session_factory, uploads):
    xml = uploads / "nota.xml"
    shutil.copy(FIXTURE, xml)
    session = db_session_factory()
    caso = _caso(session)
    nota = _nota_antiga(session, caso, "9" * 44, xml)  # XML é de outra chave
    session.close()

    resultado = reprocessar_campos_auditoria()

    assert resultado["processadas"] == 0
    assert resultado["problemas"][0][0] == nota.id
    session = db_session_factory()
    assert session.get(Nota, nota.id).tp_nf is None


def test_filtra_por_cliente_caso_id(db_session_factory, uploads):
    xml_a = uploads / "a.xml"
    xml_b = uploads / "b.xml"
    shutil.copy(FIXTURE, xml_a)
    shutil.copy(FIXTURE, xml_b)
    session = db_session_factory()
    caso_a = _caso(session, "A")
    caso_b = _caso(session, "B")
    nota_a = _nota_antiga(session, caso_a, CHAVE, xml_a)
    nota_b = _nota_antiga(session, caso_b, "5" * 44, xml_b)
    session.close()

    resultado = reprocessar_campos_auditoria(cliente_caso_id=caso_a.id)

    assert resultado["processadas"] == 1
    session = db_session_factory()
    assert session.get(Nota, nota_a.id).tp_nf == 0
    assert session.get(Nota, nota_b.id).tp_nf is None


def test_enfileira_recalculo_dos_casos_tocados_e_respeita_sem_recalcular(db_session_factory, uploads):
    xml_a, xml_b = uploads / "a.xml", uploads / "b.xml"
    shutil.copy(FIXTURE, xml_a)
    shutil.copy(FIXTURE, xml_b)
    session = db_session_factory()
    caso_a, caso_b = _caso(session, "A"), _caso(session, "B")
    _nota_antiga(session, caso_a, CHAVE, xml_a)
    _nota_antiga(session, caso_b, "5" * 44, uploads / "sumiu.xml")  # não relida: caso B não é tocado
    session.close()

    resultado = reprocessar_campos_auditoria()
    assert resultado["casos_recalculados"] == [caso_a.id]
    tasks.recalcular_contagem_caso.delay.assert_called_once_with(caso_a.id)

    tasks.recalcular_contagem_caso.delay.reset_mock()
    resultado = reprocessar_campos_auditoria(recalcular=False)
    assert resultado["casos_recalculados"] == []
    tasks.recalcular_contagem_caso.delay.assert_not_called()


def _evento_410300(session, caso, uploads, nome, chave_compra, chave_dev, protocolo, referenciadora=""):
    xml = uploads / nome
    xml.write_text(
        construir_evento_410300(chave_compra, chave_dev, "22033044000150", datetime(2021, 8, 21), protocolo),
        encoding="utf-8",
    )
    evento = EventoNFe(
        cliente_caso_id=caso.id, chave_acesso=chave_compra, tipo_evento="410300", numero_sequencia=1,
        cstat="135", protocolo=protocolo, chave_referenciadora=referenciadora, arquivo_origem=str(xml),
    )
    session.add(evento)
    session.commit()
    return evento


def test_preenche_chave_referenciadora_de_410300_gravado_vazio(db_session_factory, uploads):
    session = db_session_factory()
    caso = _caso(session)
    compra, dev = "1" * 44, "2" * 44
    evento = _evento_410300(session, caso, uploads, "ev.xml", compra, dev, "135000000000001")
    session.close()

    resultado = reprocessar_campos_auditoria()

    assert resultado["eventos_atualizados"] == 1
    assert resultado["eventos_duplicados"] == [] and resultado["eventos_problemas"] == []
    assert resultado["casos_recalculados"] == [caso.id]
    session = db_session_factory()
    assert session.get(EventoNFe, evento.id).chave_referenciadora == dev
    # idempotente: nada mais a preencher
    assert reprocessar_campos_auditoria()["eventos_atualizados"] == 0


def test_410300_duplicado_de_linha_ja_preenchida_so_e_reportado(db_session_factory, uploads):
    session = db_session_factory()
    caso = _caso(session)
    compra, dev = "1" * 44, "2" * 44
    antigo = _evento_410300(session, caso, uploads, "ev_antigo.xml", compra, dev, "135000000000001")
    novo = _evento_410300(session, caso, uploads, "ev_novo.xml", compra, dev, "135000000000001", referenciadora=dev)
    session.close()

    resultado = reprocessar_campos_auditoria()

    assert resultado["eventos_atualizados"] == 0
    assert resultado["eventos_duplicados"] == [(antigo.id, compra, "135000000000001")]
    session = db_session_factory()
    assert session.get(EventoNFe, antigo.id).chave_referenciadora == ""  # não alterou nem apagou
    assert session.get(EventoNFe, novo.id) is not None


def test_410300_com_arquivo_ausente_vai_para_problemas(db_session_factory, uploads):
    session = db_session_factory()
    caso = _caso(session)
    evento = EventoNFe(
        cliente_caso_id=caso.id, chave_acesso="1" * 44, tipo_evento="410300", numero_sequencia=1,
        cstat="135", protocolo="1", chave_referenciadora="", arquivo_origem=str(uploads / "sumiu.xml"),
    )
    session.add(evento)
    session.commit()
    session.close()

    resultado = reprocessar_campos_auditoria()

    assert [e[0] for e in resultado["eventos_problemas"]] == [evento.id]
    assert resultado["eventos_atualizados"] == 0


# ---------------------------------- chave_documento e cancelamento retroativo


def _xml_evento_transporte(chave, tipo, chave_cte):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<procEventoNFe versao="1.00" xmlns="http://www.portalfiscal.inf.br/nfe"><evento versao="1.00">'
        f'<infEvento Id="ID{tipo}{chave}01"><tpAmb>1</tpAmb><chNFe>{chave}</chNFe>'
        f"<dhEvento>2021-08-21T10:00:00-03:00</dhEvento><tpEvento>{tipo}</tpEvento><nSeqEvento>1</nSeqEvento>"
        f'<detEvento versao="1.00"><descEvento>CT-e</descEvento><chCTe>{chave_cte}</chCTe></detEvento>'
        "</infEvento></evento></procEventoNFe>"
    )


def test_preenche_chave_documento_dos_eventos_antigos(db_session_factory, uploads):
    session = db_session_factory()
    caso = _caso(session)
    chave, cte = "1" * 44, "4" * 44
    arquivo = uploads / "ev610600.xml"
    arquivo.write_text(_xml_evento_transporte(chave, "610600", cte), encoding="utf-8")
    sem_chave = uploads / "ev610601.xml"
    sem_chave.write_text(_xml_evento_transporte(chave, "610601", "123").replace("<chCTe>123</chCTe>", ""),
                         encoding="utf-8")
    ev = EventoNFe(cliente_caso_id=caso.id, chave_acesso=chave, tipo_evento="610600", cstat="135",
                   protocolo="1", arquivo_origem=str(arquivo))
    ev_sem = EventoNFe(cliente_caso_id=caso.id, chave_acesso=chave, tipo_evento="610601", cstat="135",
                       protocolo="2", arquivo_origem=str(sem_chave))
    session.add_all([ev, ev_sem])
    session.commit()
    session.close()

    resultado = reprocessar_campos_auditoria()

    assert resultado["eventos_documento_atualizados"] == 1
    assert resultado["eventos_documento_problemas"] == []
    assert resultado["casos_recalculados"] == [caso.id]
    session = db_session_factory()
    assert session.get(EventoNFe, ev.id).chave_documento == cte
    assert session.get(EventoNFe, ev_sem.id).chave_documento is None  # o XML não traz a chave
    # idempotente
    assert reprocessar_campos_auditoria()["eventos_documento_atualizados"] == 0


def test_aplica_cancelamento_110112_ja_gravado_sem_efeito(db_session_factory, uploads):
    session = db_session_factory()
    caso = _caso(session)
    nota = _nota_antiga(session, caso, "5" * 44, None)
    session.add(EventoNFe(cliente_caso_id=caso.id, chave_acesso=nota.chave_acesso, tipo_evento="110112",
                          cstat="135", tp_amb="1", protocolo="1", aplicado=True, nota_id=nota.id,
                          data_evento=datetime(2021, 8, 9)))
    session.commit()
    session.close()

    resultado = reprocessar_campos_auditoria()

    assert resultado["cancelamentos_retroativos"] == 1
    assert resultado["casos_recalculados"] == [caso.id]
    session = db_session_factory()
    assert session.get(Nota, nota.id).situacao.value == "cancelada"
    assert reprocessar_campos_auditoria()["cancelamentos_retroativos"] == 0
