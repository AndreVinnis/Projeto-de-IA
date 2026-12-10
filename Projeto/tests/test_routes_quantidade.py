"""API da normalização de quantidade: fila agrupada, regras de conversão
(criar, alterar, desativar, prévia), confirmar em lote e permissões."""

import json
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.models.models import (
    ClienteCaso,
    ContagemItem,
    ItemNota,
    LogAuditoria,
    RegraConversao,
    RoleUsuario,
    StatusCadastro,
    Usuario,
)
from app.workers import tasks
from tests.test_contagem_motor import _caso, _compra, _contagem, _rodar
from tests.test_contagem_motor_quantidade import _canonico, _item

D = Decimal
BASE = "/api/contagem"


def _usuario(s, email, role):
    u = Usuario(nome=email, email=email, hashed_password="x", role=role,
                status_cadastro=StatusCadastro.APROVADO, is_active=True)
    s.add(u)
    s.commit()
    return u


def _referencias_kg(s, caso, canonico):
    """Duas compras em KG a R$ 10/kg: referência de preço do produto."""
    dados = [dict(unidade="KG", quantidade=D(q), valor_total=D(v), produto_canonico_id=canonico.id,
                  descricao_original="FRANGO") for q, v in (("100", "1000"), ("50", "500"))]
    return _compra(s, caso, dados, numero="ref" + canonico.nome_canonico)


@pytest.fixture
def cenario(db_session_factory, logar_usuario):
    """Três grupos na fila: Frango (FD10 1KG, preço desempata: sugestão média
    única, 2 itens, R$ 600), Peito (mesma assinatura com sugestões diferentes:
    mista) e um item sem canônico e sem sugestão (UN sem peso)."""
    s = db_session_factory()
    admin = _usuario(s, "admin@x.com", RoleUsuario.ADMINISTRADOR)
    comum = _usuario(s, "comum@x.com", RoleUsuario.COMUM)
    caso = _caso(s)
    frango = _canonico(s, caso, "Frango")
    peito = _canonico(s, caso, "Peito")
    _referencias_kg(s, caso, frango)
    _referencias_kg(s, caso, peito)
    nota_frango = _compra(s, caso, [_item(produto_canonico_id=frango.id, valor_total=D("300")),
                                    _item(produto_canonico_id=frango.id, valor_total=D("300"))], numero="f")
    nota_peito = _compra(s, caso, [_item(produto_canonico_id=peito.id, valor_total=D("300")),
                                   _item(produto_canonico_id=peito.id, valor_total=D("99999"))], numero="p")
    nota_solta = _compra(s, caso, [dict(unidade="UN", quantidade=D("3"), unidade_trib="UN",
                                        quantidade_trib=D("3"), descricao_original="ALGO SEM PESO",
                                        valor_total=D("50"))], numero="s")
    _rodar(s, caso)
    outro = ClienteCaso(nome_cliente="Outro", cnpj_cliente="99888777000166")
    s.add(outro)
    s.commit()
    logar_usuario(comum)
    return SimpleNamespace(
        s=s, caso=caso, outro=outro, frango=frango, peito=peito, admin=admin, comum=comum,
        itens_frango=nota_frango.itens_criados, itens_peito=nota_peito.itens_criados,
        item_solto=nota_solta.itens_criados[0], logar=logar_usuario,
    )


def _regra_frango(cenario, **extra):
    corpo = {
        "cliente_caso_id": cenario.caso.id, "escopo": "produto_unidade",
        "produto_canonico_id": cenario.frango.id, "familia_unidade": "FD", "contador": 10,
        "contador_modo": "exato", "origem_peso": "descricao", "usar_contador": True, "unidade_alvo": "KG",
    }
    corpo.update(extra)
    return corpo


def _acoes(s):
    s.expire_all()
    return [l.acao for l in s.query(LogAuditoria).order_by(LogAuditoria.id)]


# ---------------------------------------------------------------- fila


def test_pendentes_agrupa_e_ordena_por_impacto(client, cenario):
    r = client.get(f"{BASE}/quantidade/pendentes", params={"cliente_caso_id": cenario.caso.id})
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["total"] == 3 and corpo["total_itens"] == 5
    nomes = [g["produto"] for g in corpo["grupos"]]
    # Peito soma 100299, Frango 600, o item solto 50
    assert nomes == ["Peito", "Frango", None]
    peito, frango, solto = corpo["grupos"]

    assert frango["assinatura"] == {
        "familia_unidade": "FD", "contador": 10, "peso_lido_kg": "1", "produto_canonico_id": cenario.frango.id,
    }
    assert (frango["itens"], frango["notas"], D(frango["impacto_valor"])) == (2, 1, D("600"))
    assert frango["sugestao_mista"] is False
    assert D(frango["sugestao"]["fator"]) == 10 and frango["sugestao"]["unidade"] == "KG"
    assert frango["sugestao"]["confianca"] == "media" and "preço" in frango["sugestao"]["evidencia"]
    assert D(frango["impacto_kg"]) == D("60")  # 2 itens x 3 FD x fator 10
    assert frango["exemplos"] == ["FRANGO 1KG"] and frango["unidade_contagem"] == "KG"
    assert frango["motivos_conversao"] == ["embalagem_com_contador"]

    assert peito["sugestao_mista"] is True and peito["sugestao"] is None and peito["impacto_kg"] is None
    assert solto["sugestao"] is None and solto["sugestao_mista"] is False
    assert solto["assinatura"]["produto_canonico_id"] is None and solto["produto"] is None


def test_pendentes_filtros_e_paginacao(client, cenario):
    url, caso = f"{BASE}/quantidade/pendentes", cenario.caso.id
    media = client.get(url, params={"cliente_caso_id": caso, "confianca": "media"}).json()
    assert media["total_itens"] == 3  # 2 do Frango + 1 do Peito
    baixa = client.get(url, params={"cliente_caso_id": caso, "confianca": "baixa"}).json()
    assert baixa["total_itens"] == 2
    por_produto = client.get(url, params={"cliente_caso_id": caso, "produto_canonico_id": cenario.frango.id}).json()
    assert por_produto["total"] == 1
    pagina = client.get(url, params={"cliente_caso_id": caso, "limit": 1, "offset": 1}).json()
    assert pagina["total"] == 3 and [g["produto"] for g in pagina["grupos"]] == ["Frango"]
    assert client.get(url, params={"cliente_caso_id": 99999}).status_code == 404
    assert client.get(url, params={"cliente_caso_id": caso, "confianca": "alta"}).status_code == 422


def test_itens_do_grupo_paginado(client, cenario):
    params = {"cliente_caso_id": cenario.caso.id, "familia_unidade": "FD", "contador": 10,
              "peso_lido_kg": "1.000000", "produto_canonico_id": cenario.frango.id}
    r = client.get(f"{BASE}/quantidade/grupo/itens", params=params)
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["total"] == 2 and len(corpo["itens"]) == 2
    item = corpo["itens"][0]
    assert item["item_id"] == cenario.itens_frango[0].id and item["descricao_original"] == "FRANGO 1KG"
    assert D(item["quantidade"]) == 3 and D(item["fator_sugerido"]) == 10
    assert item["motivo_codigo"] == "quantidade_com_sugestao" and item["numero_nota"] == "f"
    uma = client.get(f"{BASE}/quantidade/grupo/itens", params={**params, "limit": 1, "offset": 1}).json()
    assert uma["total"] == 2 and [i["item_id"] for i in uma["itens"]] == [cenario.itens_frango[1].id]
    # sem canônico, sem peso: o item solto
    solto = client.get(f"{BASE}/quantidade/grupo/itens",
                       params={"cliente_caso_id": cenario.caso.id, "familia_unidade": "UN"}).json()
    assert [i["item_id"] for i in solto["itens"]] == [cenario.item_solto.id]


# ------------------------------------------------------------ permissões


def test_comum_le_mas_nao_escreve(client, cenario):
    assert client.get(f"{BASE}/regras", params={"cliente_caso_id": cenario.caso.id}).status_code == 200
    previa = client.post(f"{BASE}/regras/previa", json=_regra_frango(cenario))
    assert previa.status_code == 200
    assert client.post(f"{BASE}/regras", json=_regra_frango(cenario)).status_code == 403
    sem_caso = {k: v for k, v in _regra_frango(cenario).items() if k != "cliente_caso_id"}
    assert client.post(f"{BASE}/regras/1/alterar", json=sem_caso).status_code == 403
    assert client.post(f"{BASE}/regras/1/desativar").status_code == 403
    lote = {"cliente_caso_id": cenario.caso.id, "grupos": [{"produto_canonico_id": cenario.frango.id}]}
    assert client.post(f"{BASE}/quantidade/confirmar-lote", json=lote).status_code == 403
    assert cenario.s.query(RegraConversao).count() == 0
    assert _acoes(cenario.s) == []


def test_rotas_exigem_autenticacao(client, db_session_factory):
    from app.core.auth import usuario_atual_ativo
    from app.main import app
    app.dependency_overrides.pop(usuario_atual_ativo, None)
    for metodo, url in [("get", f"{BASE}/quantidade/pendentes?cliente_caso_id=1"),
                        ("get", f"{BASE}/regras?cliente_caso_id=1"),
                        ("post", f"{BASE}/regras/previa"), ("post", f"{BASE}/regras")]:
        assert getattr(client, metodo)(url).status_code == 401, url


# ---------------------------------------------------------------- prévia


def _foto(s):
    s.expire_all()
    marcas = sorted((i.id, i.marca, i.marca_origem) for i in s.query(ItemNota).all())
    contagem = sorted((c.item_nota_id, c.situacao, c.motivo_codigo, str(c.quantidade_convertida), str(c.calculado_em))
                      for c in s.query(ContagemItem).all())
    return s.query(RegraConversao).count(), contagem, marcas, s.query(LogAuditoria).count()


def test_previa_nao_escreve_nada(client, cenario):
    antes = _foto(cenario.s)
    r = client.post(f"{BASE}/regras/previa", json=_regra_frango(cenario))
    assert r.status_code == 200, r.text
    assert _foto(cenario.s) == antes
    tasks.recalcular_contagem_caso.delay.assert_not_called()


def test_previa_mostra_itens_que_entram_e_totais_antes_e_depois(client, cenario):
    corpo = client.post(f"{BASE}/regras/previa", json=_regra_frango(cenario)).json()
    assert corpo["itens_alterados"] == 2 and corpo["itens_com_a_regra"] == 2
    assert corpo["resumo"] == {"entram_na_conta": 2, "saem_da_conta": 0, "mudam_quantidade": 0}
    assert {a["item_id"] for a in corpo["amostra"]} == {i.id for i in cenario.itens_frango}
    exemplo = corpo["amostra"][0]
    assert exemplo["de"]["situacao"] == "fora" and exemplo["de"]["motivo_codigo"] == "quantidade_com_sugestao"
    assert exemplo["para"]["situacao"] == "entrou" and exemplo["para"]["unidade_final"] == "KG"
    assert D(exemplo["para"]["quantidade"]) == D("30") and D(exemplo["para"]["fator"]) == D("10")
    assert exemplo["para"]["regra_conversao_id"] is None and exemplo["para"]["aplicada_a_regra_da_previa"] is True
    (total,) = [t for t in corpo["totais"] if t["produto_canonico_id"] == cenario.frango.id]
    assert total["unidade"] == "KG"
    assert D(total["antes"]["entradas_brutas"]) == D("150")  # só as referências em KG
    assert D(total["depois"]["entradas_brutas"]) == D("210")  # + 2 x 30 kg
    assert D(total["depois"]["liquido"]) == D("210")


def test_previa_limita_a_amostra_e_conta_o_total(client, cenario):
    corpo = client.post(f"{BASE}/regras/previa", params={"limite_amostra": 1}, json=_regra_frango(cenario)).json()
    assert corpo["itens_alterados"] == 2 and len(corpo["amostra"]) == 1


def test_previa_de_regra_sem_efeito_nao_altera_nada(client, cenario):
    corpo = client.post(f"{BASE}/regras/previa", json=_regra_frango(cenario, contador=99)).json()
    assert corpo["itens_alterados"] == 0 and corpo["amostra"] == [] and corpo["totais"] == []


def test_previa_nao_conta_itens_sem_linha_de_contagem(client, cenario):
    total = cenario.s.query(ItemNota).count()
    cenario.s.query(ContagemItem).delete()
    cenario.s.commit()
    corpo = client.post(f"{BASE}/regras/previa", json=_regra_frango(cenario)).json()
    assert corpo["itens_alterados"] == 0 and corpo["itens_sem_calculo"] == total


# ------------------------------------------------------- criar / validar


def test_criar_regra_grava_log_e_enfileira_recalculo(client, cenario):
    cenario.logar(cenario.admin)
    r = client.post(f"{BASE}/regras", json=_regra_frango(cenario, observacao=" confirmado "))
    assert r.status_code == 201, r.text
    regra = r.json()
    assert regra["ativa"] is True and regra["produto"] == "Frango" and regra["observacao"] == "confirmado"
    assert regra["criado_por_id"] == cenario.admin.id and regra["peso_kg_fixo"] is None
    assert _acoes(cenario.s) == ["regra_conversao_criada"]
    log = cenario.s.query(LogAuditoria).one()
    resumo = json.loads(log.resultado_resumo)
    assert log.usuario_id == cenario.admin.id
    assert resumo["regra_id"] == regra["id"] and resumo["cliente_caso_id"] == cenario.caso.id
    assert resumo["escopo"] == "produto_unidade" and resumo["unidade_alvo"] == "KG"
    assert resumo["usar_contador"] is True and resumo["usuario_id"] == cenario.admin.id
    tasks.recalcular_contagem_caso.delay.assert_called_once_with(cenario.caso.id)
    # a regra vale no recálculo
    _rodar(cenario.s, cenario.caso)
    c = _contagem(cenario.s, cenario.itens_frango[0])
    assert (c.situacao, c.origem_fator, c.regra_conversao_id, c.quantidade_convertida) == (
        "entrou", "regra", regra["id"], D("30"))


def test_recalculo_que_falha_no_broker_nao_desfaz_a_regra(client, cenario, caplog):
    cenario.logar(cenario.admin)
    tasks.recalcular_contagem_caso.delay.side_effect = RuntimeError("broker fora")
    try:
        r = client.post(f"{BASE}/regras", json=_regra_frango(cenario))
    finally:
        tasks.recalcular_contagem_caso.delay.side_effect = None
    assert r.status_code == 201
    assert cenario.s.query(RegraConversao).count() == 1
    assert "não foi possível enfileirar o recálculo" in caplog.text


def test_validacao_em_portugues_e_escopos(client, cenario):
    cenario.logar(cenario.admin)
    url = f"{BASE}/regras"
    r = client.post(url, json=_regra_frango(cenario, origem_peso="nenhum", usar_contador=False,
                                            contador_modo="qualquer", contador=None))
    assert r.status_code == 422 and "exige o peso" in r.json()["detail"]
    r = client.post(url, json=_regra_frango(cenario, unidades_por_embalagem="10"))
    assert r.status_code == 422 and "OU" in r.json()["detail"]
    r = client.post(url, json=_regra_frango(cenario, origem_peso="fixo"))
    assert r.status_code == 422 and "Peso fixo" in r.json()["detail"]
    assert client.post(url, json=_regra_frango(cenario, peso_kg_fixo="1", origem_peso="fixo")).status_code == 201
    assert client.post(url, json=_regra_frango(cenario, escopo="geral")).status_code == 422
    assert client.post(url, json=_regra_frango(cenario, campo_novo=1)).status_code == 422
    assert client.post(url, json=_regra_frango(cenario, peso_kg_fixo="-1", origem_peso="fixo")).status_code == 422
    r = client.post(url, json=_regra_frango(cenario, escopo="item", item_nota_id=None))
    assert r.status_code == 422 and "exige o item" in r.json()["detail"]
    assert client.post(url, json=_regra_frango(cenario, cliente_caso_id=99999)).status_code == 404


def test_escopo_item_e_produto_precisam_ser_do_caso(client, cenario):
    cenario.logar(cenario.admin)
    url = f"{BASE}/regras"
    nota_outro = _compra(cenario.s, cenario.outro, [_item()], numero="o")
    outro_item = nota_outro.itens_criados[0]
    base = {"cliente_caso_id": cenario.caso.id, "escopo": "item", "origem_peso": "fixo",
            "peso_kg_fixo": "10", "unidade_alvo": "KG"}
    r = client.post(url, json={**base, "item_nota_id": outro_item.id})
    assert r.status_code == 422 and "não pertence ao caso" in r.json()["detail"]
    assert client.post(url, json={**base, "item_nota_id": 987654}).status_code == 404
    assert client.post(url, json={**base, "item_nota_id": cenario.itens_frango[0].id}).status_code == 201

    canonico_outro = _canonico(cenario.s, cenario.outro, "Frango do outro")
    r = client.post(url, json=_regra_frango(cenario, produto_canonico_id=canonico_outro.id))
    assert r.status_code == 422 and "não pertence ao caso" in r.json()["detail"]
    assert client.post(url, json=_regra_frango(cenario, produto_canonico_id=987654)).status_code == 404


# ------------------------------------------------- alterar / desativar / listar


def _criar(client, cenario, **extra):
    cenario.logar(cenario.admin)
    return client.post(f"{BASE}/regras", json=_regra_frango(cenario, **extra)).json()


def _sem_caso(corpo):
    return {k: v for k, v in corpo.items() if k != "cliente_caso_id"}


def test_alterar_desativa_a_antiga_e_cria_a_nova_na_mesma_transacao(client, cenario):
    antiga = _criar(client, cenario)
    tasks.recalcular_contagem_caso.delay.reset_mock()
    corpo = _sem_caso(_regra_frango(cenario, origem_peso="fixo", peso_kg_fixo="1", usar_contador=True))
    r = client.post(f"{BASE}/regras/{antiga['id']}/alterar", json=corpo)
    assert r.status_code == 200, r.text
    nova = r.json()
    assert nova["id"] != antiga["id"] and nova["substitui_regra_id"] == antiga["id"] and nova["ativa"] is True
    assert nova["cliente_caso_id"] == cenario.caso.id and nova["origem_peso"] == "fixo"
    cenario.s.expire_all()
    velha = cenario.s.get(RegraConversao, antiga["id"])
    assert velha.ativa is False and velha.desativada_por_id == cenario.admin.id and velha.desativada_em is not None
    assert _acoes(cenario.s) == ["regra_conversao_criada", "regra_conversao_alterada"]
    resumo = json.loads(cenario.s.query(LogAuditoria).order_by(LogAuditoria.id.desc()).first().resultado_resumo)
    assert resumo["regra_id"] == nova["id"] and resumo["regra_antiga_id"] == antiga["id"]
    assert resumo["substitui_regra_id"] == antiga["id"]
    tasks.recalcular_contagem_caso.delay.assert_called_once_with(cenario.caso.id)
    # alterar uma regra já inativa: 409
    assert client.post(f"{BASE}/regras/{antiga['id']}/alterar", json=corpo).status_code == 409
    assert client.post(f"{BASE}/regras/987654/alterar", json=corpo).status_code == 404


def test_alterar_com_corpo_invalido_nao_desativa_a_antiga(client, cenario):
    antiga = _criar(client, cenario)
    corpo = _sem_caso(_regra_frango(cenario, origem_peso="nenhum", usar_contador=False,
                                    contador_modo="qualquer", contador=None))
    assert client.post(f"{BASE}/regras/{antiga['id']}/alterar", json=corpo).status_code == 422
    cenario.s.expire_all()
    assert cenario.s.get(RegraConversao, antiga["id"]).ativa is True
    assert cenario.s.query(RegraConversao).count() == 1


def test_desativar_grava_log_e_da_409_na_segunda_vez(client, cenario):
    regra = _criar(client, cenario)
    tasks.recalcular_contagem_caso.delay.reset_mock()
    r = client.post(f"{BASE}/regras/{regra['id']}/desativar")
    assert r.status_code == 200 and r.json()["ativa"] is False
    assert _acoes(cenario.s) == ["regra_conversao_criada", "regra_conversao_desativada"]
    tasks.recalcular_contagem_caso.delay.assert_called_once_with(cenario.caso.id)
    segunda = client.post(f"{BASE}/regras/{regra['id']}/desativar")
    assert segunda.status_code == 409
    assert _acoes(cenario.s) == ["regra_conversao_criada", "regra_conversao_desativada"]
    assert client.post(f"{BASE}/regras/987654/desativar").status_code == 404
    # a regra nunca é apagada e o recálculo volta a deixar o item na fila
    assert cenario.s.query(RegraConversao).count() == 1
    _rodar(cenario.s, cenario.caso)
    assert _contagem(cenario.s, cenario.itens_frango[0]).situacao == "fora"


def test_listar_regras_filtra_por_ativa_e_ordena_da_mais_nova(client, cenario):
    primeira = _criar(client, cenario)
    segunda = _criar(client, cenario, contador=11)
    client.post(f"{BASE}/regras/{primeira['id']}/desativar")
    url, caso = f"{BASE}/regras", cenario.caso.id
    todas = client.get(url, params={"cliente_caso_id": caso}).json()
    assert todas["total"] == 2 and [r["id"] for r in todas["itens"]] == [segunda["id"], primeira["id"]]
    ativas = client.get(url, params={"cliente_caso_id": caso, "ativas": "true"}).json()
    assert [r["id"] for r in ativas["itens"]] == [segunda["id"]]
    inativas = client.get(url, params={"cliente_caso_id": caso, "ativas": "false"}).json()
    assert [r["id"] for r in inativas["itens"]] == [primeira["id"]]
    assert client.get(url, params={"cliente_caso_id": cenario.outro.id}).json()["total"] == 0


# ------------------------------------------------------ confirmar em lote


def _lote(cenario, *grupos):
    return {"cliente_caso_id": cenario.caso.id, "grupos": list(grupos)}


def _assinatura_frango(cenario):
    return {"familia_unidade": "FD", "contador": 10, "peso_lido_kg": "1", "produto_canonico_id": cenario.frango.id}


def test_lote_confirma_a_media_e_ignora_mista_e_sem_sugestao(client, cenario):
    cenario.logar(cenario.admin)
    solto = {"familia_unidade": "UN", "contador": None, "peso_lido_kg": None, "produto_canonico_id": None}
    peito = {**_assinatura_frango(cenario), "produto_canonico_id": cenario.peito.id}
    ausente = {"familia_unidade": "CX", "contador": None, "peso_lido_kg": None, "produto_canonico_id": None}
    r = client.post(f"{BASE}/quantidade/confirmar-lote",
                    json=_lote(cenario, _assinatura_frango(cenario), peito, solto, ausente))
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert len(corpo["criadas"]) == 1 and corpo["itens_confirmados"] == 2
    criada = corpo["criadas"][0]
    assert criada["itens"] == 2 and criada["assinatura"] == _assinatura_frango(cenario)
    regra = criada["regra"]
    assert regra["escopo"] == "produto_unidade" and regra["produto_canonico_id"] == cenario.frango.id
    assert regra["unidade_alvo"] == "KG" and regra["familia_unidade"] == "FD"
    assert (regra["contador_modo"], regra["contador"], regra["usar_contador"], regra["origem_peso"]) == (
        "exato", 10, True, "descricao")
    motivos = [i["motivo"] for i in corpo["ignoradas"]]
    assert len(motivos) == 3
    assert any("mista" in m for m in motivos)
    assert any("sem sugestão" in m for m in motivos)
    assert any("não está mais na fila" in m for m in motivos)
    assert _acoes(cenario.s) == ["regra_conversao_criada"]
    tasks.recalcular_contagem_caso.delay.assert_called_once_with(cenario.caso.id)
    # depois do recálculo o grupo entra na conta com o fator sugerido
    _rodar(cenario.s, cenario.caso)
    for item in cenario.itens_frango:
        c = _contagem(cenario.s, item)
        assert (c.situacao, c.quantidade_convertida, c.fator, c.origem_fator) == ("entrou", D("30"), D("10"), "regra")
    pendentes = client.get(f"{BASE}/quantidade/pendentes", params={"cliente_caso_id": cenario.caso.id}).json()
    assert pendentes["total"] == 2


def test_lote_sem_canonico_cria_uma_regra_de_item_por_item(client, db_session_factory, logar_usuario):
    s = db_session_factory()
    admin = _usuario(s, "admin@x.com", RoleUsuario.ADMINISTRADOR)
    caso = _caso(s)
    ref = [dict(unidade="KG", quantidade=D(q), valor_total=D(v), descricao_original="FRANGO 1KG")
           for q, v in (("100", "1000"), ("50", "500"))]
    _compra(s, caso, ref, numero="ref")
    nota = _compra(s, caso, [_item(valor_total=D("300")), _item(valor_total=D("300"))], numero="x")
    _rodar(s, caso)
    logar_usuario(admin)
    assinatura = {"familia_unidade": "FD", "contador": 10, "peso_lido_kg": "1", "produto_canonico_id": None}
    r = client.post(f"{BASE}/quantidade/confirmar-lote", json={"cliente_caso_id": caso.id, "grupos": [assinatura]})
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert len(corpo["criadas"]) == 2 and corpo["ignoradas"] == [] and corpo["itens_confirmados"] == 2
    regras = [c["regra"] for c in corpo["criadas"]]
    assert {r_["escopo"] for r_ in regras} == {"item"}
    assert {r_["item_nota_id"] for r_ in regras} == {i.id for i in nota.itens_criados}
    assert {D(r_["peso_kg_fixo"]) for r_ in regras} == {D("10")}
    assert _acoes(s) == ["regra_conversao_criada"] * 2
    _rodar(s, caso)
    for item in nota.itens_criados:
        c = _contagem(s, item)
        assert (c.situacao, c.quantidade_convertida, c.regra_escopo) == ("entrou", D("30"), "item")


def test_lote_recusa_regra_de_produto_que_sobreporia_itens_ja_calculados(client, cenario):
    # FD10 com uTrib KG confiável (qTrib != qCom) entra na conta pela conversão
    # automática: uma regra de produto FD10 do mesmo canônico o sobreporia.
    _compra(cenario.s, cenario.caso, [dict(unidade="FD10", quantidade=D("2"), unidade_trib="KG",
                                           quantidade_trib=D("20"), descricao_original="FRANGO CX",
                                           produto_canonico_id=cenario.frango.id, valor_total=D("200"))],
            numero="auto")
    _rodar(cenario.s, cenario.caso)
    cenario.logar(cenario.admin)
    r = client.post(f"{BASE}/quantidade/confirmar-lote", json=_lote(cenario, _assinatura_frango(cenario)))
    corpo = r.json()
    assert corpo["criadas"] == [] and "atingiria 1 itens de outros grupos" in corpo["ignoradas"][0]["motivo"]
    assert cenario.s.query(RegraConversao).count() == 0


def test_lote_limites_dao_422(client, cenario, monkeypatch):
    cenario.logar(cenario.admin)
    url = f"{BASE}/quantidade/confirmar-lote"
    assert client.post(url, json=_lote(cenario)).status_code == 422  # lista vazia
    grupos = [{"familia_unidade": "FD", "contador": n} for n in range(51)]
    assert client.post(url, json=_lote(cenario, *grupos)).status_code == 422
    assert client.post(url, json=_lote(cenario, *grupos[:50])).status_code == 200
    monkeypatch.setattr("app.api.routes_quantidade.MAX_ITENS_LOTE", 1)
    r = client.post(url, json=_lote(cenario, _assinatura_frango(cenario)))
    assert r.status_code == 422 and "limite" in r.json()["detail"]
    assert cenario.s.query(RegraConversao).count() == 0
