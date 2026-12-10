from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.agente import atuadores, config, ganchos, janela
from app.agente.acoes import Esperar, FecharLote
from app.agente.agente import AgenteNormalizacao
from app.agente.critico import acertou, congelar_primeira_revisao, metricas
from app.agente.estado import EstadoAgente, carregar_estado
from app.agente.percepcoes import JanelaExpirou, UploadConcluido
from app.core.config import settings
from app.models.models import (
    ArquivoLote,
    CicloAgente,
    ClienteCaso,
    ItemNota,
    Lote,
    Nota,
    ProdutoCanonico,
    RegraVocabulario,
    StatusProcessamento,
    SugestaoNormalizacao,
    TipoNota,
)
from app.scripts import medir_normalizacao
from app.workers import tasks
from tests.test_routes_produtos_sugestoes_lista import _criar_caso, _criar_sugestao, _criar_usuario


# Guardadas na importação, antes de a fixture autouse trocá-las.
_REGISTRAR_REAL, _GRAVAR_REAL = janela.registrar, janela.gravar


def _estado(**alteracoes):
    valores = {
        "cliente_caso_id": 7,
        "modo": "ativo",
        "disparo": "automatico",
        "janela_segundos": 60,
        "marca_janela": "atual",
    }
    valores.update(alteracoes)
    return EstadoAgente(**valores)


@pytest.mark.parametrize(
    ("percepcao", "alteracoes", "esperado"),
    [
        (UploadConcluido(7, "lote"), {}, [Esperar(7, 60, "atual")]),
        (UploadConcluido(7, "lote"), {"marca_janela": None}, []),
        (JanelaExpirou(7, "antiga"), {}, []),
        (JanelaExpirou(7, "atual"), {"uploads_em_andamento": True}, []),
        (
            JanelaExpirou(7, "atual"),
            {"normalizacao_em_andamento": True},
            [Esperar(7, 60, "atual")],
        ),
        (JanelaExpirou(7, "atual"), {}, [FecharLote(7, "atual")]),
    ],
)
def test_politica_da_janela(percepcao, alteracoes, esperado):
    assert AgenteNormalizacao(_estado(**alteracoes)).passo(percepcao) == esperado


@pytest.mark.parametrize(
    ("modo", "disparo"),
    [("desligado", "automatico"), ("ativo", "manual")],
)
def test_politica_nao_agenda_se_desligada_ou_manual(modo, disparo):
    estado = _estado(modo=modo, disparo=disparo)
    assert AgenteNormalizacao(estado).passo(UploadConcluido(7, "lote")) == []
    assert AgenteNormalizacao(estado).passo(JanelaExpirou(7, "atual")) == []


def test_estado_ignora_upload_antigo_e_reconhece_processamento_recente(
    db_session_factory, janela_agente
):
    with db_session_factory() as db:
        caso = ClienteCaso(nome_cliente="Caso janela")
        db.add(caso)
        db.flush()
        antigo = Lote(
            id="lote-antigo",
            cliente_caso_id=caso.id,
            cnpj_cliente="12345678000199",
            total_arquivos=1,
            criado_por_usuario_id=1,
            criado_em=datetime.utcnow() - timedelta(hours=25),
        )
        recente = Lote(
            id="lote-recente",
            cliente_caso_id=caso.id,
            cnpj_cliente="12345678000199",
            total_arquivos=1,
            criado_por_usuario_id=1,
            criado_em=datetime.utcnow(),
        )
        db.add_all([antigo, recente])
        db.flush()
        db.add_all(
            [
                ArquivoLote(
                    lote_id=antigo.id,
                    nome_arquivo="antigo.xml",
                    status=StatusProcessamento.PENDENTE,
                ),
                ArquivoLote(
                    lote_id=recente.id,
                    nome_arquivo="recente.xml",
                    status=StatusProcessamento.ERRO,
                ),
            ]
        )
        db.flush()
        assert not carregar_estado(db, caso.id).uploads_em_andamento
        recente_arquivo = db.query(ArquivoLote).filter_by(lote_id=recente.id).one()
        recente_arquivo.status = StatusProcessamento.PROCESSANDO
        db.flush()
        assert carregar_estado(db, caso.id).uploads_em_andamento


def test_atuador_fecha_lote_com_disparo_automatico(
    monkeypatch, trava_normalizacao
):
    enfileirar = MagicMock()
    monkeypatch.setattr(tasks.normalizar_produtos_pendentes, "apply_async", enfileirar)

    atuadores.executar(None, [FecharLote(12, "m")])

    enfileirar.assert_called_once()
    assert enfileirar.call_args.kwargs["args"] == [12]
    assert enfileirar.call_args.kwargs["kwargs"] == {"disparo": "automatico"}
    assert trava_normalizacao.task_em_andamento(12) == enfileirar.call_args.kwargs["task_id"]


def test_atuador_libera_trava_quando_enfileiramento_falha(monkeypatch, trava_normalizacao):
    monkeypatch.setattr(
        tasks.normalizar_produtos_pendentes,
        "apply_async",
        MagicMock(side_effect=RuntimeError("broker indisponível")),
    )

    with pytest.raises(RuntimeError, match="broker"):
        atuadores.executar(None, [FecharLote(13, "m")])

    assert trava_normalizacao.task_em_andamento(13) is None


def test_trava_ocupada_reagenda_com_a_marca_que_expirou(
    monkeypatch, trava_normalizacao, janela_agente
):
    monkeypatch.setattr(settings, "agente_janela_segundos", 37)
    trava_normalizacao.donos[14] = "outra-task"
    janela_agente.marcas[14] = "marca-mais-recente"
    reagendar = MagicMock()
    monkeypatch.setattr(tasks.agente_janela_expirou, "apply_async", reagendar)

    atuadores.executar(None, [FecharLote(14, "marca-expirada")])

    reagendar.assert_called_once_with(
        args=[14, "marca-expirada"],
        countdown=37,
    )


def test_uploads_renovam_a_janela_e_marca_antiga_nao_fecha_lote(
    db_session_factory, monkeypatch, janela_agente, trava_normalizacao
):
    monkeypatch.setattr(settings, "agente_modo", "ativo")
    monkeypatch.setattr(settings, "agente_disparo", "automatico")
    agendar_janela = MagicMock()
    enfileirar_normalizacao = MagicMock()
    monkeypatch.setattr(tasks.agente_janela_expirou, "apply_async", agendar_janela)
    monkeypatch.setattr(
        tasks.normalizar_produtos_pendentes, "apply_async", enfileirar_normalizacao
    )

    ganchos.ao_concluir_upload(15, "lote-1")
    marca_antiga = janela_agente.marca_atual(15)
    ganchos.ao_concluir_upload(15, "lote-2")
    marca_atual = janela_agente.marca_atual(15)

    assert marca_atual != marca_antiga
    assert agendar_janela.call_count == 2
    ganchos.ao_expirar_janela(15, marca_antiga)
    enfileirar_normalizacao.assert_not_called()
    ganchos.ao_expirar_janela(15, marca_atual)
    enfileirar_normalizacao.assert_called_once()
    assert enfileirar_normalizacao.call_args.kwargs["kwargs"] == {"disparo": "automatico"}


def test_upload_manual_nao_toca_na_janela(monkeypatch):
    monkeypatch.setattr(settings, "agente_modo", "ativo")
    monkeypatch.setattr(settings, "agente_disparo", "manual")
    registrar = MagicMock()
    monkeypatch.setattr(janela, "registrar", registrar)

    ganchos.ao_concluir_upload(16, "lote")

    registrar.assert_not_called()


@pytest.mark.parametrize(
    ("canonico_id", "status"),
    [(None, "rejeitada"), (5, "confirmada"), (6, "corrigida")],
)
def test_congelar_primeira_revisao_e_acerto(canonico_id, status):
    sugestao = SimpleNamespace(
        primeira_revisao_em=None,
        primeira_revisao_canonico_id=None,
        primeira_revisao_status=None,
        produto_canonico_sugerido_id=5,
    )
    quando = datetime(2026, 12, 10)
    congelar_primeira_revisao(sugestao, canonico_id, quando)

    assert sugestao.primeira_revisao_em == quando
    assert sugestao.primeira_revisao_canonico_id == canonico_id
    assert sugestao.primeira_revisao_status == status
    congelar_primeira_revisao(sugestao, 6, datetime(2026, 12, 11))
    assert sugestao.primeira_revisao_em == quando
    assert sugestao.primeira_revisao_canonico_id == canonico_id
    assert acertou(5, 5)
    assert not acertou(5, None)


def _adicionar_sugestao(db, caso, chave, ciclo, origem="ia", primeira_id=None):
    canonico = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico=f"Produto {chave}")
    db.add(canonico)
    db.flush()
    nota = Nota(
        chave_acesso=chave * 44,
        tipo=TipoNota.ENTRADA,
        cliente_caso_id=caso.id,
    )
    db.add(nota)
    db.flush()
    item = ItemNota(nota_id=nota.id, descricao_original="DESCRICAO PRIVADA")
    db.add(item)
    db.flush()
    sugestao = SugestaoNormalizacao(
        item_nota_id=item.id,
        produto_canonico_sugerido_id=canonico.id,
        confianca=0.9,
        origem=origem,
        ciclo_id=ciclo.id if ciclo else None,
        canonico_previsto_id=canonico.id,
        primeira_revisao_canonico_id=primeira_id,
        primeira_revisao_status="rejeitada" if primeira_id is None else "confirmada",
        primeira_revisao_em=datetime.utcnow(),
    )
    db.add(sugestao)
    db.flush()
    return sugestao, canonico


def test_metricas_da_rota_e_script_isolam_casos_e_mostram_orfaos(
    db_session_factory, client, logar_usuario, trava_normalizacao, monkeypatch, capsys
):
    monkeypatch.setattr(settings, "agente_modo", "sombra")
    monkeypatch.setattr(settings, "agente_disparo", "automatico")
    with db_session_factory() as db:
        caso_a = ClienteCaso(nome_cliente="Caso A")
        caso_b = ClienteCaso(nome_cliente="Caso B")
        db.add_all([caso_a, caso_b])
        db.flush()
        ciclo = CicloAgente(
            cliente_caso_id=caso_a.id,
            modo="sombra",
            disparo="automatico",
            task_id=None,
            chaves_pendentes=0,
            resolvidas_sim_exato=3,
            tokens_entrada=11,
        )
        db.add(ciclo)
        db.flush()
        sugestao, canonico = _adicionar_sugestao(db, caso_a, "1", ciclo)
        _adicionar_sugestao(db, caso_b, "2", None, primeira_id=1)
        db.add_all(
            [
                RegraVocabulario(
                    cliente_caso_id=caso_a.id,
                    termo_origem="T1",
                    termo_destino="TIPO 1",
                    status="ativa",
                    sugestao_origem_id=sugestao.id,
                ),
                RegraVocabulario(
                    cliente_caso_id=caso_a.id,
                    termo_origem="T2",
                    termo_destino="TIPO 2",
                    status="rejeitada",
                    sugestao_origem_id=sugestao.id,
                ),
            ]
        )
        db.commit()
        caso_a_id = caso_a.id
        caso_b_id = caso_b.id
        usuario = _criar_usuario(db)

    logar_usuario(usuario)
    resposta = client.get(f"/api/agente/metricas?cliente_caso_id={caso_a_id}")
    assert resposta.status_code == 200
    payload = resposta.json()
    assert payload["modo"] == "sombra"
    assert payload["ciclos"][0]["status"] == "interrompida"
    assert payload["acerto"]["ia"] == {"revisadas": 1, "acertos": 0}
    assert payload["acerto"]["regra"] == {"revisadas": 0, "acertos": 0}
    assert payload["regras"] == {
        "proposta": 0,
        "ativa": 1,
        "rejeitada": 1,
        "desativada": 0,
    }
    resposta_sem_ciclo = client.get(f"/api/agente/metricas?cliente_caso_id={caso_b_id}")
    assert resposta_sem_ciclo.status_code == 200
    assert resposta_sem_ciclo.json()["ciclos"] == []
    assert medir_normalizacao.medir_agente(caso_b_id) == []

    resultado = medir_normalizacao.medir_agente(caso_a_id)
    assert len(resultado) == 1
    assert resultado[0]["cobertura"] == "0.0000"
    assert resultado[0]["tokens_entrada"] == 11
    assert resultado[0]["acerto_previsao"] == {"revisadas": 1, "acertos": 0, "indeterminadas": 0}
    assert resultado[0]["regras_aprovadas"] == 1
    assert resultado[0]["regras_rejeitadas"] == 1
    assert "DESCRICAO PRIVADA" not in repr(resultado)

    assert medir_normalizacao.main(["agente", "--cliente-caso-id", str(caso_a_id)]) == 0
    linha = capsys.readouterr().out.strip()
    assert "\n" not in linha
    assert "DESCRICAO PRIVADA" not in linha


@pytest.mark.parametrize("falha", ["estado", "agendamento"])
def test_falha_no_fim_do_envio_preserva_a_janela_anterior(
    db_session_factory, monkeypatch, janela_agente, falha
):
    monkeypatch.setattr(settings, "agente_modo", "ativo")
    monkeypatch.setattr(settings, "agente_disparo", "automatico")
    agendar = MagicMock()
    normalizar = MagicMock()
    monkeypatch.setattr(tasks.agente_janela_expirou, "apply_async", agendar)
    monkeypatch.setattr(tasks.normalizar_produtos_pendentes, "apply_async", normalizar)
    ganchos.ao_concluir_upload(17, "lote-1")
    marca = janela_agente.marca_atual(17)

    with monkeypatch.context() as quebrado:
        erro = MagicMock(side_effect=RuntimeError("infra fora"))
        if falha == "estado":
            quebrado.setattr(ganchos, "carregar_estado", erro)
        else:
            quebrado.setattr(tasks.agente_janela_expirou, "apply_async", erro)
        ganchos.ao_concluir_upload(17, "lote-2")

    assert janela_agente.marca_atual(17) == marca
    ganchos.ao_expirar_janela(17, marca)
    normalizar.assert_called_once()


def test_janela_grava_a_marca_com_validade(monkeypatch):
    monkeypatch.setattr(janela, "gravar", _GRAVAR_REAL)
    redis_falso = MagicMock()
    monkeypatch.setattr(janela, "_get_redis", lambda: redis_falso)

    marca = _REGISTRAR_REAL(3)

    redis_falso.set.assert_called_once_with("agente:janela:3", marca, ex=janela.TTL_JANELA)


def test_primeira_revisao_pelas_rotas_alimenta_o_acerto(
    db_session_factory, client, logar_usuario, monkeypatch
):
    monkeypatch.setattr(settings, "agente_modo", "sombra")
    with db_session_factory() as db:
        usuario = _criar_usuario(db)
        caso_id = _criar_caso(db).id
        for numero in "345":
            _criar_sugestao(db, caso_id, numero * 44, f"ITEM {numero}", f"Produto {numero}")
        confirmada, rejeitada, corrigida = db.query(SugestaoNormalizacao).order_by(
            SugestaoNormalizacao.id
        ).all()
        confirmada.origem = "regra"
        db.commit()
        ids = (confirmada.id, rejeitada.id, corrigida.id)
        outro_canonico = confirmada.produto_canonico_sugerido_id
    logar_usuario(usuario)
    base = "/api/produtos/sugestoes"

    client.post(f"{base}/{ids[0]}/confirmar")
    client.post(f"{base}/{ids[1]}/rejeitar")
    client.post(f"{base}/{ids[2]}/corrigir", json={"produto_canonico_id": outro_canonico})

    with db_session_factory() as db:
        status = [db.get(SugestaoNormalizacao, i).primeira_revisao_status for i in ids]
        assert status == ["confirmada", "rejeitada", "corrigida"]
        acerto = metricas(db, caso_id)["acerto"]
    assert acerto == {"ia": {"revisadas": 2, "acertos": 0}, "regra": {"revisadas": 1, "acertos": 1}}


@pytest.mark.parametrize(
    ("dono", "esperado"),
    [("viva", "em_andamento"), ("outra", "interrompida"), (RuntimeError("redis"), "em_andamento")],
)
def test_rota_e_script_leem_o_mesmo_status_do_ciclo(db_session_factory, monkeypatch, dono, esperado):
    with db_session_factory() as db:
        caso_id = _criar_caso(db).id
        db.add(CicloAgente(cliente_caso_id=caso_id, modo="ativo", disparo="manual", task_id="viva"))
        db.commit()
    consulta = MagicMock(side_effect=dono) if isinstance(dono, Exception) else MagicMock(return_value=dono)
    monkeypatch.setattr("app.core.trava_normalizacao.task_em_andamento", consulta)

    with db_session_factory() as db:
        assert metricas(db, caso_id)["ciclos"][0]["status"] == esperado
    assert medir_normalizacao.medir_agente(caso_id)[0]["status"] == esperado


def test_previsao_diferente_de_sugestao_rejeitada_fica_indeterminada(db_session_factory):
    with db_session_factory() as db:
        caso = _criar_caso(db)
        ciclo = CicloAgente(cliente_caso_id=caso.id, modo="sombra", disparo="manual", status="ok")
        db.add(ciclo)
        db.flush()
        rejeitada, canonico = _adicionar_sugestao(db, caso, "6", ciclo)
        corrigida, outro = _adicionar_sugestao(db, caso, "7", ciclo, primeira_id=canonico.id)
        rejeitada.canonico_previsto_id = outro.id  # previu outro produto
        corrigida.canonico_previsto_id = canonico.id  # previu o que a pessoa escolheu
        db.commit()
        caso_id = caso.id

    linha = medir_normalizacao.medir_agente(caso_id)[0]

    assert linha["acerto_previsao"] == {"revisadas": 1, "acertos": 1, "indeterminadas": 1}
    assert linha["acerto_por_origem"]["ia"] == {"revisadas": 2, "acertos": 0}


def test_regra_desativada_continua_contando_como_aprovada(db_session_factory):
    with db_session_factory() as db:
        caso = _criar_caso(db)
        ciclo = CicloAgente(cliente_caso_id=caso.id, modo="ativo", disparo="manual", status="ok")
        db.add(ciclo)
        db.flush()
        sugestao, _ = _adicionar_sugestao(db, caso, "8", ciclo)
        db.add(RegraVocabulario(
            cliente_caso_id=caso.id, termo_origem="T1", termo_destino="TIPO 1",
            status="desativada", sugestao_origem_id=sugestao.id,
        ))
        db.commit()
        caso_id = caso.id

    linha = medir_normalizacao.medir_agente(caso_id)[0]

    assert (linha["regras_aprovadas"], linha["regras_rejeitadas"]) == (1, 0)
