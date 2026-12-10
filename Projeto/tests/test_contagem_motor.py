import json
from datetime import datetime
from decimal import Decimal

from app.contagem.motor import ALERTA_DERIVADO, recalcular_contagem
from app.models.models import (
    ClienteCaso,
    ContagemItem,
    EventoNFe,
    ItemNota,
    Nota,
    NotaReferencia,
    ProdutoCanonico,
    RoleUsuario,
    SituacaoNota,
    StatusCadastro,
    TipoNota,
    Usuario,
)

CLIENTE = "11222333000181"
FORNECEDOR = "22333444000155"
OUTRO_FORNECEDOR = "33444555000166"

_contador = {"n": 0}


def _chave():
    _contador["n"] += 1
    return f"{_contador['n']:044d}"


def _caso(session):
    caso = ClienteCaso(nome_cliente="Cliente", cnpj_cliente=CLIENTE)
    session.add(caso)
    session.commit()
    return caso


def _canonico(session, caso, nome):
    c = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico=nome)
    session.add(c)
    session.commit()
    return c


def _compra(session, caso, itens, emitente=FORNECEDOR, data=datetime(2021, 8, 1), numero="1",
            cancelada=False, chave=None):
    return _nota(session, caso, itens, tipo=TipoNota.ENTRADA, tp_nf=1, fin_nfe=1, emitente=emitente,
                 destinatario=CLIENTE, data=data, numero=numero, cancelada=cancelada, chave=chave)


def _devolucao(session, caso, itens, refs, emitente=FORNECEDOR, data=datetime(2021, 9, 1), numero="2",
               tem_transporte=True, chave=None):
    """Devolução emitida pelo fornecedor (tpNF=0, finNFe=4, entrada do cliente)."""
    return _nota(session, caso, itens, tipo=TipoNota.ENTRADA, tp_nf=0, fin_nfe=4, emitente=emitente,
                 destinatario=CLIENTE, data=data, numero=numero, refs=refs, tem_transporte=tem_transporte,
                 chave=chave)


def _nota(session, caso, itens, tipo, tp_nf, fin_nfe, emitente, destinatario, data, numero,
          refs=(), tem_transporte=None, cancelada=False, chave=None):
    nota = Nota(
        chave_acesso=chave or _chave(), tipo=tipo, numero=numero, data_emissao=data,
        emitente_cnpj=emitente, destinatario_cnpj=destinatario, cliente_caso_id=caso.id,
        tp_nf=tp_nf, fin_nfe=fin_nfe, tem_transporte=tem_transporte,
        situacao=SituacaoNota.CANCELADA if cancelada else SituacaoNota.AUTORIZADA,
    )
    session.add(nota)
    session.flush()
    for ref in refs:
        session.add(NotaReferencia(nota_id=nota.id, chave_referenciada=ref))
    criados = []
    for n, dados in enumerate(itens, start=1):
        dados = dict(dados)
        dados.setdefault("descricao_original", "LINGUICA CALABRESA PERDIGAO CX 18KG")
        dados.setdefault("unidade", "KG")
        dados.setdefault("cfop", "5102" if tp_nf != 0 else "1202")
        dados.setdefault("valor_total", Decimal("100.00"))
        item = ItemNota(nota_id=nota.id, numero_item=n, **dados)
        session.add(item)
        criados.append(item)
    session.commit()
    nota.itens_criados = criados
    return nota


def _contagem(session, item):
    session.expire_all()
    return session.get(ContagemItem, item.id)


def _rodar(session, caso):
    resumo = recalcular_contagem(session, caso.id)
    session.commit()
    return resumo


def _alertas(c):
    return json.loads(c.alertas)


def test_compra_e_venda_convertidas(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("10"), unidade="CX")])
    sem_peso = _compra(s, caso, [dict(quantidade=Decimal("5"), unidade="UN",
                                      descricao_original="PRESUNTO FATIADO")], numero="3")
    venda = _nota(s, caso, [dict(quantidade=Decimal("4"))], TipoNota.SAIDA, 1, 1, CLIENTE, "999",
                  datetime(2021, 8, 3), "9")
    _rodar(s, caso)

    c = _contagem(s, compra.itens_criados[0])
    assert (c.situacao, c.quantidade_convertida, c.unidade_final) == ("entrou", Decimal("180"), "KG")
    assert "caixa" in c.fator_descricao
    f = _contagem(s, sem_peso.itens_criados[0])
    assert f.situacao == "fora" and "sem conversão para KG" in f.motivo and f.quantidade_convertida is None
    assert _contagem(s, venda.itens_criados[0]).situacao == "saiu"


def test_devolucao_casa_por_produto_canonico(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Calabresa")
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"), produto_canonico_id=can.id,
                                     descricao_original="DESCRICAO A")])
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("30"), produto_canonico_id=can.id,
                                     descricao_original="OUTRA DESCRICAO")], refs=[compra.chave_acesso])
    _rodar(s, caso)
    c = _contagem(s, dev.itens_criados[0])
    assert c.situacao == "devolucao_descontada"
    assert c.quantidade_descontada == Decimal("30")
    assert c.item_compra_id == compra.itens_criados[0].id


def test_devolucao_casa_por_gtin_valido(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("50"), descricao_original="AAA", cean="7891000100103"),
                               dict(quantidade=Decimal("70"), descricao_original="BBB", cean="SEM GTIN")])
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("10"), descricao_original="ZZZ", cean="SEM GTIN",
                                     cean_trib="7891000100103")], refs=[compra.chave_acesso])
    _rodar(s, caso)
    assert _contagem(s, dev.itens_criados[0]).item_compra_id == compra.itens_criados[0].id


def test_codigo_que_nao_e_gtin_nao_casa(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("50"), descricao_original="AAA", cean="0000000012345")])
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("10"), descricao_original="ZZZ", cean="0000000012345")],
                     refs=[compra.chave_acesso])
    _rodar(s, caso)
    c = _contagem(s, dev.itens_criados[0])
    assert c.situacao == "fora" and "sem item correspondente" in c.motivo


def test_devolucao_casa_por_codigo_do_fornecedor_e_por_descricao(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("50"), descricao_original="AAA", codigo_produto="X1"),
                               dict(quantidade=Decimal("70"), descricao_original="Linguiça  Calabresa",
                                    codigo_produto="X2")])
    por_codigo = _devolucao(s, caso, [dict(quantidade=Decimal("10"), descricao_original="OUTRO TEXTO",
                                            codigo_produto="x1")], refs=[compra.chave_acesso], numero="d1")
    por_descricao = _devolucao(s, caso, [dict(quantidade=Decimal("5"), descricao_original="LINGUICA CALABRESA",
                                               codigo_produto="ZZ")], refs=[compra.chave_acesso], numero="d2")
    _rodar(s, caso)
    assert _contagem(s, por_codigo.itens_criados[0]).item_compra_id == compra.itens_criados[0].id
    assert _contagem(s, por_descricao.itens_criados[0]).item_compra_id == compra.itens_criados[1].id


def test_teto_com_duas_devolucoes_da_mesma_compra(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))])
    d1 = _devolucao(s, caso, [dict(quantidade=Decimal("70"))], refs=[compra.chave_acesso],
                    data=datetime(2021, 9, 1), numero="d1")
    d2 = _devolucao(s, caso, [dict(quantidade=Decimal("50"))], refs=[compra.chave_acesso],
                    data=datetime(2021, 9, 2), numero="d2")
    _rodar(s, caso)
    c1, c2 = _contagem(s, d1.itens_criados[0]), _contagem(s, d2.itens_criados[0])
    assert c1.quantidade_descontada == Decimal("70") and _alertas(c1) == []
    assert c2.quantidade_descontada == Decimal("30")
    assert "devolução maior que a compra: 20 kg não descontados" in _alertas(c2)


def test_ordem_das_devolucoes_e_por_data_nao_por_id(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))])
    # a devolução mais nova é importada primeiro (id menor)
    nova = _devolucao(s, caso, [dict(quantidade=Decimal("80"))], refs=[compra.chave_acesso],
                      data=datetime(2021, 10, 1), numero="nova")
    velha = _devolucao(s, caso, [dict(quantidade=Decimal("80"))], refs=[compra.chave_acesso],
                       data=datetime(2021, 9, 1), numero="velha")
    _rodar(s, caso)
    assert _contagem(s, velha.itens_criados[0]).quantidade_descontada == Decimal("80")
    assert _contagem(s, nova.itens_criados[0]).quantidade_descontada == Decimal("20")


def test_devolucao_sem_refnfe_e_sem_compra(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    sem_ref = _devolucao(s, caso, [dict(quantidade=Decimal("10"))], refs=[], numero="a")
    ref_inexistente = "9" * 44
    sem_compra = _devolucao(s, caso, [dict(quantidade=Decimal("10"))], refs=[ref_inexistente], numero="b")
    _rodar(s, caso)
    a, b = _contagem(s, sem_ref.itens_criados[0]), _contagem(s, sem_compra.itens_criados[0])
    assert (a.situacao, a.motivo) == ("fora", "devolução sem refNFe")
    assert b.situacao == "fora"
    assert b.motivo == (
        f"devolução sem compra correspondente (refNFe): {ref_inexistente}: compra citada não importada"
    )


def test_fornecedor_diferente_nao_casa(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))], emitente=OUTRO_FORNECEDOR)
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("10"))], refs=[compra.chave_acesso], emitente=FORNECEDOR)
    _rodar(s, caso)
    c = _contagem(s, dev.itens_criados[0])
    assert c.situacao == "fora" and "sem compra correspondente" in c.motivo


def test_devolucao_emitida_pelo_cliente_saida(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))])
    dev = _nota(s, caso, [dict(quantidade=Decimal("25"), cfop="5202")], TipoNota.SAIDA, 1, 4,
                CLIENTE, FORNECEDOR, datetime(2021, 9, 5), "dc", refs=[compra.chave_acesso],
                tem_transporte=True)
    _rodar(s, caso)
    c = _contagem(s, dev.itens_criados[0])
    assert c.situacao == "devolucao_descontada" and c.quantidade_descontada == Decimal("25")


def test_devolucao_de_cliente_do_cliente_nao_desconta(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))])
    dev = _nota(s, caso, [dict(quantidade=Decimal("25"), cfop="5202")], TipoNota.ENTRADA, 1, 4,
                "55666777000188", CLIENTE, datetime(2021, 9, 5), "cc", refs=[compra.chave_acesso])
    resumo = _rodar(s, caso)
    c = _contagem(s, dev.itens_criados[0])
    assert c.situacao == "fora" and "cliente do cliente" in c.motivo
    assert _contagem(s, compra.itens_criados[0]).situacao == "entrou"
    assert resumo["devolucao_descontada"] == 0


def test_compra_cancelada_fica_fora_e_devolucao_perde_o_par(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))], cancelada=True)
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("10"))], refs=[compra.chave_acesso])
    _rodar(s, caso)
    assert _contagem(s, compra.itens_criados[0]).motivo == "nota cancelada"
    assert _contagem(s, dev.itens_criados[0]).situacao == "fora"


def test_devolucao_em_mais_de_um_item_lista_os_demais_nos_alertas(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("40")), dict(quantidade=Decimal("40"))])
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("60"))], refs=[compra.chave_acesso])
    _rodar(s, caso)
    c = _contagem(s, dev.itens_criados[0])
    assert c.quantidade_descontada == Decimal("60")
    assert c.item_compra_id == compra.itens_criados[0].id
    assert any("mais de um item de compra" in a and "item 2" in a for a in _alertas(c))


def test_alerta_de_posto_fiscal(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))])
    sem_transporte = _devolucao(s, caso, [dict(quantidade=Decimal("10"))], refs=[compra.chave_acesso],
                                tem_transporte=False, numero="a")
    nulo = _devolucao(s, caso, [dict(quantidade=Decimal("10"))], refs=[compra.chave_acesso],
                      tem_transporte=None, numero="b")
    com_transporte = _devolucao(s, caso, [dict(quantidade=Decimal("10"))], refs=[compra.chave_acesso],
                                tem_transporte=True, numero="c")
    s.add(EventoNFe(cliente_caso_id=caso.id, chave_acesso=compra.chave_acesso, tipo_evento="610500"))
    s.commit()
    _rodar(s, caso)
    texto = "possível devolução só no papel"
    assert any(texto in a for a in _alertas(_contagem(s, sem_transporte.itens_criados[0])))
    assert any(texto in a for a in _alertas(_contagem(s, nulo.itens_criados[0])))
    assert _alertas(_contagem(s, com_transporte.itens_criados[0])) == []


def test_sem_evento_de_passagem_nao_alerta(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))])
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("10"))], refs=[compra.chave_acesso], tem_transporte=False)
    _rodar(s, caso)
    assert _alertas(_contagem(s, dev.itens_criados[0])) == []


def test_alerta_de_410300_com_nota_nao_importada(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra_a = _compra(s, caso, [dict(quantidade=Decimal("10"))], numero="a")
    compra_b = _compra(s, caso, [dict(quantidade=Decimal("10"))], numero="b")
    importada = _devolucao(s, caso, [dict(quantidade=Decimal("1"))], refs=[compra_b.chave_acesso], numero="d")
    ausente = "8" * 44
    s.add_all([
        EventoNFe(cliente_caso_id=caso.id, chave_acesso=compra_a.chave_acesso, tipo_evento="410300",
                  chave_referenciadora=ausente),
        EventoNFe(cliente_caso_id=caso.id, chave_acesso=compra_b.chave_acesso, tipo_evento="410300",
                  chave_referenciadora=importada.chave_acesso),
    ])
    s.commit()
    _rodar(s, caso)
    assert f"NF-e referenciada pela nota {ausente}, que não foi importada" in _alertas(
        _contagem(s, compra_a.itens_criados[0]))
    assert _alertas(_contagem(s, compra_b.itens_criados[0])) == []


def test_alerta_de_preco_fora_da_faixa_continua_na_conta(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Calabresa")
    itens = []
    for n, valor in enumerate(["100.00", "110.00", "105.00", "1000.00"]):
        nota = _compra(s, caso, [dict(quantidade=Decimal("10"), valor_total=Decimal(valor),
                                      produto_canonico_id=can.id)], numero=str(n))
        itens.append(nota.itens_criados[0])
    _rodar(s, caso)
    caro = _contagem(s, itens[3])
    assert caro.situacao == "entrou"
    assert any("fora da faixa" in a for a in _alertas(caro))
    for item in itens[:3]:
        assert _alertas(_contagem(s, item)) == []


def test_preco_sem_referencia_suficiente_nao_alerta(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    a = _compra(s, caso, [dict(quantidade=Decimal("10"), valor_total=Decimal("10.00"))], numero="a")
    b = _compra(s, caso, [dict(quantidade=Decimal("10"), valor_total=Decimal("1000.00"))], numero="b")
    _rodar(s, caso)
    assert _alertas(_contagem(s, a.itens_criados[0])) == []
    assert _alertas(_contagem(s, b.itens_criados[0])) == []


def test_campos_derivados_do_cfop_geram_alerta(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    antiga = _nota(s, caso, [dict(quantidade=Decimal("10"), cfop="5102")], TipoNota.ENTRADA, None, None,
                   FORNECEDOR, CLIENTE, datetime(2021, 8, 1), "old")
    _rodar(s, caso)
    c = _contagem(s, antiga.itens_criados[0])
    assert c.situacao == "entrou" and ALERTA_DERIVADO in _alertas(c)


def test_idempotente(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))])
    _devolucao(s, caso, [dict(quantidade=Decimal("30"))], refs=[compra.chave_acesso])

    def foto():
        s.expire_all()
        linhas = s.query(ContagemItem).order_by(ContagemItem.item_nota_id).all()
        return [(l.item_nota_id, l.situacao, l.motivo, l.quantidade_convertida, l.quantidade_descontada,
                 l.item_compra_id, l.alertas) for l in linhas]

    r1 = _rodar(s, caso)
    primeira = foto()
    r2 = _rodar(s, caso)
    assert foto() == primeira and len(primeira) == 2
    assert {k: v for k, v in r1.items() if k != "calculado_em"} == {
        k: v for k, v in r2.items() if k != "calculado_em"
    }


def test_recalculo_so_mexe_no_proprio_caso(db_session_factory):
    s = db_session_factory()
    caso1, caso2 = _caso(s), _caso(s)
    _compra(s, caso1, [dict(quantidade=Decimal("1"))])
    _compra(s, caso2, [dict(quantidade=Decimal("2"))])
    _rodar(s, caso1)
    _rodar(s, caso2)
    _rodar(s, caso1)
    assert s.query(ContagemItem).count() == 2


def test_devolucao_importada_antes_da_compra_resolve_igual(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    chave_compra = _chave()
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("30"))], refs=[chave_compra])  # id menor
    _rodar(s, caso)
    assert _contagem(s, dev.itens_criados[0]).situacao == "fora"
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))], chave=chave_compra)  # chega depois
    _rodar(s, caso)
    assert _contagem(s, dev.itens_criados[0]).situacao == "devolucao_descontada"
    assert _contagem(s, compra.itens_criados[0]).situacao == "entrou"


def test_por_ano_devolucao_conta_no_ano_dela(db_session_factory, client, logar_usuario):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Calabresa")
    usuario = Usuario(nome="U", email="u@x.com", hashed_password="x", role=RoleUsuario.COMUM,
                      status_cadastro=StatusCadastro.APROVADO, is_active=True)
    s.add(usuario)
    s.commit()
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"), produto_canonico_id=can.id)],
                     data=datetime(2021, 12, 20))
    _devolucao(s, caso, [dict(quantidade=Decimal("40"), produto_canonico_id=can.id)],
               refs=[compra.chave_acesso], data=datetime(2022, 1, 10))
    _rodar(s, caso)
    logar_usuario(usuario)
    r = client.get("/api/contagem/resumo", params={"cliente_caso_id": caso.id}).json()
    (produto,) = r["produtos"]
    assert (Decimal(produto["bruto"]), Decimal(produto["devolvido"]), Decimal(produto["liquido"])) == (
        Decimal("100"), Decimal("40"), Decimal("60"))
    anos = {a["ano"]: (Decimal(a["bruto"]), Decimal(a["devolvido"])) for a in produto["por_ano"]}
    assert anos == {2021: (Decimal("100"), Decimal("0")), 2022: (Decimal("0"), Decimal("40"))}


def test_motor_grava_o_canonico_efetivo_da_linha(db_session_factory):
    """Devolução descontada grava o canônico da COMPRA (coalesce com o próprio);
    as demais linhas gravam o do próprio item."""
    s = db_session_factory()
    caso = _caso(s)
    do_produto = _canonico(s, caso, "Calabresa Perdigão")
    outro = _canonico(s, caso, "Outro")
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"), produto_canonico_id=do_produto.id)])
    sem_canonico = _compra(s, caso, [dict(quantidade=Decimal("10"))], numero="5")
    dev = _devolucao(
        s, caso, [dict(quantidade=Decimal("30"))], refs=[compra.chave_acesso], numero="6"
    )
    # Devolução com canônico próprio igual ao da compra: grava o da compra.
    dev2 = _devolucao(
        s, caso,
        [dict(quantidade=Decimal("5"), produto_canonico_id=do_produto.id)],
        refs=[compra.chave_acesso], numero="7",
    )
    # Devolução sem compra importada: fica fora e mantém o próprio canônico (outro).
    fora = _devolucao(
        s, caso, [dict(quantidade=Decimal("1"), produto_canonico_id=outro.id)],
        refs=[_chave()], numero="8",
    )
    _rodar(s, caso)

    assert _contagem(s, compra.itens_criados[0]).produto_canonico_id == do_produto.id
    assert _contagem(s, sem_canonico.itens_criados[0]).produto_canonico_id is None
    c_dev = _contagem(s, dev.itens_criados[0])
    assert (c_dev.situacao, c_dev.produto_canonico_id) == ("devolucao_descontada", do_produto.id)
    assert _contagem(s, dev2.itens_criados[0]).produto_canonico_id == do_produto.id
    c_fora = _contagem(s, fora.itens_criados[0])
    assert (c_fora.situacao, c_fora.produto_canonico_id) == ("fora", outro.id)


def test_regravacao_apaga_em_blocos_pelos_itens_do_caso(db_session_factory, monkeypatch):
    """O DELETE usa item_nota_id IN (...) em blocos (sem next-key lock no caso
    vizinho) e continua idempotente, sem tocar nas linhas de outro caso."""
    monkeypatch.setattr("app.contagem.motor.TAMANHO_BLOCO_DELETE", 2)
    s = db_session_factory()
    caso1, caso2 = _caso(s), _caso(s)
    _compra(s, caso1, [dict(quantidade=Decimal("1")) for _ in range(5)])
    outra = _compra(s, caso2, [dict(quantidade=Decimal("2"))])
    _rodar(s, caso1)
    _rodar(s, caso2)
    _rodar(s, caso1)
    _rodar(s, caso1)
    s.expire_all()
    assert s.query(ContagemItem).filter_by(cliente_caso_id=caso1.id).count() == 5
    assert s.query(ContagemItem).filter_by(cliente_caso_id=caso2.id).count() == 1
    assert _contagem(s, outra.itens_criados[0]).quantidade_convertida == Decimal("2")


# ------------------------------------------ retorno do escritório: fase 1


def _evento(session, caso, chave, tipo, protocolo="", chave_documento=None, cstat="135", tp_amb="1", **extra):
    ev = EventoNFe(cliente_caso_id=caso.id, chave_acesso=chave, tipo_evento=tipo, protocolo=protocolo,
                   chave_documento=chave_documento, cstat=cstat, tp_amb=tp_amb, **extra)
    session.add(ev)
    session.commit()
    return ev


def test_papel_motivo_codigo_e_fator_sao_gravados(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("10"), unidade="CX")], numero="1")
    sem_peso = _compra(s, caso, [dict(quantidade=Decimal("5"), unidade="UN",
                                      descricao_original="PRESUNTO FATIADO", unidade_trib="UN", quantidade_trib=Decimal("5"))], numero="2")
    cancelada = _compra(s, caso, [dict(quantidade=Decimal("5"))], numero="3", cancelada=True)
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("2"), unidade="CX")], refs=[compra.chave_acesso], numero="4")
    sem_ref = _devolucao(s, caso, [dict(quantidade=Decimal("1"))], refs=[], numero="5")
    venda = _nota(s, caso, [dict(quantidade=Decimal("4"))], TipoNota.SAIDA, 1, 1, CLIENTE, "999",
                  datetime(2021, 8, 3), "9")
    bonificacao = _nota(s, caso, [dict(quantidade=Decimal("4"), cfop="5910")], TipoNota.SAIDA, 1, 1, CLIENTE, "999",
                        datetime(2021, 8, 3), "10")
    sem_categoria = _nota(s, caso, [dict(quantidade=Decimal("4"), cfop="5107")], TipoNota.SAIDA, 1, 1, CLIENTE,
                          "999", datetime(2021, 8, 3), "11")
    _rodar(s, caso)

    c = _contagem(s, compra.itens_criados[0])
    assert (c.papel, c.motivo_codigo, c.fator) == ("compra", None, Decimal("18"))
    f = _contagem(s, sem_peso.itens_criados[0])
    assert (f.papel, f.motivo_codigo, f.fator) == ("compra", "quantidade_sem_sugestao", None)
    assert f.motivo_conversao == "unidade_sem_conversao"
    assert _contagem(s, cancelada.itens_criados[0]).motivo_codigo == "nota_cancelada"
    d = _contagem(s, dev.itens_criados[0])
    assert (d.papel, d.situacao, d.motivo_codigo, d.fator) == (
        "devolucao_ao_fornecedor", "devolucao_descontada", None, Decimal("18"))
    assert _contagem(s, sem_ref.itens_criados[0]).motivo_codigo == "devolucao_sem_refnfe"
    assert (_contagem(s, venda.itens_criados[0]).papel, _contagem(s, venda.itens_criados[0]).fator) == (
        "venda", Decimal("1"))
    assert _contagem(s, bonificacao.itens_criados[0]).motivo_codigo == "bonificacao"
    # CFOP fora da tabela: código separado do "cfop_nao_venda"
    assert _contagem(s, sem_categoria.itens_criados[0]).motivo_codigo == "cfop_sem_categoria"


def test_codigos_de_devolucao_sem_compra_sem_item_e_canonico_diferente(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    a, b = _canonico(s, caso, "A"), _canonico(s, caso, "B")
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"), descricao_original="AAA", produto_canonico_id=a.id)])
    sem_compra = _devolucao(s, caso, [dict(quantidade=Decimal("1"))], refs=["9" * 44], numero="d1")
    sem_item = _devolucao(s, caso, [dict(quantidade=Decimal("1"), descricao_original="ZZZ")],
                          refs=[compra.chave_acesso], numero="d2")
    canon_dif = _devolucao(s, caso, [dict(quantidade=Decimal("1"), descricao_original="AAA",
                                          produto_canonico_id=b.id)], refs=[compra.chave_acesso], numero="d3")
    _rodar(s, caso)
    assert _contagem(s, sem_compra.itens_criados[0]).motivo_codigo == "devolucao_sem_compra"
    assert _contagem(s, sem_item.itens_criados[0]).motivo_codigo == "devolucao_sem_item"
    assert _contagem(s, canon_dif.itens_criados[0]).motivo_codigo == "devolucao_canonico_diferente"


def test_devolucao_de_cliente_tem_codigo_proprio(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))])
    dev = _nota(s, caso, [dict(quantidade=Decimal("25"), cfop="5202")], TipoNota.ENTRADA, 1, 4,
                "55666777000188", CLIENTE, datetime(2021, 9, 5), "cc", refs=[compra.chave_acesso])
    _rodar(s, caso)
    c = _contagem(s, dev.itens_criados[0])
    assert (c.papel, c.motivo_codigo) == ("fora", "devolucao_de_cliente")


def test_utrib_suspeita_vai_para_a_fila_com_o_codigo_original_e_nao_entra_na_conta(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    nota = _compra(s, caso, [dict(quantidade=Decimal("50"), unidade="CX", unidade_trib="KG",
                                  quantidade_trib=Decimal("50"), descricao_original="CARRE SUINO")])
    _rodar(s, caso)
    c = _contagem(s, nota.itens_criados[0])
    assert (c.situacao, c.motivo_codigo, c.motivo_conversao) == ("fora", "quantidade_sem_sugestao", "utrib_suspeita")
    assert "provavelmente errada" in c.motivo


def test_cancelamento_110112_registrado_e_aplicado_pelo_worker(db_session_factory):
    from app.workers.tasks import _aplicar_efeito_evento

    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("10"))])
    ev = _evento(s, caso, compra.chave_acesso, "110112", data_evento=datetime(2021, 8, 5))
    _aplicar_efeito_evento(s, ev.id)
    s.expire_all()
    assert s.get(Nota, compra.id).situacao == SituacaoNota.CANCELADA
    _rodar(s, caso)
    c = _contagem(s, compra.itens_criados[0])
    assert (c.situacao, c.motivo, c.motivo_codigo) == ("fora", "nota cancelada", "nota_cancelada")


def test_aplicar_cancelamentos_retroativos_e_idempotente(db_session_factory):
    from app.workers.tasks import aplicar_cancelamentos_retroativos

    s = db_session_factory()
    caso = _caso(s)
    cancelada_por_110112 = _compra(s, caso, [dict(quantidade=Decimal("1"))], numero="1")
    homologacao = _compra(s, caso, [dict(quantidade=Decimal("1"))], numero="2")
    rejeitado = _compra(s, caso, [dict(quantidade=Decimal("1"))], numero="3")
    # gravados como aplicados sem efeito (antes do 110112 cancelar)
    _evento(s, caso, cancelada_por_110112.chave_acesso, "110112", aplicado=True, nota_id=cancelada_por_110112.id,
            data_evento=datetime(2021, 8, 9))
    _evento(s, caso, homologacao.chave_acesso, "110112", tp_amb="2", aplicado=True)
    _evento(s, caso, rejeitado.chave_acesso, "110112", cstat="573", aplicado=True)

    assert aplicar_cancelamentos_retroativos(s, caso.id) == [(cancelada_por_110112.id, caso.id)]
    s.expire_all()
    assert s.get(Nota, cancelada_por_110112.id).situacao == SituacaoNota.CANCELADA
    assert s.get(Nota, cancelada_por_110112.id).cancelada_em == datetime(2021, 8, 9)
    assert s.get(Nota, homologacao.id).situacao == SituacaoNota.AUTORIZADA
    assert s.get(Nota, rejeitado.id).situacao == SituacaoNota.AUTORIZADA
    assert aplicar_cancelamentos_retroativos(s, caso.id) == []  # idempotente


def test_operacao_negada_registrada_tira_todos_os_itens_da_conta(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    nao_realizada = _compra(s, caso, [dict(quantidade=Decimal("10")), dict(quantidade=Decimal("20"))], numero="1")
    desconhecida = _compra(s, caso, [dict(quantidade=Decimal("30"))], numero="2")
    pedido_sem_registro = _compra(s, caso, [dict(quantidade=Decimal("40"))], numero="3")
    homologacao = _compra(s, caso, [dict(quantidade=Decimal("50"))], numero="4")
    cancelada = _compra(s, caso, [dict(quantidade=Decimal("60"))], numero="5", cancelada=True)
    _evento(s, caso, nao_realizada.chave_acesso, "210240", protocolo="135999")
    _evento(s, caso, desconhecida.chave_acesso, "210220", protocolo="135888", cstat="136")
    _evento(s, caso, pedido_sem_registro.chave_acesso, "210240", cstat="")
    _evento(s, caso, homologacao.chave_acesso, "210240", tp_amb="2")
    _evento(s, caso, cancelada.chave_acesso, "210240", protocolo="1")
    _rodar(s, caso)

    for item in nao_realizada.itens_criados:
        c = _contagem(s, item)
        # o papel original do item é mantido; só a situação sai da conta
        assert (c.situacao, c.motivo_codigo, c.papel) == ("fora", "operacao_negada", "compra")
        assert c.motivo == "destinatário registrou operação não realizada (evento 210240, protocolo 135999)"
    c = _contagem(s, desconhecida.itens_criados[0])
    assert c.motivo == "destinatário registrou desconhecimento da operação (evento 210220, protocolo 135888)"
    assert _contagem(s, pedido_sem_registro.itens_criados[0]).situacao == "entrou"
    assert _contagem(s, homologacao.itens_criados[0]).situacao == "entrou"
    # precedência: logo depois de "nota cancelada"
    assert _contagem(s, cancelada.itens_criados[0]).motivo_codigo == "nota_cancelada"
    # Nota.situacao não muda
    s.expire_all()
    assert s.get(Nota, nao_realizada.id).situacao == SituacaoNota.AUTORIZADA


def test_operacao_negada_vem_antes_do_cfop_e_da_conversao(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    nota = _compra(s, caso, [dict(quantidade=Decimal("5"), unidade="UN", descricao_original="X", cfop="5910")])
    _evento(s, caso, nota.chave_acesso, "210240", protocolo="7")
    _rodar(s, caso)
    assert _contagem(s, nota.itens_criados[0]).motivo_codigo == "operacao_negada"


TEXTO_PAPEL = "possível devolução só no papel"


def _caso_posto_fiscal(s):
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))])
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("10"))], refs=[compra.chave_acesso], tem_transporte=False)
    _evento(s, caso, compra.chave_acesso, "610500", protocolo="555")
    return caso, compra, dev


def test_alerta_de_posto_fiscal_cita_o_evento_de_passagem(db_session_factory):
    s = db_session_factory()
    caso, _, dev = _caso_posto_fiscal(s)
    _rodar(s, caso)
    (alerta,) = [a for a in _alertas(_contagem(s, dev.itens_criados[0])) if TEXTO_PAPEL in a]
    assert "evento 610500, protocolo 555" in alerta


def test_transporte_por_evento_6106xx_nao_anulado_tira_o_alerta(db_session_factory):
    s = db_session_factory()
    caso, _, dev = _caso_posto_fiscal(s)
    _evento(s, caso, dev.chave_acesso, "610600", protocolo="1", chave_documento="7" * 44)
    _rodar(s, caso)
    assert _alertas(_contagem(s, dev.itens_criados[0])) == []


def test_transporte_anulado_pela_610601_do_mesmo_documento_mantem_o_alerta(db_session_factory):
    s = db_session_factory()
    caso, _, dev = _caso_posto_fiscal(s)
    _evento(s, caso, dev.chave_acesso, "610600", protocolo="1", chave_documento="7" * 44)
    _evento(s, caso, dev.chave_acesso, "610601", protocolo="2", chave_documento="7" * 44)
    _rodar(s, caso)
    assert any(TEXTO_PAPEL in a for a in _alertas(_contagem(s, dev.itens_criados[0])))


def test_anulacao_de_outro_documento_nao_anula_a_evidencia(db_session_factory):
    s = db_session_factory()
    caso, _, dev = _caso_posto_fiscal(s)
    _evento(s, caso, dev.chave_acesso, "610600", protocolo="1", chave_documento="7" * 44)
    _evento(s, caso, dev.chave_acesso, "610601", protocolo="2", chave_documento="8" * 44)
    _rodar(s, caso)
    assert _alertas(_contagem(s, dev.itens_criados[0])) == []  # o CT-e 7... segue valendo


def test_anulacao_sem_chave_pareia_por_contagem(db_session_factory):
    s = db_session_factory()
    caso, _, dev = _caso_posto_fiscal(s)
    _evento(s, caso, dev.chave_acesso, "610600", protocolo="1")
    _evento(s, caso, dev.chave_acesso, "610600", protocolo="2")
    _evento(s, caso, dev.chave_acesso, "610601", protocolo="3")
    _rodar(s, caso)
    assert _alertas(_contagem(s, dev.itens_criados[0])) == []  # 1 anulação < 2 vinculações
    _evento(s, caso, dev.chave_acesso, "610601", protocolo="4")
    _rodar(s, caso)
    assert any(TEXTO_PAPEL in a for a in _alertas(_contagem(s, dev.itens_criados[0])))  # 2 >= 2


def test_passagem_na_chave_da_devolucao_tambem_vale_como_transporte(db_session_factory):
    s = db_session_factory()
    caso, _, dev = _caso_posto_fiscal(s)
    _evento(s, caso, dev.chave_acesso, "510630", protocolo="9")
    _rodar(s, caso)
    assert _alertas(_contagem(s, dev.itens_criados[0])) == []


def test_recalculo_da_task_registra_duracao_e_total(db_session_factory):
    from app.workers.tasks import recalcular_contagem_caso

    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal("1")), dict(quantidade=Decimal("2"))])
    resultado = recalcular_contagem_caso(caso.id)
    assert resultado["status"] == "ok"
    assert resultado["itens"] == 2
    assert isinstance(resultado["duracao_segundos"], float) and resultado["duracao_segundos"] >= 0


def test_operacao_negada_grava_o_papel_original_de_venda_e_devolucao(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("10"))], numero="1")
    venda = _nota(s, caso, [dict(quantidade=Decimal("4"))], TipoNota.SAIDA, 1, 1, CLIENTE, "999",
                  datetime(2021, 8, 3), "2")
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("2"))], refs=[compra.chave_acesso], numero="3")
    _evento(s, caso, venda.chave_acesso, "210240", protocolo="1")
    _evento(s, caso, dev.chave_acesso, "210220", protocolo="2")
    _rodar(s, caso)
    for nota, papel in ((venda, "venda"), (dev, "devolucao_ao_fornecedor")):
        c = _contagem(s, nota.itens_criados[0])
        assert (c.papel, c.situacao, c.motivo_codigo) == (papel, "fora", "operacao_negada")


def test_trib_ausente_grava_motivo_sem_mudar_total_dos_convertidos(db_session_factory):
    with db_session_factory() as s:
        caso = ClienteCaso(nome_cliente="Cliente sintético", cnpj_cliente="12345678000199")
        s.add(caso)
        s.flush()
        nota = Nota(chave_acesso="7" * 44, tipo=TipoNota.ENTRADA, cliente_caso_id=caso.id,
                    emitente_cnpj="12345678000280", destinatario_cnpj=caso.cnpj_cliente,
                    tp_nf=1, fin_nfe=1, situacao=SituacaoNota.AUTORIZADA)
        s.add(nota)
        s.flush()
        itens = [ItemNota(nota_id=nota.id, descricao_original="PRODUTO X", cfop="5102",
                          unidade=unidade, quantidade=Decimal(3)) for unidade in ("KG", "CX")]
        s.add_all(itens)
        s.commit()
        recalcular_contagem(s, caso.id)
        s.commit()
        dentro, fora = [s.get(ContagemItem, item.id) for item in itens]
        assert (dentro.situacao, dentro.quantidade_convertida) == ("entrou", Decimal(3))
        assert (fora.situacao, fora.motivo_codigo, fora.quantidade_convertida) == (
            "fora", "campos_trib_ausentes", None)
