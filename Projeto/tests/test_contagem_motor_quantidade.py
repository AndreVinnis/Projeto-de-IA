"""Motor da contagem com normalização de quantidade: regras de conversão,
unidade de contagem do produto, fila com sugestão, devolução em unidade
diferente e `calcular_linhas` sem gravar."""

import json
from datetime import datetime
from decimal import Decimal

from app.contagem.motor import calcular_linhas, recalcular_contagem
from app.contagem.regras_conversao import RegraAplicavel
from app.models.models import ContagemItem, ProdutoCanonico, RegraConversao
from tests.test_contagem_motor import _caso, _compra, _contagem, _devolucao, _rodar

D = Decimal


def _canonico(s, caso, nome, unidade="KG"):
    c = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico=nome, unidade_contagem=unidade)
    s.add(c)
    s.commit()
    return c


def _regra(s, caso, escopo, **campos):
    campos.setdefault("unidade_alvo", "KG")
    campos.setdefault("origem_peso", "nenhum")
    regra = RegraConversao(cliente_caso_id=caso.id, escopo=escopo, **campos)
    s.add(regra)
    s.commit()
    return regra


def _item(**kw):
    base = dict(unidade="FD10", quantidade=D("3"), unidade_trib="KG", quantidade_trib=D("3"),
                descricao_original="FRANGO 1KG", valor_total=D("300"))
    base.update(kw)
    return base


def _kg(quantidade, valor, canonico, n=1):
    return dict(unidade="KG", quantidade=D(quantidade), valor_total=D(valor), produto_canonico_id=canonico.id,
                descricao_original="FRANGO")


# ----------------------------------------------------------- fila e sugestão


def test_fd10_com_1kg_sem_regra_fica_na_fila_sem_sugestao_e_nunca_entra(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    nota = _compra(s, caso, [_item()])
    _rodar(s, caso)
    c = _contagem(s, nota.itens_criados[0])
    assert (c.situacao, c.motivo_codigo, c.motivo_conversao) == ("fora", "quantidade_sem_sugestao", "embalagem_com_contador")
    assert c.quantidade_convertida is None and c.fator is None and c.origem_fator is None
    assert (c.fator_sugerido, c.confianca_sugestao) == (None, "baixa")
    assert "10 x 1 kg" in c.evidencia_sugestao
    assert c.peso_lido_kg == D("1")
    assert "número colado" in c.motivo  # o texto original da conversão


def test_fd10_com_preco_que_distingue_vai_para_a_fila_com_sugestao_media(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Frango")
    _compra(s, caso, [_kg("100", "1000", can), _kg("50", "500", can)], numero="1")  # R$ 10/kg
    nota = _compra(s, caso, [_item(produto_canonico_id=can.id)], numero="2")
    _rodar(s, caso)
    c = _contagem(s, nota.itens_criados[0])
    assert (c.situacao, c.motivo_codigo) == ("fora", "quantidade_com_sugestao")
    assert (c.fator_sugerido, c.unidade_sugerida, c.confianca_sugestao) == (D("10"), "KG", "media")
    assert "preço desempata" in c.evidencia_sugestao
    assert c.quantidade_convertida is None and c.fator is None  # sugestão nunca entra na conta


def test_fd10_com_preco_que_nao_distingue_continua_sem_sugestao(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Frango")
    _compra(s, caso, [_kg("100", "100000", can), _kg("50", "50000", can)], numero="1")  # R$ 1000/kg
    nota = _compra(s, caso, [_item(produto_canonico_id=can.id)], numero="2")
    _rodar(s, caso)
    c = _contagem(s, nota.itens_criados[0])
    assert (c.motivo_codigo, c.confianca_sugestao, c.fator_sugerido) == ("quantidade_sem_sugestao", "baixa", None)


def test_historico_s4_sugere_o_fator_ja_resolvido_por_regra_de_item(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Frango")
    resolvidos = _compra(s, caso, [_item(produto_canonico_id=can.id), _item(produto_canonico_id=can.id)],
                         numero="1")
    for item in resolvidos.itens_criados:
        _regra(s, caso, "item", item_nota_id=item.id, unidade_alvo="KG", origem_peso="descricao",
               usar_contador=True)
    novo = _compra(s, caso, [_item(produto_canonico_id=can.id)], numero="2")
    _rodar(s, caso)
    c = _contagem(s, novo.itens_criados[0])
    assert (c.motivo_codigo, c.fator_sugerido, c.confianca_sugestao) == ("quantidade_com_sugestao", D("10"), "media")
    assert "já foram resolvidos" in c.evidencia_sugestao


def test_campos_trib_ausentes_nao_vai_para_a_fila_nem_aceita_regra_de_caso(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    _regra(s, caso, "caso_unidade", familia_unidade="CX", origem_peso="fixo", peso_kg_fixo=D("5"))
    nota = _compra(s, caso, [dict(unidade="CX", quantidade=D("2"), unidade_trib=None, quantidade_trib=None,
                                  descricao_original="PRODUTO SEM PESO")])
    _rodar(s, caso)
    c = _contagem(s, nota.itens_criados[0])
    assert (c.situacao, c.motivo_codigo, c.motivo_conversao) == ("fora", "campos_trib_ausentes", None)
    assert c.fator_sugerido is None and c.evidencia_sugestao is None


def test_regra_nao_aplicavel_fica_como_esta_citando_a_regra(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    nota = _compra(s, caso, [dict(unidade="CX", quantidade=D("2"), unidade_trib="CX", quantidade_trib=D("2"),
                                  descricao_original="PRODUTO SEM PESO")])
    regra = _regra(s, caso, "item", item_nota_id=nota.itens_criados[0].id, origem_peso="descricao")
    _rodar(s, caso)
    c = _contagem(s, nota.itens_criados[0])
    assert (c.situacao, c.motivo_codigo, c.motivo_conversao) == ("fora", "regra_nao_aplicavel", None)
    assert f"#{regra.id}" in c.motivo


# ------------------------------------------------------------------ regras


def test_regra_de_caso_fd_n_vezes_peso_da_descricao_faz_o_item_entrar(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    regra = _regra(s, caso, "caso_unidade", familia_unidade="FD", contador_modo="qualquer", usar_contador=True,
                   origem_peso="descricao")
    nota = _compra(s, caso, [_item()])
    _rodar(s, caso)
    c = _contagem(s, nota.itens_criados[0])
    assert (c.situacao, c.quantidade_convertida, c.unidade_final, c.fator) == ("entrou", D("30"), "KG", D("10"))
    assert (c.origem_fator, c.regra_conversao_id, c.regra_escopo) == ("regra", regra.id, "caso_unidade")
    assert c.motivo_codigo is None and c.motivo_conversao is None and c.fator_sugerido is None
    assert f"regra #{regra.id}" in c.fator_descricao


def test_macarrao_em_pct_regra_de_produto_fd_vale_10_pct_e_pct_tem_fator_um(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Macarrao", unidade="PCT")
    regra = _regra(s, caso, "produto_unidade", produto_canonico_id=can.id, familia_unidade="FD",
                   unidade_alvo="PCT", unidades_por_embalagem=D("10"))
    nota = _compra(s, caso, [
        dict(unidade="FD", quantidade=D("3"), produto_canonico_id=can.id, descricao_original="MACARRAO 500G"),
        dict(unidade="PCT", quantidade=D("7"), produto_canonico_id=can.id, descricao_original="MACARRAO 500G"),
    ])
    _rodar(s, caso)
    fd = _contagem(s, nota.itens_criados[0])
    assert (fd.situacao, fd.quantidade_convertida, fd.unidade_final, fd.fator) == ("entrou", D("30"), "PCT", D("10"))
    assert (fd.origem_fator, fd.regra_conversao_id, fd.regra_escopo) == ("regra", regra.id, "produto_unidade")
    pct = _contagem(s, nota.itens_criados[1])
    assert (pct.situacao, pct.quantidade_convertida, pct.unidade_final, pct.fator) == ("entrou", D("7"), "PCT", D("1"))
    assert (pct.origem_fator, pct.regra_conversao_id) == ("unidade_igual", None)


def test_ucom_kg_em_produto_pct_sem_regra_vai_para_a_fila(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Macarrao", unidade="PCT")
    nota = _compra(s, caso, [dict(unidade="KG", quantidade=D("40"), produto_canonico_id=can.id,
                                  descricao_original="MACARRAO")])
    _rodar(s, caso)
    c = _contagem(s, nota.itens_criados[0])
    assert (c.situacao, c.motivo_codigo, c.motivo_conversao) == (
        "fora", "quantidade_sem_sugestao", "unidade_diferente_da_contagem")
    assert c.quantidade_convertida is None


def test_precedencia_item_produto_automatica_e_caso_so_para_o_que_ficou_fora(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Carne")
    desc = "CARNE CX C/20 KG"
    nota = _compra(s, caso, [
        dict(unidade="CX", quantidade=D("2"), produto_canonico_id=can.id, descricao_original=desc),  # item + produto
        dict(unidade="CX", quantidade=D("2"), produto_canonico_id=can.id, descricao_original=desc),  # produto
        dict(unidade="CX", quantidade=D("2"), descricao_original=desc),  # automática (sem canônico)
        dict(unidade="UN", quantidade=D("10"), unidade_trib="UN", quantidade_trib=D("10"),
             descricao_original="PRODUTO AVULSO"),  # automática deixa fora -> regra de caso
    ])
    a, b, c, d = nota.itens_criados
    _regra(s, caso, "produto_unidade", produto_canonico_id=can.id, familia_unidade="CX", origem_peso="fixo",
           peso_kg_fixo=D("10"))
    _regra(s, caso, "item", item_nota_id=a.id, origem_peso="fixo", peso_kg_fixo=D("5"))
    _regra(s, caso, "caso_unidade", familia_unidade="CX", origem_peso="fixo", peso_kg_fixo=D("7"))
    _regra(s, caso, "caso_unidade", familia_unidade="UN", origem_peso="fixo", peso_kg_fixo=D("0.3"))
    _rodar(s, caso)
    ca, cb, cc, cd = (_contagem(s, i) for i in (a, b, c, d))
    assert (ca.fator, ca.regra_escopo) == (D("5"), "item")
    assert (cb.fator, cb.regra_escopo) == (D("10"), "produto_unidade")
    assert (cc.fator, cc.origem_fator, cc.regra_conversao_id) == (D("20"), "descricao", None)  # caso não sobrepõe
    assert (cd.situacao, cd.fator, cd.regra_escopo, cd.quantidade_convertida) == ("entrou", D("0.3"), "caso_unidade", D("3"))


def test_regra_desativada_e_ignorada(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    _regra(s, caso, "caso_unidade", familia_unidade="FD", usar_contador=True, origem_peso="descricao", ativa=False)
    nota = _compra(s, caso, [_item()])
    _rodar(s, caso)
    assert _contagem(s, nota.itens_criados[0]).situacao == "fora"


def test_recalculo_com_regras_e_idempotente(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Macarrao", unidade="PCT")
    _regra(s, caso, "produto_unidade", produto_canonico_id=can.id, familia_unidade="FD", unidade_alvo="PCT",
           unidades_por_embalagem=D("10"))
    _regra(s, caso, "caso_unidade", familia_unidade="FD", usar_contador=True, origem_peso="descricao")
    _compra(s, caso, [
        dict(unidade="FD", quantidade=D("3"), produto_canonico_id=can.id, descricao_original="MACARRAO"),
        dict(unidade="KG", quantidade=D("3"), produto_canonico_id=can.id, descricao_original="MACARRAO"),
        _item(),
        _item(descricao_original="FRANGO"),
    ])

    def foto():
        _rodar(s, caso)
        s.expire_all()
        colunas = [c.name for c in ContagemItem.__table__.columns if c.name != "calculado_em"]
        return sorted(
            tuple(getattr(r, n) for n in colunas) for r in s.query(ContagemItem).all()
        )

    primeira = foto()
    assert len(primeira) == 4
    assert foto() == primeira


def test_colunas_novas_respeitam_os_tamanhos(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    nota = _compra(s, caso, [_item(descricao_original="FRANGO " + "X" * 400 + " 1KG")])
    _rodar(s, caso)
    c = _contagem(s, nota.itens_criados[0])
    assert len(c.evidencia_sugestao) <= 500 and len(c.motivo_conversao) <= 40


# --------------------------------------------------------------- devolução


def _compra_e_devolucao_kg(s, caso, can):
    compra = _compra(s, caso, [dict(unidade="PCT", quantidade=D("100"), produto_canonico_id=can.id,
                                    descricao_original="MACARRAO 500G")], numero="1")
    dev = _devolucao(s, caso, [dict(unidade="KG", quantidade=D("5"), descricao_original="MACARRAO 500G",
                                    unidade_trib="KG", quantidade_trib=D("5"))],
                     refs=[compra.chave_acesso], numero="2")
    return compra, dev


def test_devolucao_em_kg_de_compra_em_pct_sem_reconversao_fica_fora(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Macarrao", unidade="PCT")
    compra, dev = _compra_e_devolucao_kg(s, caso, can)
    _rodar(s, caso)
    d = _contagem(s, dev.itens_criados[0])
    assert (d.situacao, d.motivo_codigo) == ("fora", "devolucao_unidade_diferente")
    assert "KG" in d.motivo and "PCT" in d.motivo
    assert d.quantidade_descontada is None and d.item_compra_id is None


def test_devolucao_em_kg_de_compra_em_pct_com_regra_de_produto_e_reconvertida(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Macarrao", unidade="PCT")
    _regra(s, caso, "produto_unidade", produto_canonico_id=can.id, familia_unidade="KG", unidade_alvo="PCT",
           origem_peso="fixo", peso_kg_fixo=D("0.5"))
    compra, dev = _compra_e_devolucao_kg(s, caso, can)
    _rodar(s, caso)
    d = _contagem(s, dev.itens_criados[0])
    assert (d.situacao, d.unidade_final, d.quantidade_convertida, d.fator) == (
        "devolucao_descontada", "PCT", D("10"), D("2"))
    assert d.quantidade_descontada == D("10") and d.item_compra_id == compra.itens_criados[0].id
    assert d.produto_canonico_id == can.id
    assert any("reconvertida de KG para PCT" in a for a in json.loads(d.alertas))


def test_devolucao_na_mesma_unidade_continua_limitada_ao_que_entrou(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Macarrao", unidade="PCT")
    compra = _compra(s, caso, [dict(unidade="PCT", quantidade=D("10"), produto_canonico_id=can.id,
                                    descricao_original="MACARRAO")], numero="1")
    dev = _devolucao(s, caso, [dict(unidade="PCT", quantidade=D("25"), produto_canonico_id=can.id,
                                    descricao_original="MACARRAO")], refs=[compra.chave_acesso], numero="2")
    _rodar(s, caso)
    d = _contagem(s, dev.itens_criados[0])
    assert (d.situacao, d.quantidade_descontada, d.unidade_final) == ("devolucao_descontada", D("10"), "PCT")
    assert any("15 pct não descontados" in a for a in json.loads(d.alertas))


# ------------------------------------------------------------------- preços


def test_alerta_de_preco_agrupa_por_unidade_e_cita_a_unidade_certa(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Macarrao", unidade="PCT")
    itens = [dict(unidade="PCT", quantidade=D("10"), valor_total=D(v), produto_canonico_id=can.id,
                  descricao_original="MACARRAO") for v in ("50", "50", "50", "5000")]
    nota = _compra(s, caso, itens)
    _rodar(s, caso)
    caro = _contagem(s, nota.itens_criados[3])
    alertas = json.loads(caro.alertas)
    assert any("/PCT" in a and "fora da faixa" in a for a in alertas)
    assert not any("/kg" in a for a in alertas)
    assert json.loads(_contagem(s, nota.itens_criados[0]).alertas) == []


# ------------------------------------------------------------ calcular_linhas


def test_calcular_linhas_nao_grava_contagem_itens_nem_marca(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    nota = _compra(s, caso, [_item(descricao_original="FRANGO SADIA 1KG")])
    item = nota.itens_criados[0]
    marca_antes = item.marca

    linhas = calcular_linhas(s, caso.id, atribuir_marcas_antes=False)
    assert s.query(ContagemItem).count() == 0
    assert item.marca == marca_antes
    assert [(l.item.id, l.situacao, l.motivo_codigo) for l in linhas] == [
        (item.id, "fora", "quantidade_sem_sugestao")]

    hipotetica = RegraAplicavel(id=-1, escopo="caso_unidade", unidade_alvo="KG", familia_unidade="FD",
                                usar_contador=True, origem_peso="descricao")
    linhas = calcular_linhas(s, caso.id, regras=[hipotetica], atribuir_marcas_antes=False)
    assert s.query(ContagemItem).count() == 0
    (linha,) = linhas
    assert (linha.situacao, linha.quantidade_convertida, linha.unidade_final) == ("entrou", D("30"), "KG")
    assert linha.regra_conversao_id == -1 and linha.produto_canonico_efetivo is None


def test_recalcular_devolve_o_mesmo_resumo(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=D("10"), unidade="KG"), _item()])
    resumo = recalcular_contagem(s, caso.id)
    assert (resumo["itens"], resumo["entrou"], resumo["fora"]) == (2, 1, 1)
    assert set(resumo) >= {"devolucao_descontada", "saiu", "com_alerta", "calculado_em"}
    datetime.fromisoformat(resumo["calculado_em"])


# ------------------------------------------- correções da revisão crítica (motor)


def test_devolucao_sem_conversao_propria_e_convertida_pela_unidade_da_compra(db_session_factory):
    # Produto contado em UN: a devolução (sem canônico, "UN" sem peso) não converte em KG,
    # mas casa com a compra e é descontada em UN, nunca ignorada.
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Coisa", unidade="UN")
    compra = _compra(s, caso, [dict(unidade="UN", quantidade=D("10"), unidade_trib="UN", quantidade_trib=D("10"),
                                    descricao_original="COISA SEM PESO", produto_canonico_id=can.id)])
    dev = _devolucao(s, caso, [dict(unidade="UN", quantidade=D("4"), unidade_trib="UN", quantidade_trib=D("4"),
                                    descricao_original="COISA SEM PESO")], refs=[compra.chave_acesso])
    _rodar(s, caso)
    cd = _contagem(s, dev.itens_criados[0])
    assert (cd.situacao, cd.unidade_final, cd.quantidade_convertida, cd.quantidade_descontada) == (
        "devolucao_descontada", "UN", D("4"), D("4"))
    assert cd.produto_canonico_id == can.id and cd.item_compra_id == compra.itens_criados[0].id
    assert any("convertida em UN pelas regras da compra" in a for a in json.loads(cd.alertas))


def test_devolucao_sem_conversao_vai_para_a_fila_com_o_canonico_e_a_unidade_da_compra(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Macarrao", unidade="PCT")
    compra = _compra(s, caso, [dict(unidade="PCT", quantidade=D("100"), produto_canonico_id=can.id,
                                    descricao_original="MACARRAO 500G")], numero="1")
    dev = _devolucao(s, caso, [dict(unidade="FD", quantidade=D("2"), unidade_trib="FD", quantidade_trib=D("2"),
                                    descricao_original="MACARRAO SEM PESO")], refs=[compra.chave_acesso], numero="2")
    dev_item = dev.itens_criados[0]
    dev_item.produto_canonico_id = can.id
    s.commit()
    _rodar(s, caso)
    cd = _contagem(s, dev_item)
    assert (cd.situacao, cd.motivo_codigo) == ("fora", "quantidade_sem_sugestao")
    assert cd.produto_canonico_id == can.id and cd.quantidade_descontada is None
    # a falha é a da reconversão na unidade da compra (PCT), não a da conversão em KG
    assert cd.motivo_conversao == "unidade_diferente_da_contagem"
    from app.relatorios.resumo_contagem import calcular_resumo

    produtos, _ = calcular_resumo(s, cliente_caso_id=caso.id)
    linhas = [p for p in produtos if p["produto_canonico_id"] == can.id]
    assert linhas and all(p["total_parcial"] is True and p["itens_aguardando_quantidade"] == 1 for p in linhas)


def test_devolucao_sem_conversao_e_sem_compra_mantem_o_motivo_de_devolucao(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    dev = _devolucao(s, caso, [dict(unidade="UN", quantidade=D("4"), unidade_trib="UN", quantidade_trib=D("4"),
                                    descricao_original="COISA SEM PESO")], refs=["9" * 44])
    _rodar(s, caso)
    cd = _contagem(s, dev.itens_criados[0])
    assert (cd.situacao, cd.motivo_codigo) == ("fora", "devolucao_sem_compra")


def test_regra_de_item_da_devolucao_em_outra_unidade_nao_vence_a_reconversao(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Macarrao", unidade="PCT")
    compra = _compra(s, caso, [dict(unidade="PCT", quantidade=D("100"), produto_canonico_id=can.id,
                                    descricao_original="MACARRAO 500G")], numero="1")
    dev = _devolucao(s, caso, [dict(unidade="KG", quantidade=D("5"), unidade_trib="KG", quantidade_trib=D("5"),
                                    descricao_original="MACARRAO 500G")], refs=[compra.chave_acesso], numero="2")
    _regra(s, caso, "item", item_nota_id=dev.itens_criados[0].id, unidade_alvo="KG", origem_peso="nenhum",
           familia_unidade="KG")
    _rodar(s, caso)
    d = _contagem(s, dev.itens_criados[0])
    assert (d.situacao, d.motivo_codigo) == ("fora", "devolucao_unidade_diferente")
    assert d.quantidade_descontada is None


def test_regra_de_produto_de_outra_unidade_do_canonico_vira_regra_nao_aplicavel(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Frango")  # conta em KG
    r = _regra(s, caso, "produto_unidade", produto_canonico_id=can.id, familia_unidade="FD", unidade_alvo="PCT",
               unidades_por_embalagem=D("10"))
    nota = _compra(s, caso, [dict(unidade="FD", quantidade=D("5"), unidade_trib="FD", quantidade_trib=D("5"),
                                  produto_canonico_id=can.id, descricao_original="FRANGO SEM PESO")])
    _rodar(s, caso)
    c = _contagem(s, nota.itens_criados[0])
    assert (c.situacao, c.motivo_codigo) == ("fora", "regra_nao_aplicavel")
    assert f"#{r.id}" in c.motivo and "PCT" in c.motivo and "KG" in c.motivo


def test_regra_de_caso_de_outra_unidade_segue_para_a_fila_com_motivo_conversao_e_sugestao(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Frango")
    _regra(s, caso, "caso_unidade", familia_unidade="FD", unidade_alvo="PCT", unidades_por_embalagem=D("10"))
    nota = _compra(s, caso, [_item(produto_canonico_id=can.id)])  # FD10 + 1KG: fila com sinais
    _rodar(s, caso)
    c = _contagem(s, nota.itens_criados[0])
    assert (c.situacao, c.motivo_codigo, c.motivo_conversao) == (
        "fora", "quantidade_sem_sugestao", "embalagem_com_contador")
    assert "10 x 1 kg" in c.evidencia_sugestao


def test_quantidades_gravadas_com_4_casas_half_up(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    can = _canonico(s, caso, "Frango")
    nota = _compra(s, caso, [dict(unidade="KG", quantidade=D("1.00005"), produto_canonico_id=can.id,
                                  descricao_original="FRANGO")])
    linhas = calcular_linhas(s, caso.id, atribuir_marcas_antes=False)
    assert linhas[0].quantidade_convertida == D("1.0001")
    _rodar(s, caso)
    assert _contagem(s, nota.itens_criados[0]).quantidade_convertida == D("1.0001")
