"""Contratos do agente de normalização (R0): o que as quatro frentes
compartilham. Ver docs/agente-normalizacao/rodadas/R0-contratos.md.

Quem implementa uma função troca a linha dela em NAO_IMPLEMENTADAS (e o teste
do gancho neutro) pelos testes da própria frente."""

import dataclasses
import inspect
import json
from datetime import datetime
from importlib import import_module
from unittest.mock import MagicMock

import pytest
from pydantic import ValidationError
from sqlalchemy import event
from sqlalchemy.exc import IntegrityError

from app.agente import config, ganchos
from app.core.config import Settings, settings
from app.models.models import (
    CicloAgente,
    ClienteCaso,
    ItemNota,
    LogAuditoria,
    ProdutoCanonico,
    RegraVocabulario,
    SugestaoNormalizacao,
)
from app.workers import tasks
from tests.test_consumo_normalizacao import _Interrupcao, _caso, apis_mockadas  # noqa: F401
from tests.test_routes_casos import _criar_admin
from tests.test_routes_produtos_sugestoes_lista import _criar_caso, _criar_sugestao, _criar_usuario

ASSINATURAS = {
    "config.modo": "()",
    "config.disparo": "()",
    "config.janela_segundos": "()",
    "estado.carregar_estado": "(db, cliente_caso_id)",
    "janela.registrar": "(cliente_caso_id)",
    "janela.marca_atual": "(cliente_caso_id)",
    "agente.AgenteNormalizacao.passo": "(self, percepcao)",
    "atuadores.executar": "(db, acoes)",
    "vocabulario.aplicar_vocabulario": "(descricao, regras)",
    "desempenho.avaliar": "(itens, contexto, regras)",
    "gerador.selecionar_para_ia": "(itens_por_chave, decisoes, modo)",
    "aprendizagem.filtrar_candidatas": (
        "(mapeamentos, descricao_original, nome_canonico, pares_conhecidos, termos_de_marca)"
    ),
    "aprendizagem.calcular_previa": "(candidata, regras_ativas, itens, contexto)",
    "critico.congelar_primeira_revisao": "(sugestao, canonico_id, quando)",
    "critico.acertou": "(sugerido_id, primeira_canonico_id)",
    "critico.metricas": "(db, cliente_caso_id)",
    "ganchos.ao_concluir_upload": "(cliente_caso_id, lote_id)",
    "ganchos.iniciar_ciclo": "(cliente_caso_id, task_id, disparo)",
    "ganchos.encerrar_ciclo": "(ciclo_id, resultado)",
    "ganchos.triar_pendentes": (
        "(db, cliente_caso_id, ciclo_id, itens_por_chave, dados_por_chave, verificar_trava)"
    ),
    "ganchos.campos_da_resposta": "(sugestao_ia)",
    "ganchos.ao_primeira_revisao": "(sugestao, canonico_id)",
    "ganchos.ao_revisar": "(sugestao_ids, usuario_id)",
}

NAO_IMPLEMENTADAS = (
    "estado.carregar_estado", "janela.registrar", "janela.marca_atual",
    "agente.AgenteNormalizacao.passo", "atuadores.executar", "vocabulario.aplicar_vocabulario",
    "desempenho.avaliar", "gerador.selecionar_para_ia", "aprendizagem.filtrar_candidatas",
    "aprendizagem.calcular_previa", "critico.congelar_primeira_revisao", "critico.acertou",
    "critico.metricas",
)

TIPOS = {
    "percepcoes": {
        "UploadConcluido": "cliente_caso_id lote_id",
        "JanelaExpirou": "cliente_caso_id marca",
        "LoteTriado": (
            "cliente_caso_id ciclo_id chaves_pendentes itens_pendentes resolvidas_sim_exato "
            "resolvidas_vocabulario chaves_para_ia"
        ),
        "RespostaIA": (
            "cliente_caso_id ciclo_id status sugestoes_ia chamadas_ia tokens_entrada tokens_saida "
            "tokens_cache_criacao tokens_cache_leitura"
        ),
        "DecisaoSugestao": (
            "cliente_caso_id sugestao_id origem decisao canonico_sugerido_id canonico_escolhido_id "
            "descricao_original nome_canonico_sugerido mapeamentos usuario_id"
        ),
        "DecisaoRegra": "cliente_caso_id regra_id decisao usuario_id motivo",
    },
    "acoes": {
        "Esperar": "cliente_caso_id segundos marca",
        "FecharLote": "cliente_caso_id",
        "SugerirPorRegra": "item_ids canonico_id confianca classe motivo regras_aplicadas ciclo_id",
        "EnviarIA": "itens_por_chave",
        "ProporRegra": "cliente_caso_id termo_origem termo_destino sugestao_origem_id",
        "AtivarRegra": "regra_id usuario_id",
        "RejeitarRegra": "regra_id usuario_id motivo",
        "DesativarRegra": "regra_id usuario_id",
        "Registrar": "cliente_caso_id evento dados",
    },
    "estado": {
        "RegraVocab": "id termo_origem termo_destino",
        "CicloAtual": "id task_id iniciado_em",
        "EstadoAgente": (
            "cliente_caso_id modo disparo janela_segundos marca_janela uploads_em_andamento "
            "normalizacao_em_andamento ciclo_atual vocabulario_ativo pares_conhecidos"
        ),
    },
    "desempenho": {
        "DecisaoItem": "item_id classe canonico_id motivo confianca resolvido_por regras_aplicadas",
    },
    "aprendizagem": {
        "Mapeamento": "de para",
        "RegraCandidata": "termo_origem termo_destino",
        "ItemPrevia": "item canonico_vinculado_id",
        "ResultadoPrevia": "itens_tocados conflitos pendentes_resolvidos itens_em_conflito",
    },
    "ganchos": {"ResultadoGanchoTriagem": "itens_por_chave campos_por_item contadores"},
}


def _objeto(caminho):
    modulo, *atributos = caminho.split(".")
    alvo = import_module(f"app.agente.{modulo}")
    for atributo in atributos:
        alvo = getattr(alvo, atributo)
    return alvo


def _parametros(funcao):
    return f"({', '.join(inspect.signature(funcao).parameters)})"


@pytest.mark.parametrize("caminho,assinatura", ASSINATURAS.items())
def test_assinaturas(caminho, assinatura):
    assert _parametros(_objeto(caminho)) == assinatura


@pytest.mark.parametrize("modulo,nome,campos", [
    (modulo, nome, campos) for modulo, tipos in TIPOS.items() for nome, campos in tipos.items()
])
def test_tipos_sao_imutaveis_e_tem_os_campos(modulo, nome, campos):
    tipo = _objeto(f"{modulo}.{nome}")
    assert [c.name for c in dataclasses.fields(tipo)] == campos.split()
    instancia = tipo(**{c: None for c in campos.split()})
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(instancia, campos.split()[0], 1)


@pytest.mark.parametrize("caminho", NAO_IMPLEMENTADAS)
def test_funcao_sem_corpo_levanta_not_implemented(caminho):
    funcao = _objeto(caminho)
    with pytest.raises(NotImplementedError):
        funcao(*[None] * len(inspect.signature(funcao).parameters))


# -- configuração -----------------------------------------------------------


def _settings(**valores):
    return Settings(_env_file=None, **valores)


def test_padroes_da_configuracao(monkeypatch):
    for nome in ("AGENTE_MODO", "AGENTE_DISPARO", "AGENTE_JANELA_SEGUNDOS"):
        monkeypatch.delenv(nome, raising=False)
    padrao = _settings()
    assert (padrao.agente_modo, padrao.agente_disparo, padrao.agente_janela_segundos) == (
        "desligado", "manual", 60,
    )


@pytest.mark.parametrize("campo,valor", [
    ("agente_modo", "ligado"), ("agente_disparo", "cron"),
    ("agente_janela_segundos", 0), ("agente_janela_segundos", 901),
])
def test_configuracao_invalida_e_recusada(campo, valor):
    with pytest.raises(ValidationError):
        _settings(**{campo: valor})


@pytest.mark.parametrize("valor", [1, 900])
def test_limites_da_janela(valor):
    assert _settings(agente_janela_segundos=valor).agente_janela_segundos == valor


def test_config_do_agente_le_o_settings(monkeypatch):
    monkeypatch.setattr(settings, "agente_modo", "sombra")
    monkeypatch.setattr(settings, "agente_disparo", "automatico")
    monkeypatch.setattr(settings, "agente_janela_segundos", 5)
    assert (config.modo(), config.disparo(), config.janela_segundos()) == ("sombra", "automatico", 5)


# -- ganchos ----------------------------------------------------------------


def test_ganchos_em_desligado_sao_neutros_sem_tocar_no_banco(monkeypatch):
    monkeypatch.setattr(ganchos, "SessionLocal", MagicMock(side_effect=AssertionError("tocou no banco")))
    db, itens = MagicMock(), {"a": [1]}

    assert ganchos.ao_concluir_upload(1, "lote") is None
    assert ganchos.iniciar_ciclo(1, "t", "manual") is None
    assert ganchos.encerrar_ciclo(1, {"status": "ok"}) is None
    triagem = ganchos.triar_pendentes(db, 1, None, itens, {}, MagicMock())
    assert triagem == ganchos.ResultadoGanchoTriagem(itens_por_chave=itens)
    assert ganchos.campos_da_resposta(object()) == {}
    assert ganchos.ao_primeira_revisao(MagicMock(), None) is None
    assert ganchos.ao_revisar([1], 1) is None
    assert db.mock_calls == []


def test_gancho_com_falha_nao_propaga_e_devolve_neutro(monkeypatch, caplog):
    monkeypatch.setattr(settings, "agente_modo", "ativo")
    monkeypatch.setattr(ganchos, "SessionLocal", MagicMock(side_effect=RuntimeError("sem banco")))
    assert ganchos.iniciar_ciclo(1, None, "manual") is None
    assert "iniciar_ciclo" in caplog.text


# -- modelos e consequências da migration -----------------------------------


@pytest.fixture
def com_fk(db_session_factory):
    """O SQLite só cobra FK com o PRAGMA, e o MySQL sempre cobra."""
    engine = db_session_factory.kw["bind"]

    def ligar(conexao, *_):
        conexao.execute("PRAGMA foreign_keys=ON")

    event.listen(engine, "checkout", ligar)
    yield db_session_factory
    event.remove(engine, "checkout", ligar)


def test_fixture_cobra_fk(com_fk):
    """Sem isto, os testes de exclusão e transferência passariam à toa."""
    with com_fk() as db:
        db.add(CicloAgente(cliente_caso_id=999, modo="sombra", disparo="manual"))
        with pytest.raises(IntegrityError):
            db.commit()


def test_sugestao_nasce_ia_e_ciclo_nasce_zerado(db_session_factory):
    with db_session_factory() as db:
        caso = _criar_caso(db)
        _criar_sugestao(db, caso.id, "1" * 44, "ITEM", "Produto")
        db.add(CicloAgente(cliente_caso_id=caso.id, modo="sombra", disparo="manual"))
        db.commit()
    with db_session_factory() as db:
        assert db.query(SugestaoNormalizacao).one().origem == "ia"
        ciclo = db.query(CicloAgente).one()
        assert ciclo.status == "em_andamento" and ciclo.iniciado_em is not None
        zerados = [
            c.name for c in CicloAgente.__table__.columns
            if c.server_default is not None and c.name != "status"
        ]
        assert len(zerados) == 12
        assert all(getattr(ciclo, nome) == 0 for nome in zerados)


def _montar_caso_com_agente(db, caso_id):
    """Sugestão com previsão, primeira revisão e ciclo, mais duas regras (uma
    substituindo a outra)."""
    sugestao_id = None
    _criar_sugestao(db, caso_id, "2" * 44, "ARROZ T1", "Arroz")
    sugestao = db.query(SugestaoNormalizacao).one()
    sugestao_id = sugestao.id
    ciclo = CicloAgente(cliente_caso_id=caso_id, modo="ativo", disparo="manual")
    db.add(ciclo)
    db.flush()
    sugestao.ciclo_id = ciclo.id
    sugestao.canonico_previsto_id = sugestao.produto_canonico_sugerido_id
    sugestao.primeira_revisao_canonico_id = sugestao.produto_canonico_sugerido_id
    antiga = RegraVocabulario(
        cliente_caso_id=caso_id, termo_origem="T1", termo_destino="TIPO 1",
        status="desativada", sugestao_origem_id=sugestao_id,
    )
    db.add(antiga)
    db.flush()
    db.add(RegraVocabulario(
        cliente_caso_id=caso_id, termo_origem="T1", termo_destino="TIPO UM",
        substitui_regra_id=antiga.id,
    ))
    db.commit()
    return sugestao


def test_excluir_caso_com_regra_e_ciclo(com_fk, client, logar_usuario):
    with com_fk() as db:
        admin = _criar_admin(db)
        caso_id = _criar_caso(db).id
        _montar_caso_com_agente(db, caso_id)
    logar_usuario(admin)

    assert client.delete(f"/api/casos/{caso_id}").status_code == 204

    with com_fk() as db:
        for modelo in (ClienteCaso, SugestaoNormalizacao, CicloAgente, RegraVocabulario, ItemNota):
            assert db.query(modelo).count() == 0, modelo.__name__


def test_transferir_canonico_reaponta_previsao_e_primeira_revisao(com_fk, client, logar_usuario):
    with com_fk() as db:
        usuario = _criar_usuario(db)
        caso_id = _criar_caso(db).id
        origem_id = _montar_caso_com_agente(db, caso_id).produto_canonico_sugerido_id
        destino = ProdutoCanonico(cliente_caso_id=caso_id, nome_canonico="Arroz branco")
        db.add(destino)
        db.commit()
        destino_id = destino.id
    logar_usuario(usuario)

    resposta = client.post(
        f"/api/produtos/canonicos/{origem_id}/transferir", json={"destino_id": destino_id}
    )

    assert resposta.status_code == 200
    with com_fk() as db:
        sugestao = db.query(SugestaoNormalizacao).one()
        assert sugestao.canonico_previsto_id == destino_id
        assert sugestao.primeira_revisao_canonico_id == destino_id


def test_lista_de_sugestoes_devolve_e_filtra_origem(db_session_factory, client, logar_usuario):
    with db_session_factory() as db:
        usuario = _criar_usuario(db)
        caso_id = _criar_caso(db).id
        _criar_sugestao(db, caso_id, "3" * 44, "ITEM DA IA", "Produto A")
        _criar_sugestao(db, caso_id, "4" * 44, "ITEM DA REGRA", "Produto B")
        da_regra = db.query(SugestaoNormalizacao).order_by(SugestaoNormalizacao.id.desc()).first()
        da_regra.origem = "regra"
        da_regra.motivo_triagem = "mesmo nome já validado"
        db.commit()
    logar_usuario(usuario)
    base = f"/api/produtos/sugestoes?cliente_caso_id={caso_id}"

    todas = client.get(base).json()
    assert {(i["origem"], i["motivo_triagem"]) for i in todas["itens"]} == {
        ("ia", None), ("regra", "mesmo nome já validado"),
    }
    regra = client.get(f"{base}&origem=regra").json()
    assert regra["total"] == 1 and regra["itens"][0]["descricao_original"] == "ITEM DA REGRA"
    assert client.get(f"{base}&origem=outra").status_code == 400


# -- ligação com as rotas de revisão ----------------------------------------


def test_revisao_avisa_o_agente_so_do_que_valeu(
    db_session_factory, client, logar_usuario, monkeypatch,
):
    with db_session_factory() as db:
        usuario = _criar_usuario(db)
        caso_id = _criar_caso(db).id
        _criar_sugestao(db, caso_id, "5" * 44, "ITEM", "Produto")
        sugestao = db.query(SugestaoNormalizacao).one()
        sugestao_id, canonico_id = sugestao.id, sugestao.produto_canonico_sugerido_id
    logar_usuario(usuario)
    primeira, depois = MagicMock(), MagicMock()
    monkeypatch.setattr(ganchos, "ao_primeira_revisao", primeira)
    monkeypatch.setattr(ganchos, "ao_revisar", depois)

    client.post("/api/produtos/sugestoes/lote/confirmar", json={"ids": [sugestao_id, 999]})

    assert primeira.call_args.args[1] == canonico_id
    depois.assert_called_once_with([sugestao_id], usuario.id)
    # Já revisada: nada a avisar.
    client.post(f"/api/produtos/sugestoes/{sugestao_id}/rejeitar")
    assert primeira.call_count == depois.call_count == 1
    # Correção posterior é revisão, mas não é a primeira.
    client.post(
        f"/api/produtos/sugestoes/{sugestao_id}/corrigir",
        json={"produto_canonico_id": canonico_id},
    )
    assert (primeira.call_count, depois.call_count) == (1, 2)


# -- registro do ciclo ------------------------------------------------------


@pytest.mark.parametrize("modo", ["sombra", "ativo"])
@pytest.mark.parametrize("cenario,status", [
    ("sucesso", "ok"), ("vazio", "vazio"), ("falha_lote", "falha_lote"),
    ("falha_filtro", "falha_filtro"), ("erro_inesperado", "erro_inesperado"),
])
def test_ciclo_registrado(
    modo, cenario, status, apis_mockadas, db_session_factory, monkeypatch,  # noqa: F811
):
    claude, _ = apis_mockadas
    monkeypatch.setattr(settings, "agente_modo", modo)
    caso_id = _caso(db_session_factory, com_item=cenario != "vazio")
    nomes = None
    if cenario == "falha_lote":
        claude.side_effect = RuntimeError("falha")
    elif cenario == "erro_inesperado":
        monkeypatch.setattr(tasks, "atribuir_marcas", MagicMock(side_effect=RuntimeError("falha")))
    elif cenario == "falha_filtro":
        nomes = []

    resultado = tasks.normalizar_produtos_pendentes(caso_id, nomes=nomes, disparo="automatico")

    with db_session_factory() as db:
        ciclo = db.query(CicloAgente).one()
        resumo = json.loads(
            db.query(LogAuditoria).filter_by(acao="normalizacao_execucao").one().resultado_resumo
        )
    assert (ciclo.cliente_caso_id, ciclo.modo, ciclo.disparo, ciclo.status) == (
        caso_id, modo, "automatico", status,
    )
    assert isinstance(ciclo.encerrado_em, datetime)
    assert resultado["ciclo_id"] == resumo["ciclo_id"] == ciclo.id
    tentativas = {"sucesso": 1, "falha_lote": tasks.TENTATIVAS_POR_LOTE}.get(cenario, 0)
    assert ciclo.chamadas_ia == tentativas
    # falha_filtro e erro_inesperado param antes de contar as chaves.
    chaves = 1 if cenario in ("sucesso", "falha_lote") else 0
    assert (ciclo.chaves_pendentes, ciclo.itens_pendentes, ciclo.enviadas_ia) == (chaves,) * 3
    assert resumo.get("chaves_pendentes", 0) == chaves
    sucesso = cenario == "sucesso"
    assert ciclo.sugestoes_ia == int(sucesso)
    assert (
        ciclo.tokens_entrada, ciclo.tokens_saida,
        ciclo.tokens_cache_criacao, ciclo.tokens_cache_leitura,
    ) == ((11, 7, 3, 2) if sucesso else (0, 0, 0, 0))


def test_ciclo_de_execucao_interrompida(apis_mockadas, db_session_factory, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "agente_modo", "ativo")
    caso_id = _caso(db_session_factory)
    monkeypatch.setattr(tasks, "atribuir_marcas", MagicMock(side_effect=_Interrupcao()))

    with pytest.raises(_Interrupcao):
        tasks.normalizar_produtos_pendentes(caso_id)

    with db_session_factory() as db:
        assert db.query(CicloAgente).one().status == "interrompida"


def test_desligado_nao_grava_ciclo(apis_mockadas, db_session_factory):  # noqa: F811
    caso_id = _caso(db_session_factory)

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert resultado["status"] == "ok"
    assert "ciclo_id" not in resultado and "chaves_pendentes" not in resultado
    with db_session_factory() as db:
        assert db.query(CicloAgente).count() == 0


def test_falha_no_registro_do_ciclo_nao_muda_a_normalizacao(
    apis_mockadas, db_session_factory, monkeypatch,  # noqa: F811
):
    monkeypatch.setattr(settings, "agente_modo", "ativo")
    monkeypatch.setattr(ganchos, "SessionLocal", MagicMock(side_effect=RuntimeError("sem banco")))
    caso_id = _caso(db_session_factory)

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert resultado["status"] == "ok" and resultado["sugestoes_criadas"] == 1


def test_triagem_pode_tirar_chaves_do_envio_a_ia(
    apis_mockadas, db_session_factory, monkeypatch,  # noqa: F811
):
    """A Frente 2 resolve tudo por regra: o worker não chama a IA e o ciclo
    guarda as chaves de antes da triagem."""
    claude, _ = apis_mockadas
    monkeypatch.setattr(settings, "agente_modo", "ativo")
    monkeypatch.setattr(tasks, "LIMIAR_FILTRO_EMBEDDING", -1)
    monkeypatch.setattr(ganchos, "triar_pendentes", lambda *a: ganchos.ResultadoGanchoTriagem(
        itens_por_chave={},
        contadores={"resolvidas_sim_exato": 1, "sugestoes_regra": 1, "enviadas_ia": 0},
    ))
    caso_id = _caso(db_session_factory)

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert (resultado["status"], resultado["total_lotes"]) == ("ok", 0)
    claude.assert_not_called()
    with db_session_factory() as db:
        ciclo = db.query(CicloAgente).one()
        assert (ciclo.chaves_pendentes, ciclo.resolvidas_sim_exato, ciclo.enviadas_ia) == (1, 1, 0)


def test_campos_dos_ganchos_entram_na_sugestao(
    apis_mockadas, db_session_factory, monkeypatch,  # noqa: F811
):
    monkeypatch.setattr(ganchos, "campos_da_resposta", lambda r: {"mapeamentos_ia": "[]"})
    caso_id = _caso(db_session_factory)
    with db_session_factory() as db:
        item_id = db.query(ItemNota.id).scalar()
    monkeypatch.setattr(ganchos, "triar_pendentes", lambda db, c, ciclo, itens, *a: (
        ganchos.ResultadoGanchoTriagem(
            itens_por_chave=itens, campos_por_item={item_id: {"classe_triagem": "TALVEZ_NAO"}}
        )
    ))

    tasks.normalizar_produtos_pendentes(caso_id)

    with db_session_factory() as db:
        sugestao = db.query(SugestaoNormalizacao).one()
        assert (sugestao.mapeamentos_ia, sugestao.classe_triagem) == ("[]", "TALVEZ_NAO")


def test_sem_triagem_a_sugestao_da_ia_fica_ligada_ao_ciclo(
    apis_mockadas, db_session_factory, monkeypatch,  # noqa: F811
):
    monkeypatch.setattr(settings, "agente_modo", "sombra")
    caso_id = _caso(db_session_factory)

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    with db_session_factory() as db:
        assert db.query(SugestaoNormalizacao).one().ciclo_id == resultado["ciclo_id"]


def test_falha_da_triagem_nao_impede_a_ia(
    apis_mockadas, db_session_factory, monkeypatch,  # noqa: F811
):
    """Um flush que falha dentro da triagem não pode inutilizar a sessão."""
    monkeypatch.setattr(settings, "agente_modo", "ativo")
    caso_id = _caso(db_session_factory)

    def _quebra(db, *args):
        db.add(CicloAgente())  # sem os campos obrigatórios
        db.flush()

    monkeypatch.setattr(ganchos, "_triar", _quebra)

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert (resultado["status"], resultado["sugestoes_criadas"]) == ("ok", 1)
    with db_session_factory() as db:
        assert db.query(SugestaoNormalizacao).one().ciclo_id == resultado["ciclo_id"]


def test_trava_perdida_na_triagem_para_a_execucao(
    apis_mockadas, db_session_factory, trava_normalizacao, monkeypatch,  # noqa: F811
):
    claude, _ = apis_mockadas
    monkeypatch.setattr(settings, "agente_modo", "ativo")
    monkeypatch.setattr(tasks.normalizar_produtos_pendentes, "update_state", MagicMock())
    caso_id = _caso(db_session_factory)

    def _perde_a_trava(db, caso, ciclo, itens, dados, verificar_trava):
        trava_normalizacao.donos[caso] = "outra-execucao"
        verificar_trava()

    monkeypatch.setattr(ganchos, "_triar", _perde_a_trava)

    resultado = tasks.normalizar_produtos_pendentes.apply(args=[caso_id], task_id="t").get()

    assert (resultado["status"], resultado["lotes_salvos"]) == ("falha_lote", 0)
    claude.assert_not_called()


def test_campo_invalido_de_gancho_nao_derruba_o_lote(
    apis_mockadas, db_session_factory, monkeypatch,  # noqa: F811
):
    monkeypatch.setattr(ganchos, "campos_da_resposta", lambda r: {
        "confianca": 0, "inexistente": 1, "canonico_previsto_id": 999,
        "motivo_triagem": "x" * 600, "mapeamentos_ia": [{"de": "T1", "para": "TIPO 1"}],
    })
    caso_id = _caso(db_session_factory)

    resultado = tasks.normalizar_produtos_pendentes(caso_id)

    assert resultado["status"] == "ok"
    with db_session_factory() as db:
        sugestao = db.query(SugestaoNormalizacao).one()
        assert float(sugestao.confianca) == 0.9
        assert sugestao.canonico_previsto_id is None
        assert len(sugestao.motivo_triagem) == 500
        assert json.loads(sugestao.mapeamentos_ia) == [{"de": "T1", "para": "TIPO 1"}]


def test_ciclo_com_filtro_por_nome_conta_so_os_aprovados(
    apis_mockadas, db_session_factory, monkeypatch,  # noqa: F811
):
    monkeypatch.setattr(settings, "agente_modo", "ativo")
    caso_id = _caso(db_session_factory)

    resultado = tasks.normalizar_produtos_pendentes(caso_id, nomes=["Parafuso sextavado"])

    assert (resultado["itens_pendentes"], resultado["itens_aprovados_filtro"]) == (1, 0)
    with db_session_factory() as db:
        ciclo = db.query(CicloAgente).one()
        assert (ciclo.status, ciclo.itens_pendentes, ciclo.chaves_pendentes) == ("vazio", 0, 0)


def test_fim_de_upload_avisa_o_agente(db_session_factory, monkeypatch):
    gancho = MagicMock()
    monkeypatch.setattr(ganchos, "ao_concluir_upload", gancho)
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = None
    db.get.return_value.cliente_caso_id = 7

    tasks._disparar_varredura_se_lote_terminou(db, "lote-1")

    gancho.assert_called_once_with(7, "lote-1")
