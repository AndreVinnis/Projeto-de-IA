"""
B4: o evento 410300 (NF-e referenciada) liga a devolução à compra quando a
devolução não traz refNFe (ou o refNFe não aponta compra importada). A chave do
evento é a compra citada; a chave referenciadora é a devolução.

Ponta a ponta: os XML de nota e de evento passam pelo worker
(`processar_xml_nfe`), depois o motor recalcula a contagem.
"""

import json
from datetime import datetime
from decimal import Decimal

from app.contagem.motor import recalcular_contagem
from app.models.models import (
    ArquivoLote,
    ClienteCaso,
    ContagemItem,
    EventoNFe,
    ItemNota,
    Lote,
    Nota,
    RoleUsuario,
    StatusCadastro,
    Usuario,
)
from app.workers.tasks import processar_xml_nfe
from tests.fixtures.auditoria.gerar import (
    ItemXml,
    NotaXml,
    Parte,
    cnpj_valido,
    construir_evento_410300,
    construir_nfe,
)

D = Decimal

CLIENTE = Parte(cnpj_valido("112223330001"), "DISTRIBUIDORA DE FRIOS ESPERANCA")
FORNECEDOR = Parte(cnpj_valido("220330440001"), "NUTRI MAIS ALIMENTOS LTDA")
OUTRO = Parte(cnpj_valido("330440550001"), "FRIGORIFICO BOA SERRA LTDA")

PROTOCOLO_1 = "135240000000001"
PROTOCOLO_2 = "135240000000002"


def dia(mes, d, ano=2021):
    return datetime(ano, mes, d, 10, 0, 0)


def _item(qtd, cfop="5102"):
    return ItemXml("CAL18", "LINGUICA CALABRESA PERDIGAO", cfop, "KG", D(qtd), D(qtd) * D("20"))


def _compra(emitente=FORNECEDOR, numero=1000, qtd=100):
    return NotaXml(emitente=emitente, destinatario=CLIENTE, data=dia(8, 1), numero=numero, itens=[_item(qtd)])


def _devolucao(numero, qtd, refs=(), emitente=FORNECEDOR):
    return NotaXml(
        emitente=emitente, destinatario=CLIENTE, data=dia(8, 20), numero=numero, itens=[_item(qtd, "1202")],
        tp_nf=0, fin_nfe=4, nat_op="DEVOL VENDA", refs=list(refs), transporte=True,
    )


def _importar(db_session_factory, tmp_path, arquivos):
    """arquivos: lista de (nome, xml) na ordem de importação."""
    session = db_session_factory()
    caso = ClienteCaso(nome_cliente=CLIENTE.nome, cnpj_cliente=CLIENTE.cnpj)
    usuario = Usuario(nome="Adv", email="adv410300@x.com", hashed_password="x", role=RoleUsuario.COMUM,
                      status_cadastro=StatusCadastro.APROVADO, is_active=True)
    session.add_all([caso, usuario])
    session.commit()
    lote = Lote(id="lote-410300-motor", cliente_caso_id=caso.id, cnpj_cliente=CLIENTE.cnpj,
                total_arquivos=0, criado_por_usuario_id=usuario.id)
    session.add(lote)
    session.commit()
    for indice, (nome, xml) in enumerate(arquivos):
        caminho = tmp_path / f"{indice:02d}_{nome}.xml"
        caminho.write_text(xml, encoding="utf-8")
        arquivo = ArquivoLote(lote_id=lote.id, nome_arquivo=caminho.name)
        session.add(arquivo)
        session.commit()
        resultado = processar_xml_nfe(str(caminho), CLIENTE.cnpj, caso.id, arquivo.id)
        assert resultado["status"] in ("ok", "evento"), (nome, resultado)
    return session, caso


def _contagem_da_nota(session, numero):
    session.expire_all()
    nota = session.query(Nota).filter_by(numero=str(numero)).one()
    item = session.query(ItemNota).filter_by(nota_id=nota.id).one()
    return item, session.get(ContagemItem, item.id)


def test_devolucao_sem_nfref_com_evento_410300_vira_devolucao_descontada(db_session_factory, tmp_path):
    compra, dev = _compra(), _devolucao(2000, 30)
    chave_compra, xml_compra = construir_nfe(compra)
    chave_dev, xml_dev = construir_nfe(dev)
    evento = construir_evento_410300(chave_compra, chave_dev, FORNECEDOR.cnpj, dia(8, 21), PROTOCOLO_1)

    session, caso = _importar(
        db_session_factory, tmp_path, [("compra", xml_compra), ("devolucao", xml_dev), ("evento", evento)]
    )
    ev = session.query(EventoNFe).one()
    assert (ev.tipo_evento, ev.chave_acesso, ev.chave_referenciadora) == ("410300", chave_compra, chave_dev)

    recalcular_contagem(session, caso.id)
    session.commit()

    item_compra, _ = _contagem_da_nota(session, 1000)
    _, c = _contagem_da_nota(session, 2000)
    assert c.situacao == "devolucao_descontada"
    assert c.quantidade_descontada == D("30")
    assert c.item_compra_id == item_compra.id
    assert f"compra ligada pelo evento 410300 (protocolo {PROTOCOLO_1})" in json.loads(c.alertas)


def test_sem_evento_a_devolucao_sem_nfref_continua_fora(db_session_factory, tmp_path):
    _, xml_compra = construir_nfe(_compra())
    _, xml_dev = construir_nfe(_devolucao(2000, 30))
    session, caso = _importar(db_session_factory, tmp_path, [("compra", xml_compra), ("devolucao", xml_dev)])
    recalcular_contagem(session, caso.id)
    session.commit()
    _, c = _contagem_da_nota(session, 2000)
    assert (c.situacao, c.motivo) == ("fora", "devolução sem refNFe")


def test_dois_410300_da_mesma_compra_ligam_cada_devolucao_ao_seu_protocolo(db_session_factory, tmp_path):
    compra = _compra(qtd=100)
    dev_a, dev_b = _devolucao(2001, 30), _devolucao(2002, 20)
    chave_compra, xml_compra = construir_nfe(compra)
    chave_a, xml_a = construir_nfe(dev_a)
    chave_b, xml_b = construir_nfe(dev_b)
    # mesmo chNFe (a compra), tipo, sequência e cStat; só o protocolo muda
    ev_a = construir_evento_410300(chave_compra, chave_a, FORNECEDOR.cnpj, dia(8, 21), PROTOCOLO_1)
    ev_b = construir_evento_410300(chave_compra, chave_b, FORNECEDOR.cnpj, dia(8, 22), PROTOCOLO_2)

    # devoluções e eventos chegam antes da compra
    session, caso = _importar(
        db_session_factory,
        tmp_path,
        [("dev_a", xml_a), ("dev_b", xml_b), ("ev_b", ev_b), ("ev_a", ev_a), ("compra", xml_compra)],
    )
    assert sorted(e.protocolo for e in session.query(EventoNFe).all()) == [PROTOCOLO_1, PROTOCOLO_2]

    recalcular_contagem(session, caso.id)
    session.commit()

    item_compra, _ = _contagem_da_nota(session, 1000)
    _, ca = _contagem_da_nota(session, 2001)
    _, cb = _contagem_da_nota(session, 2002)
    for c, qtd, protocolo, outro in ((ca, "30", PROTOCOLO_1, PROTOCOLO_2), (cb, "20", PROTOCOLO_2, PROTOCOLO_1)):
        assert c.situacao == "devolucao_descontada"
        assert c.quantidade_descontada == D(qtd)
        assert c.item_compra_id == item_compra.id
        alertas = json.loads(c.alertas)
        assert f"compra ligada pelo evento 410300 (protocolo {protocolo})" in alertas
        assert not any(outro in a for a in alertas)


def test_410300_respeita_fornecedor_e_teto(db_session_factory, tmp_path):
    # compra do OUTRO fornecedor citada pelo evento: não vale como ligação
    compra_outro = _compra(emitente=OUTRO, numero=1500, qtd=100)
    compra_ok = _compra(numero=1000, qtd=10)
    dev_outro = _devolucao(2001, 5)  # emitida por FORNECEDOR, evento aponta compra do OUTRO
    dev_teto = _devolucao(2002, 25)  # maior que a compra do FORNECEDOR (10)
    chave_outro, xml_outro = construir_nfe(compra_outro)
    chave_ok, xml_ok = construir_nfe(compra_ok)
    chave_a, xml_a = construir_nfe(dev_outro)
    chave_b, xml_b = construir_nfe(dev_teto)
    ev_a = construir_evento_410300(chave_outro, chave_a, OUTRO.cnpj, dia(8, 21), PROTOCOLO_1)
    ev_b = construir_evento_410300(chave_ok, chave_b, FORNECEDOR.cnpj, dia(8, 22), PROTOCOLO_2)

    session, caso = _importar(
        db_session_factory,
        tmp_path,
        [("outro", xml_outro), ("ok", xml_ok), ("a", xml_a), ("b", xml_b), ("ea", ev_a), ("eb", ev_b)],
    )
    recalcular_contagem(session, caso.id)
    session.commit()

    _, ca = _contagem_da_nota(session, 2001)
    assert ca.situacao == "fora" and "sem compra correspondente" in ca.motivo
    _, cb = _contagem_da_nota(session, 2002)
    assert cb.situacao == "devolucao_descontada" and cb.quantidade_descontada == D("10")
    assert any("devolução maior que a compra" in a for a in json.loads(cb.alertas))


def test_refnfe_que_nao_aponta_compra_importada_cai_no_evento(db_session_factory, tmp_path):
    compra = _compra(qtd=100)
    chave_compra, xml_compra = construir_nfe(compra)
    dev = _devolucao(2000, 40, refs=["9" * 44])  # refNFe de nota que não foi importada
    chave_dev, xml_dev = construir_nfe(dev)
    evento = construir_evento_410300(chave_compra, chave_dev, FORNECEDOR.cnpj, dia(8, 21), PROTOCOLO_1)

    session, caso = _importar(
        db_session_factory, tmp_path, [("compra", xml_compra), ("dev", xml_dev), ("ev", evento)]
    )
    recalcular_contagem(session, caso.id)
    session.commit()
    _, c = _contagem_da_nota(session, 2000)
    assert c.situacao == "devolucao_descontada" and c.quantidade_descontada == D("40")
    assert f"compra ligada pelo evento 410300 (protocolo {PROTOCOLO_1})" in json.loads(c.alertas)


def test_refnfe_valido_tem_prioridade_sobre_o_evento(db_session_factory, tmp_path):
    compra_ref = _compra(numero=1000, qtd=100)
    compra_evento = _compra(numero=1001, qtd=100)
    chave_ref, xml_ref = construir_nfe(compra_ref)
    chave_evento, xml_evento = construir_nfe(compra_evento)
    dev = _devolucao(2000, 30, refs=[chave_ref])
    chave_dev, xml_dev = construir_nfe(dev)
    evento = construir_evento_410300(chave_evento, chave_dev, FORNECEDOR.cnpj, dia(8, 21), PROTOCOLO_1)

    session, caso = _importar(
        db_session_factory,
        tmp_path,
        [("c1", xml_ref), ("c2", xml_evento), ("dev", xml_dev), ("ev", evento)],
    )
    recalcular_contagem(session, caso.id)
    session.commit()
    item_ref, _ = _contagem_da_nota(session, 1000)
    _, c = _contagem_da_nota(session, 2000)
    assert c.item_compra_id == item_ref.id
    assert not any("410300" in a for a in json.loads(c.alertas))
