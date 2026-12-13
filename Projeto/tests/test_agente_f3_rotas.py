"""Política de aprendizagem e rotas administrativas do vocabulário."""

import json
from decimal import Decimal

import pytest

from app.agente import aprendizagem
from app.agente.acoes import AtivarRegra, DesativarRegra, ProporRegra, RejeitarRegra
from app.agente.agente import AgenteNormalizacao
from app.agente.estado import EstadoAgente, RegraVocab
from app.agente.percepcoes import DecisaoRegra, DecisaoSugestao, JanelaExpirou, UploadConcluido
from app.contagem import triagem_nucleo as nucleo
from app.contagem import triagem
from app.models.models import (
    ClienteCaso, ItemNota, LogAuditoria, Nota, ProdutoCanonico, RegraVocabulario,
    RoleUsuario, StatusCadastro, StatusRevisao, SugestaoNormalizacao, TipoNota, Usuario,
)
from app.workers import tasks
from tests.test_routes_produtos_sugestoes_lista import _criar_caso, _criar_sugestao, _criar_usuario


def _admin(db):
    admin = Usuario(
        nome="Administradora", email="admin-agente@example.com", hashed_password="x",
        role=RoleUsuario.ADMINISTRADOR, status_cadastro=StatusCadastro.APROVADO, is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


def _estado(**kwargs):
    base = dict(cliente_caso_id=1, modo="ativo", disparo="manual", janela_segundos=60)
    base.update(kwargs)
    return EstadoAgente(**base)


def test_politica_decide_independente_do_disparo_manual():
    sugestao = DecisaoSugestao(
        1, 5, "ia", "confirmada", 9, 9, "ARROZ BRANCO T1", "Arroz Branco Tipo 1",
        (aprendizagem.Mapeamento("T1", "TIPO 1"),), 3,
    )
    agente = AgenteNormalizacao(_estado())
    assert agente.passo(UploadConcluido(1, "lote")) == []
    assert agente.passo(JanelaExpirou(1, "marca")) == []
    assert agente.passo(sugestao) == [ProporRegra(1, "T1", "TIPO 1", 5)]


@pytest.mark.parametrize("modo", ["desligado", "sombra", "ativo"])
@pytest.mark.parametrize(
    ("decisao", "esperado"),
    [("ativar", AtivarRegra), ("rejeitar", RejeitarRegra), ("desativar", DesativarRegra)],
)
def test_politica_decisao_regra_em_todos_os_modos(modo, decisao, esperado):
    acao = AgenteNormalizacao(_estado(modo=modo)).passo(DecisaoRegra(1, 8, decisao, 4, "motivo"))
    assert len(acao) == 1 and isinstance(acao[0], esperado)


def _contexto(historico=(), canonicos=(), ncm="10063021"):
    listas = triagem.listas_do_fiscalis()
    grupos = tuple(
        nucleo.GrupoHistorico(
            nucleo.normalizar(descricao), nucleo.chave_de_triagem(descricao, None, *listas),
            "", ncm, canonico_id, 1,
        )
        for descricao, canonico_id in historico
    )
    return nucleo.ContextoTriagem(
        grupos,
        tuple(nucleo.CanonicoTriagem(i, nome, None, frozenset({ncm[:4]}), 1) for i, nome in canonicos),
        frozenset(),
        *listas,
    )


def test_previa_conta_conflito_direto_e_pendente_resolvido():
    candidata = aprendizagem.RegraCandidata("T1", "TIPO 1")
    contexto = _contexto(
        [("ARROZ BRANCO TIPO 1", 10)],
        [(10, "Arroz Branco Tipo 1"), (11, "Feijão Preto")],
    )
    itens = [
        aprendizagem.ItemPrevia(nucleo.ItemTriagem(1, "ARROZ BRANCO T1", None, "10063021"), 11),
        aprendizagem.ItemPrevia(nucleo.ItemTriagem(2, "ARROZ BRANCO T1", None, "10063021"), None),
    ]
    resultado = aprendizagem.calcular_previa(candidata, (), itens, contexto)
    assert resultado.itens_tocados == 2
    assert resultado.conflitos == 1
    assert resultado.itens_em_conflito == (1,)
    assert resultado.pendentes_resolvidos == 1
    repetidos = [
        aprendizagem.ItemPrevia(
            nucleo.ItemTriagem(i, "ARROZ BRANCO T1", None, "10063021"), 11,
        )
        for i in range(205)
    ]
    resultado_grande = aprendizagem.calcular_previa(candidata, (), repetidos, contexto)
    assert resultado_grande.conflitos == 205
    assert len(resultado_grande.itens_em_conflito) == 200


def test_confirmar_sugestao_cria_uma_proposta_e_deduplica_lote(
    client, db_session_factory, logar_usuario, caplog, monkeypatch,
):
    from app.core.config import settings

    monkeypatch.setattr(settings, "agente_modo", "ativo")
    db = db_session_factory()
    usuario = _criar_usuario(db, "revisor-f3@example.com")
    caso = _criar_caso(db, "Caso mapeamento")
    primeira, item, canonico, _ = _criar_sugestao(
        db, caso.id, "2" * 44, "ARROZ BRANCO T1", "Arroz Branco Tipo 1",
    )
    primeira.origem = "ia"
    primeira.mapeamentos_ia = json.dumps([{"de": "T1", "para": "TIPO 1"}])
    segunda, _, _, _ = _criar_sugestao(
        db, caso.id, "3" * 44, "ARROZ BRANCO T1", "Arroz Branco Tipo 1 Especial",
    )
    segunda.origem = "ia"
    segunda.mapeamentos_ia = primeira.mapeamentos_ia
    ids = [primeira.id, segunda.id]
    db.commit()
    db.close()
    logar_usuario(usuario)

    resposta = client.post("/api/produtos/sugestoes/lote/confirmar", json={"ids": ids})

    assert resposta.status_code == 200
    lista = client.get(f"/api/agente/vocabulario?cliente_caso_id={caso.id}&status=proposta")
    assert lista.status_code == 200
    assert lista.json()["itens"][0]["descricao_origem"] == "ARROZ BRANCO T1"
    assert lista.json()["itens"][0]["nome_canonico_origem"] == "Arroz Branco Tipo 1"
    db = db_session_factory()
    propostas = db.query(RegraVocabulario).filter_by(cliente_caso_id=caso.id, status="proposta").all()
    assert [(r.termo_origem, r.termo_destino, r.sugestao_origem_id) for r in propostas] == [
        ("T1", "TIPO 1", primeira.id),
    ], caplog.text
    assert db.get(ItemNota, item.id).produto_canonico_id == canonico.id
    db.close()


def test_par_rejeitado_nao_volta_a_ser_proposto(client, db_session_factory, logar_usuario, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "agente_modo", "ativo")
    db = db_session_factory()
    revisor = _criar_usuario(db, "par-rejeitado-revisor@example.com")
    admin = _admin(db)
    caso = _criar_caso(db, "Caso par rejeitado")
    primeira, _, _, _ = _criar_sugestao(db, caso.id, "c" * 44, "ARROZ T1", "Arroz Tipo 1")
    primeira.origem = "ia"
    primeira.mapeamentos_ia = json.dumps([{"de": "T1", "para": "TIPO 1"}])
    db.commit()
    primeira_id = primeira.id
    db.close()
    logar_usuario(revisor)
    assert client.post(f"/api/produtos/sugestoes/{primeira_id}/confirmar").status_code == 200
    with db_session_factory() as db:
        proposta = db.query(RegraVocabulario).filter_by(cliente_caso_id=caso.id).one()
        proposta_id = proposta.id
    logar_usuario(admin)
    assert client.post(
        f"/api/agente/vocabulario/{proposta_id}/rejeitar", json={"motivo": "Abreviação ambígua"}
    ).status_code == 200

    db = db_session_factory()
    segunda, _, _, _ = _criar_sugestao(
        db, caso.id, "d" * 44, "ARROZ T1", "Arroz Tipo 1 Especial",
    )
    segunda.origem = "ia"
    segunda.mapeamentos_ia = json.dumps([{"de": "T1", "para": "TIPO 1"}])
    db.commit()
    segunda_id = segunda.id
    db.close()
    logar_usuario(revisor)
    assert client.post(f"/api/produtos/sugestoes/{segunda_id}/confirmar").status_code == 200
    with db_session_factory() as db:
        assert db.query(RegraVocabulario).filter_by(cliente_caso_id=caso.id).count() == 1
        assert db.get(RegraVocabulario, proposta_id).status == "rejeitada"


def test_rejeicao_correcao_regra_e_desligado_nao_propõem(
    client, db_session_factory, logar_usuario, monkeypatch,
):
    from app.core.config import settings

    db = db_session_factory()
    usuario = _criar_usuario(db, "revisor-f3b@example.com")
    caso = _criar_caso(db, "Caso filtro")
    sugestao, _, outro, _ = _criar_sugestao(db, caso.id, "4" * 44, "ARROZ BRANCO T1", "Arroz Branco")
    sugestao.origem = "ia"
    sugestao.mapeamentos_ia = json.dumps([{"de": "T1", "para": "TIPO 1"}])
    db.commit()
    db.close()
    logar_usuario(usuario)

    assert client.post(f"/api/produtos/sugestoes/{sugestao.id}/rejeitar").status_code == 200
    with db_session_factory() as db:
        assert db.query(RegraVocabulario).count() == 0


@pytest.mark.parametrize("origem,modo,decisao", [
    ("ia", "ativo", "corrigir"),
    ("regra", "ativo", "confirmar"),
    ("ia", "desligado", "confirmar"),
])
def test_corrigir_origem_regra_ou_desligado_nao_propoem(
    client, db_session_factory, logar_usuario, monkeypatch, origem, modo, decisao,
):
    from app.core.config import settings

    monkeypatch.setattr(settings, "agente_modo", modo)
    db = db_session_factory()
    usuario = _criar_usuario(db, f"revisor-{origem}-{modo}@example.com")
    caso = _criar_caso(db, f"Caso {origem} {modo}")
    sugestao, _, canonico, _ = _criar_sugestao(
        db, caso.id, "8" * 44, "ARROZ BRANCO T1", "Arroz Branco Tipo 1",
    )
    sugestao.origem = origem
    sugestao.mapeamentos_ia = json.dumps([{"de": "T1", "para": "TIPO 1"}])
    outro = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Outro Arroz")
    db.add(outro)
    db.commit()
    sugestao_id, outro_id = sugestao.id, outro.id
    db.close()
    logar_usuario(usuario)

    if decisao == "corrigir":
        resposta = client.post(
            f"/api/produtos/sugestoes/{sugestao_id}/corrigir", json={"produto_canonico_id": outro_id}
        )
    else:
        resposta = client.post(f"/api/produtos/sugestoes/{sugestao_id}/confirmar")
    assert resposta.status_code == 200
    with db_session_factory() as db:
        assert db.query(RegraVocabulario).filter_by(cliente_caso_id=caso.id).count() == 0


def test_falha_na_aprendizagem_nao_desfaz_confirmacao(
    client, db_session_factory, logar_usuario, monkeypatch,
):
    from app.agente import ganchos
    from app.core.config import settings

    monkeypatch.setattr(settings, "agente_modo", "ativo")
    monkeypatch.setattr(ganchos, "carregar_estado", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("falha")))
    db = db_session_factory()
    usuario = _criar_usuario(db, "falha-aprendizagem@example.com")
    caso = _criar_caso(db, "Caso fail-open")
    sugestao, item, canonico, _ = _criar_sugestao(
        db, caso.id, "9" * 44, "ARROZ T1", "Arroz Tipo 1",
    )
    sugestao.origem = "ia"
    sugestao.mapeamentos_ia = json.dumps([{"de": "T1", "para": "TIPO 1"}])
    db.commit()
    ids = sugestao.id, item.id, canonico.id
    db.close()
    logar_usuario(usuario)

    resposta = client.post(f"/api/produtos/sugestoes/{ids[0]}/confirmar")
    assert resposta.status_code == 200
    with db_session_factory() as db:
        assert db.get(SugestaoNormalizacao, ids[0]).status == StatusRevisao.CONFIRMADO
        assert db.get(ItemNota, ids[1]).produto_canonico_id == ids[2]


def test_rotas_de_vocabulario_autorizacao_validacao_e_ciclo_de_status(
    client, db_session_factory, logar_usuario,
):
    db = db_session_factory()
    usuario = _criar_usuario(db, "comum-f3@example.com")
    caso = _criar_caso(db, "Caso rotas")
    db.close()
    logar_usuario(usuario)
    corpo = {"cliente_caso_id": caso.id, "termo_origem": "t1", "termo_destino": "tipo 1"}

    assert client.post("/api/agente/vocabulario", json=corpo).status_code == 403
    assert client.post("/api/agente/vocabulario", json={**corpo, "termo_origem": "KG"}).status_code == 403

    db = db_session_factory()
    admin = _admin(db)
    db.close()
    logar_usuario(admin)
    assert client.post("/api/agente/vocabulario", json={**corpo, "termo_origem": "KG"}).status_code == 422
    criada = client.post("/api/agente/vocabulario", json=corpo)
    assert criada.status_code == 201
    regra_id = criada.json()["id"]
    assert criada.json()["termo_origem"] == "T1"
    assert criada.json()["termo_destino"] == "TIPO 1"
    assert client.post("/api/agente/vocabulario", json=corpo).status_code == 409
    assert client.post(f"/api/agente/vocabulario/{regra_id}/desativar").status_code == 409
    assert client.post(f"/api/agente/vocabulario/{regra_id}/rejeitar", json={"motivo": " "}).status_code == 422
    assert client.post(f"/api/agente/vocabulario/{regra_id}/rejeitar", json={"motivo": "Não se aplica"}).status_code == 200
    assert client.post(f"/api/agente/vocabulario/{regra_id}/previa").status_code == 409
    assert client.post(f"/api/agente/vocabulario/{regra_id}/ativar").status_code == 409
    # A decisão de plano permite ao administrador refazer manualmente um par rejeitado.
    assert client.post("/api/agente/vocabulario", json=corpo).status_code == 201
    lista = client.get(f"/api/agente/vocabulario?cliente_caso_id={caso.id}&status=invalido")
    assert lista.status_code == 400
    lista = client.get(f"/api/agente/vocabulario?cliente_caso_id={caso.id}")
    assert lista.status_code == 200 and lista.json()["total"] == 2


def test_ativacao_grava_previa_logs_e_vocabulario_ativo(
    client, db_session_factory, logar_usuario,
):
    db = db_session_factory()
    admin = _admin(db)
    caso = _criar_caso(db, "Caso ativação")
    item = ItemNota(descricao_original="ARROZ BRANCO T1")
    nota = Nota(chave_acesso="5" * 44, tipo=TipoNota.ENTRADA, cliente_caso_id=caso.id)
    db.add(nota)
    db.flush()
    item.nota_id = nota.id
    db.add(item)
    canonico = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Arroz Branco Tipo 1")
    db.add(canonico)
    db.flush()
    db.add(item)
    regra = RegraVocabulario(
        cliente_caso_id=caso.id, termo_origem="T1", termo_destino="TIPO 1", status="proposta",
    )
    db.add(regra)
    db.commit()
    regra_id = regra.id
    caso_id = caso.id
    db.close()
    logar_usuario(admin)

    previa = client.post(f"/api/agente/vocabulario/{regra_id}/previa")
    assert previa.status_code == 200
    assert previa.json()["itens_tocados"] == 1
    ativada = client.post(f"/api/agente/vocabulario/{regra_id}/ativar")
    assert ativada.status_code == 200
    assert ativada.json()["status"] == "ativa"
    assert client.post(f"/api/agente/vocabulario/{regra_id}/desativar").status_code == 200
    with db_session_factory() as db:
        assert db.query(RegraVocabulario).filter_by(id=regra_id).one().status == "desativada"
        assert {l.acao for l in db.query(LogAuditoria).all()} >= {
            "regra_vocabulario_ativada", "regra_vocabulario_desativada",
        }


def test_segunda_regra_na_mesma_origem_exige_substituicao(client, db_session_factory, logar_usuario):
    db = db_session_factory()
    admin = _admin(db)
    caso = _criar_caso(db, "Caso substituição")
    caso_id = caso.id
    db.close()
    logar_usuario(admin)
    base = {"cliente_caso_id": caso_id, "termo_origem": "T1", "termo_destino": "TIPO 1"}
    primeira = client.post("/api/agente/vocabulario", json=base).json()
    primeira_id = primeira["id"]
    assert client.post(f"/api/agente/vocabulario/{primeira_id}/ativar").status_code == 200

    sem_substituicao = client.post(
        "/api/agente/vocabulario", json={**base, "termo_destino": "TIPO UM"}
    ).json()
    assert client.post(f"/api/agente/vocabulario/{sem_substituicao['id']}/ativar").status_code == 409

    sucessora = client.post(
        "/api/agente/vocabulario",
        json={**base, "termo_destino": "TIPO DIFERENTE", "substitui_regra_id": primeira_id},
    )
    assert sucessora.status_code == 201
    sucessora_id = sucessora.json()["id"]
    resposta = client.post(f"/api/agente/vocabulario/{sucessora_id}/ativar")
    assert resposta.status_code == 200
    with db_session_factory() as db:
        assert db.get(RegraVocabulario, primeira_id).status == "desativada"
        assert db.get(RegraVocabulario, sucessora_id).status == "ativa"


def test_substituicao_so_aceita_regra_ativa_do_caso_e_da_mesma_origem(
    client, db_session_factory, logar_usuario,
):
    db = db_session_factory()
    admin = _admin(db)
    caso_id = _criar_caso(db, "Caso A").id
    outro_caso_id = _criar_caso(db, "Caso B").id
    db.close()
    logar_usuario(admin)

    def criar(caso, origem, destino, substitui=None):
        return client.post("/api/agente/vocabulario", json={
            "cliente_caso_id": caso, "termo_origem": origem, "termo_destino": destino,
            "substitui_regra_id": substitui,
        })

    de_outro_caso = criar(outro_caso_id, "T1", "TIPO 1").json()["id"]
    outra_origem = criar(caso_id, "T2", "TIPO 2").json()["id"]
    for regra_id in (de_outro_caso, outra_origem):
        assert client.post(f"/api/agente/vocabulario/{regra_id}/ativar").status_code == 200
    proposta = criar(caso_id, "T3", "TIPO 3").json()["id"]

    for substitui in (de_outro_caso, outra_origem, 999999):
        assert criar(caso_id, "T1", "TIPO UM", substitui).status_code == 422
    assert criar(caso_id, "T3", "TIPO TRES", proposta).status_code == 422


def test_respostas_das_decisoes_trazem_a_origem_e_recusa_em_texto(
    client, db_session_factory, logar_usuario,
):
    db = db_session_factory()
    admin = _admin(db)
    caso = _criar_caso(db, "Caso origem")
    sugestao, _, _, _ = _criar_sugestao(db, caso.id, "e" * 44, "ARROZ T1", "Arroz Tipo 1")
    regra = RegraVocabulario(
        cliente_caso_id=caso.id, termo_origem="T1", termo_destino="TIPO 1", status="proposta",
        sugestao_origem_id=sugestao.id,
    )
    db.add(regra)
    db.commit()
    regra_id = regra.id
    db.close()
    logar_usuario(admin)

    ativada = client.post(f"/api/agente/vocabulario/{regra_id}/ativar")
    assert ativada.status_code == 200
    assert ativada.json()["descricao_origem"] == "ARROZ T1"
    assert ativada.json()["nome_canonico_origem"] == "Arroz Tipo 1"
    de_novo = client.post(f"/api/agente/vocabulario/{regra_id}/ativar")
    assert de_novo.status_code == 409
    assert de_novo.json()["detail"] == "Somente uma regra proposta pode ser ativada."


def test_ativar_regra_com_conflito_retorna_409_com_previa(
    client, db_session_factory, logar_usuario,
):
    db = db_session_factory()
    admin = _admin(db)
    caso = _criar_caso(db, "Caso conflito")
    cx = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Arroz Branco Tipo 1")
    cy = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Feijão Preto")
    db.add_all([cx, cy])
    db.flush()
    nota1 = Nota(chave_acesso="6" * 44, tipo=TipoNota.ENTRADA, cliente_caso_id=caso.id)
    nota2 = Nota(chave_acesso="7" * 44, tipo=TipoNota.ENTRADA, cliente_caso_id=caso.id)
    db.add_all([nota1, nota2])
    db.flush()
    item1 = ItemNota(
        nota_id=nota1.id, descricao_original="ARROZ BRANCO TIPO 1", ncm="10063021",
        produto_canonico_id=cx.id,
    )
    item2 = ItemNota(
        nota_id=nota2.id, descricao_original="ARROZ BRANCO T1", ncm="10063021",
        produto_canonico_id=cy.id,
    )
    db.add_all([item1, item2])
    regra = RegraVocabulario(
        cliente_caso_id=caso.id, termo_origem="T1", termo_destino="TIPO 1", status="proposta",
    )
    db.add(regra)
    db.commit()
    regra_id = regra.id
    db.close()
    logar_usuario(admin)

    previa = client.post(f"/api/agente/vocabulario/{regra_id}/previa")
    assert previa.status_code == 200, previa.text
    assert previa.json()["conflitos"] == 1
    resposta = client.post(f"/api/agente/vocabulario/{regra_id}/ativar")
    assert resposta.status_code == 409
    assert resposta.json()["detail"]["previa"]["conflitos"] == 1


def test_ciclo_completo_regra_ativa_sugere_sem_chamar_ia(
    db_session_factory, monkeypatch,
):
    from app.core.config import settings

    monkeypatch.setattr(settings, "agente_modo", "ativo")
    db = db_session_factory()
    caso = _criar_caso(db, "Caso ciclo completo")
    canonico = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Arroz Branco Tipo 1")
    db.add(canonico)
    db.flush()
    nota_vinculada = Nota(chave_acesso="a" * 44, tipo=TipoNota.ENTRADA, cliente_caso_id=caso.id)
    nota_pendente = Nota(chave_acesso="b" * 44, tipo=TipoNota.ENTRADA, cliente_caso_id=caso.id)
    db.add_all([nota_vinculada, nota_pendente])
    db.flush()
    db.add(ItemNota(
        nota_id=nota_vinculada.id, descricao_original="ARROZ BRANCO TIPO 1",
        ncm="10063021", produto_canonico_id=canonico.id,
    ))
    db.add(ItemNota(nota_id=nota_pendente.id, descricao_original="ARROZ BRANCO T1", ncm="10063021"))
    db.add(RegraVocabulario(
        cliente_caso_id=caso.id, termo_origem="T1", termo_destino="TIPO 1", status="ativa",
    ))
    caso_id, canonico_id = caso.id, canonico.id
    db.commit()
    db.close()
    monkeypatch.setattr(tasks, "sugerir_normalizacao", lambda *a, **k: pytest.fail("IA não deveria rodar"))
    resultado = tasks.normalizar_produtos_pendentes(caso_id)
    assert resultado["status"] == "ok"
    with db_session_factory() as db:
        sugestao = db.query(SugestaoNormalizacao).one()
        assert sugestao.origem == "regra"
        assert sugestao.produto_canonico_sugerido_id == canonico_id

