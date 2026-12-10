"""Correções da revisão crítica da normalização de quantidade: confirmar em lote
não atinge outros grupos, prévia com desempate e alteração, unidade alvo x
unidade de contagem, duplicidade e concorrência de regras, aviso de recálculo,
n inteiro no lote e nomes dos autores na lista de regras."""

from decimal import Decimal

from app.api import routes_quantidade
from app.api.routes_quantidade import _candidatos_de_regra, _regra_travada
from app.models.models import ProdutoCanonico, RegraConversao
from tests.test_contagem_motor import _compra, _contagem, _rodar
from tests.test_contagem_motor_quantidade import _item
from tests.test_routes_quantidade import (  # noqa: F401 (fixture)
    BASE,
    _assinatura_frango,
    _lote,
    _regra_frango,
    cenario,
)

D = Decimal


def _criar(client, corpo):
    r = client.post(f"{BASE}/regras", json=corpo)
    assert r.status_code == 201, r.text
    return r.json()


# ------------------------------------------------- 1. lote não atinge outros grupos


def test_lote_ignora_grupo_cuja_regra_de_produto_atingiria_outro_grupo_da_fila(client, cenario):
    # Outro grupo da fila do mesmo canônico, mesma família e contador, outro peso (500G).
    _compra(cenario.s, cenario.caso, [_item(produto_canonico_id=cenario.frango.id, descricao_original="FRANGO 500G",
                                            valor_total=D("15"))], numero="b")
    _rodar(cenario.s, cenario.caso)
    cenario.logar(cenario.admin)
    corpo = client.post(f"{BASE}/quantidade/confirmar-lote", json=_lote(cenario, _assinatura_frango(cenario))).json()
    assert corpo["criadas"] == []
    assert "atingiria 1 itens de outros grupos; use Criar regra com prévia" in corpo["ignoradas"][0]["motivo"]
    assert cenario.s.query(RegraConversao).count() == 0


def test_lote_sem_outros_grupos_continua_criando_a_regra_de_produto(client, cenario):
    cenario.logar(cenario.admin)
    corpo = client.post(f"{BASE}/quantidade/confirmar-lote", json=_lote(cenario, _assinatura_frango(cenario))).json()
    assert len(corpo["criadas"]) == 1 and corpo["ignoradas"] == []


# ------------------------------------------------- 2. prévia: desempate e alteração


def test_previa_da_regra_nova_vence_o_desempate_como_a_gravada(client, cenario):
    cenario.logar(cenario.admin)
    _criar(client, _regra_frango(cenario))  # R1: FD10 -> 10 x 1 kg
    _rodar(cenario.s, cenario.caso)
    nova = _regra_frango(cenario, usar_contador=False)  # lê o peso como o total do fardo
    previa = client.post(f"{BASE}/regras/previa", json=nova).json()
    assert previa["itens_com_a_regra"] == 2 and previa["itens_alterados"] == 2
    assert all(a["para"]["aplicada_a_regra_da_previa"] for a in previa["amostra"])
    assert {D(a["para"]["quantidade"]) for a in previa["amostra"]} == {D("3")}
    # gravada, vence do mesmo jeito
    _criar(client, nova)
    _rodar(cenario.s, cenario.caso)
    assert _contagem(cenario.s, cenario.itens_frango[0]).quantidade_convertida == D("3")


def test_previa_de_alteracao_tira_a_regra_substituida_das_ativas(client, cenario):
    cenario.logar(cenario.admin)
    r1 = _criar(client, _regra_frango(cenario))
    _rodar(cenario.s, cenario.caso)
    inutil = _regra_frango(cenario, contador=99)  # não casa com FD10
    sem_substituir = client.post(f"{BASE}/regras/previa", json=inutil).json()
    assert sem_substituir["itens_alterados"] == 0  # a R1 continua valendo
    alterando = client.post(f"{BASE}/regras/previa", json={**inutil, "substitui_regra_id": r1["id"]}).json()
    assert alterando["itens_alterados"] == 2 and alterando["resumo"]["saem_da_conta"] == 2


def test_previa_com_regra_a_substituir_de_outro_caso_ou_inexistente(client, cenario):
    cenario.logar(cenario.admin)
    outra = _criar(client, {**_regra_frango(cenario), "escopo": "caso_unidade", "produto_canonico_id": None})
    cenario.s.expire_all()
    cenario.s.get(RegraConversao, outra["id"]).cliente_caso_id = cenario.outro.id
    cenario.s.commit()
    corpo = {**_regra_frango(cenario), "substitui_regra_id": outra["id"]}
    assert client.post(f"{BASE}/regras/previa", json=corpo).status_code == 422
    assert client.post(f"{BASE}/regras/previa", json={**corpo, "substitui_regra_id": 99999}).status_code == 404


# ------------------------------------------------- 4. unidade alvo x unidade de contagem


def test_criar_regra_de_produto_em_unidade_diferente_da_contagem_e_422(client, cenario):
    cenario.logar(cenario.admin)
    corpo = _regra_frango(cenario, unidade_alvo="PCT", origem_peso="nenhum", usar_contador=False,
                          unidades_por_embalagem="10")
    r = client.post(f"{BASE}/regras", json=corpo)
    assert r.status_code == 422 and "PCT" in r.json()["detail"] and "KG" in r.json()["detail"]
    assert client.post(f"{BASE}/regras/previa", json=corpo).status_code == 422
    assert cenario.s.query(RegraConversao).count() == 0


def test_alterar_regra_para_unidade_diferente_da_contagem_e_422(client, cenario):
    cenario.logar(cenario.admin)
    r1 = _criar(client, _regra_frango(cenario))
    corpo = _regra_frango(cenario, unidade_alvo="PCT", origem_peso="nenhum", usar_contador=False,
                          unidades_por_embalagem="10")
    corpo.pop("cliente_caso_id")
    assert client.post(f"{BASE}/regras/{r1['id']}/alterar", json=corpo).status_code == 422
    cenario.s.expire_all()
    assert cenario.s.get(RegraConversao, r1["id"]).ativa is True


def test_patch_unidade_contagem_da_409_com_regra_ativa_de_produto_em_outra_unidade(client, cenario):
    cenario.logar(cenario.admin)
    r1 = _criar(client, _regra_frango(cenario))
    r = client.patch(f"/api/produtos/canonicos/{cenario.frango.id}", json={"unidade_contagem": "PCT"})
    assert r.status_code == 409 and "desative ou altere as regras" in r.json()["detail"]
    cenario.s.expire_all()
    assert cenario.s.get(ProdutoCanonico, cenario.frango.id).unidade_contagem == "KG"
    # desativada a regra, a mudança passa
    assert client.post(f"{BASE}/regras/{r1['id']}/desativar").status_code == 200
    assert client.patch(f"/api/produtos/canonicos/{cenario.frango.id}",
                        json={"unidade_contagem": "PCT"}).status_code == 200


def test_patch_unidade_contagem_nao_se_importa_com_regra_de_item_ou_de_caso(client, cenario):
    cenario.logar(cenario.admin)
    _criar(client, {**_regra_frango(cenario), "escopo": "caso_unidade", "produto_canonico_id": None})
    assert client.patch(f"/api/produtos/canonicos/{cenario.frango.id}",
                        json={"unidade_contagem": "PCT"}).status_code == 200


def test_lote_ignora_o_grupo_quando_a_unidade_de_contagem_do_canonico_mudou(client, cenario):
    # A fila foi calculada com o produto em KG; depois a unidade mudou (sem recálculo ainda).
    cenario.frango.unidade_contagem = "PCT"
    cenario.s.commit()
    cenario.logar(cenario.admin)
    corpo = client.post(f"{BASE}/quantidade/confirmar-lote", json=_lote(cenario, _assinatura_frango(cenario))).json()
    assert corpo["criadas"] == []
    assert "conta em PCT" in corpo["ignoradas"][0]["motivo"]
    assert cenario.s.query(RegraConversao).count() == 0


# ------------------------------------------------- 7. duplicidade e concorrência


def test_criar_regra_identica_a_uma_ativa_da_409(client, cenario):
    cenario.logar(cenario.admin)
    primeira = _criar(client, _regra_frango(cenario))
    r = client.post(f"{BASE}/regras", json={**_regra_frango(cenario), "observacao": "outra observação"})
    assert r.status_code == 409 and f"#{primeira['id']}" in r.json()["detail"]
    assert cenario.s.query(RegraConversao).count() == 1
    # desativada, pode criar de novo
    client.post(f"{BASE}/regras/{primeira['id']}/desativar")
    assert client.post(f"{BASE}/regras", json=_regra_frango(cenario)).status_code == 201


def test_alterar_para_campos_de_outra_regra_ativa_da_409(client, cenario):
    cenario.logar(cenario.admin)
    r1 = _criar(client, _regra_frango(cenario))
    r2 = _criar(client, _regra_frango(cenario, usar_contador=False))
    corpo = _regra_frango(cenario)
    corpo.pop("cliente_caso_id")
    r = client.post(f"{BASE}/regras/{r2['id']}/alterar", json=corpo)
    assert r.status_code == 409 and f"#{r1['id']}" in r.json()["detail"]
    cenario.s.expire_all()
    assert cenario.s.get(RegraConversao, r2["id"]).ativa is True


def test_lote_nao_cria_regra_identica_a_uma_ativa(client, cenario):
    cenario.logar(cenario.admin)
    _criar(client, _regra_frango(cenario))  # a mesma que o lote derivaria (worker mockado: fila intacta)
    corpo = client.post(f"{BASE}/quantidade/confirmar-lote", json=_lote(cenario, _assinatura_frango(cenario))).json()
    assert corpo["criadas"] == [] and "idêntica" in corpo["ignoradas"][0]["motivo"]
    assert cenario.s.query(RegraConversao).count() == 1


def test_lote_duas_vezes_nao_duplica(client, cenario):
    cenario.logar(cenario.admin)
    primeira = client.post(f"{BASE}/quantidade/confirmar-lote", json=_lote(cenario, _assinatura_frango(cenario))).json()
    segunda = client.post(f"{BASE}/quantidade/confirmar-lote", json=_lote(cenario, _assinatura_frango(cenario))).json()
    assert len(primeira["criadas"]) == 1 and segunda["criadas"] == []
    assert cenario.s.query(RegraConversao).filter(RegraConversao.ativa.is_(True)).count() == 1


def test_duas_alteracoes_da_mesma_regra_geram_so_uma_sucessora(client, cenario):
    cenario.logar(cenario.admin)
    r1 = _criar(client, _regra_frango(cenario))
    corpo_a = _regra_frango(cenario, usar_contador=False)
    corpo_b = _regra_frango(cenario, contador=11)
    for c in (corpo_a, corpo_b):
        c.pop("cliente_caso_id")
    assert client.post(f"{BASE}/regras/{r1['id']}/alterar", json=corpo_a).status_code == 200
    assert client.post(f"{BASE}/regras/{r1['id']}/alterar", json=corpo_b).status_code == 409
    assert cenario.s.query(RegraConversao).filter(RegraConversao.substitui_regra_id == r1["id"]).count() == 1


def test_alterar_e_desativar_releem_a_regra_do_banco(db_session_factory, cenario):
    # Sessão com a regra em cache (ativa) e outra sessão que a desativa: a trava relê.
    r = RegraConversao(cliente_caso_id=cenario.caso.id, escopo="caso_unidade", familia_unidade="FD",
                       unidade_alvo="KG", origem_peso="descricao", ativa=True)
    cenario.s.add(r)
    cenario.s.commit()
    velha = db_session_factory()
    assert velha.get(RegraConversao, r.id).ativa is True
    outra = db_session_factory()
    outra.get(RegraConversao, r.id).ativa = False
    outra.commit()
    assert _regra_travada(velha, r.id).ativa is False


# ------------------------------------------------- 8. aviso da prévia


def test_previa_avisa_quando_ha_recalculo_pendente_ou_falha(client, cenario, trava_contagem):
    assert client.post(f"{BASE}/regras/previa", json=_regra_frango(cenario)).json()["aviso"] is None
    trava_contagem.sujos.add(cenario.caso.id)
    aviso = client.post(f"{BASE}/regras/previa", json=_regra_frango(cenario)).json()["aviso"]
    assert "recálculo" in aviso and "desatualizada" in aviso
    trava_contagem.sujos.clear()
    trava_contagem.falhas[cenario.caso.id] = "banco fora do ar"
    aviso = client.post(f"{BASE}/regras/previa", json=_regra_frango(cenario)).json()["aviso"]
    assert "falhou" in aviso and "banco fora do ar" in aviso


def test_estado_recalculo_informa_trava_e_horario_do_ultimo_calculo(client, cenario, trava_contagem):
    url = f"{BASE}/quantidade/estado-recalculo?cliente_caso_id={cenario.caso.id}"
    corpo = client.get(url).json()
    assert corpo["recalculando"] is False and corpo["ultima_falha"] is None
    antes = corpo["calculado_em"]
    _rodar(cenario.s, cenario.caso)
    depois = client.get(url).json()["calculado_em"]
    assert depois is not None and depois != antes
    trava_contagem.sujos.add(cenario.caso.id)
    assert client.get(url).json()["recalculando"] is True
    assert client.get(f"{BASE}/quantidade/estado-recalculo?cliente_caso_id=999999").status_code == 404


def test_previa_quantiza_em_4_casas_antes_de_comparar(client, cenario):
    # 1,00005 kg: o motor grava 1,0001; a prévia de uma regra sem efeito não vê diferença.
    _compra(cenario.s, cenario.caso, [dict(unidade="KG", quantidade=D("1.00005"), valor_total=D("10"),
                                           produto_canonico_id=cenario.frango.id, descricao_original="FRANGO")],
            numero="q")
    _rodar(cenario.s, cenario.caso)
    corpo = client.post(f"{BASE}/regras/previa", json=_regra_frango(cenario, contador=99)).json()
    assert corpo["itens_alterados"] == 0


# ------------------------------------------------- 10. n inteiro no lote


def test_lote_so_deriva_regra_por_descricao_com_n_inteiro():
    candidatos = _candidatos_de_regra("FD", None, D("0.5"), "KG", D("1"))
    assert [c["origem_peso"] for c in candidatos] == ["fixo"]  # n = 0,5 não vale
    candidatos = _candidatos_de_regra("FD", None, D("2.5"), "KG", D("0.5"))
    assert [(c["origem_peso"], c["unidades_por_embalagem"]) for c in candidatos][0] == ("descricao", D("5"))
    # contagem em unidades (PCT): fator fracionário não vira "unidades por embalagem"
    assert _candidatos_de_regra("FD", None, D("2.5"), "PCT", None) == []
    assert [c["unidades_por_embalagem"] for c in _candidatos_de_regra("FD", None, D("10"), "PCT", None)] == [D("10")]


# ------------------------------------------------- 13. nomes dos autores


def test_listar_regras_traz_nome_de_quem_criou_e_de_quem_desativou(client, cenario):
    cenario.logar(cenario.admin)
    r1 = _criar(client, _regra_frango(cenario))
    client.post(f"{BASE}/regras/{r1['id']}/desativar")
    cenario.logar(cenario.comum)
    (regra,) = client.get(f"{BASE}/regras", params={"cliente_caso_id": cenario.caso.id}).json()["itens"]
    assert regra["criado_por_nome"] == "admin@x.com" and regra["desativada_por_nome"] == "admin@x.com"
    assert routes_quantidade  # módulo importado para os testes acima


# ------------------------------------------------- A. canônico efetivo no lote


def test_lote_nao_resolve_devolucao_na_fila_com_o_canonico_efetivo_da_compra(client, db_session_factory, logar_usuario):
    from app.models.models import RoleUsuario
    from tests.test_contagem_motor import _devolucao
    from tests.test_contagem_motor_quantidade import _canonico
    from tests.test_routes_quantidade import _usuario

    s = db_session_factory()
    admin = _usuario(s, "adm@x.com", RoleUsuario.ADMINISTRADOR)
    caso = _caso_novo(s)
    frango = _canonico(s, caso, "Frango")
    ref = _compra(s, caso, [dict(unidade="KG", quantidade=D(q), valor_total=D(v), produto_canonico_id=frango.id,
                                 descricao_original="FRANGO", cean="7891000100103")
                            for q, v in (("100", "1000"), ("50", "500"))], numero="p")
    _compra(s, caso, [_item(produto_canonico_id=frango.id, valor_total=D("300"))], numero="a")
    dev = _devolucao(s, caso, [_item(descricao_original="FRANGO 500G", quantidade=D("1"), quantidade_trib=D("1"),
                                     valor_total=D("5"), cean="7891000100103")], refs=[ref.chave_acesso], numero="d")
    _rodar(s, caso)
    cd = _contagem(s, dev.itens_criados[0])
    assert cd.produto_canonico_id == frango.id and cd.motivo_codigo in ("quantidade_sem_sugestao", "quantidade_com_sugestao")
    logar_usuario(admin)
    assin = {"familia_unidade": "FD", "contador": 10, "peso_lido_kg": "1", "produto_canonico_id": frango.id}
    r = client.post(f"{BASE}/quantidade/confirmar-lote", json={"cliente_caso_id": caso.id, "grupos": [assin]}).json()
    assert r["criadas"] == [] and "atingiria 1 itens de outros grupos" in r["ignoradas"][0]["motivo"]


def _caso_novo(s):
    from tests.test_contagem_motor import _caso

    return _caso(s)
