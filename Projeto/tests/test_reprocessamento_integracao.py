"""Logs de auditoria do sistema, ao_progredir do script e o registro real."""
import shutil
from datetime import datetime
from pathlib import Path

import pytest

from app.models.models import (
    ClienteCaso,
    ExecucaoReprocessamento,
    ItemNota,
    LogAuditoria,
    Nota,
    RoleUsuario,
    StatusCadastro,
    TipoNota,
    Usuario,
)
from app.reprocessamento.registro import MAX_PROBLEMAS_NO_RESUMO, REPROCESSAMENTOS
from app.scripts import reprocessar_campos_auditoria as script
from app.workers import tasks

FIXTURE = Path(__file__).parent / "fixtures" / "nfe_sem_namespace_completa.xml"


def test_log_do_sistema_aparece_como_sistema_e_traz_reprocessamento_id(client, db_session_factory, logar_usuario):
    session = db_session_factory()
    admin = Usuario(
        nome="Admin", email="a@x.com", hashed_password="x", role=RoleUsuario.ADMINISTRADOR,
        status_cadastro=StatusCadastro.APROVADO, is_active=True,
    )
    session.add(admin)
    execucao = ExecucaoReprocessamento(
        nome="x", escopo="todos", status="concluido", iniciado_em=datetime(2026, 10, 22),
    )
    session.add(execucao)
    session.commit()
    session.add(
        LogAuditoria(
            usuario_id=None, acao="reprocessamento_iniciado", criado_em=datetime(2026, 10, 22, 10),
            resultado_resumo="x · todos", reprocessamento_id=execucao.id,
        )
    )
    session.add(LogAuditoria(usuario_id=admin.id, acao="login", criado_em=datetime(2026, 10, 22, 9)))
    session.commit()
    logar_usuario(admin)

    corpo = client.get("/api/logs-auditoria").json()

    assert corpo["total"] == 2
    sistema, login = corpo["itens"]
    assert sistema["usuario_nome"] == "Sistema (deploy)" and sistema["reprocessamento_id"] == execucao.id
    assert login["usuario_nome"] == "Admin" and login["reprocessamento_id"] is None


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    pasta = tmp_path / "uploads"
    pasta.mkdir()
    monkeypatch.setattr("app.api.routes_upload.UPLOAD_DIR", pasta)
    return pasta


def _nota(session, caso, chave, arquivo):
    nota = Nota(
        chave_acesso=chave, tipo=TipoNota.ENTRADA, cliente_caso_id=caso.id,
        arquivo_origem=str(arquivo) if arquivo else None,
    )
    session.add(nota)
    session.flush()
    session.add(ItemNota(nota_id=nota.id, numero_item=1, descricao_original="X", unidade="CX"))
    session.commit()


def test_ao_progredir_e_chamado_a_cada_lote(db_session_factory, uploads, monkeypatch):
    monkeypatch.setattr(script, "_TAMANHO_LOTE_COMMIT", 2)
    session = db_session_factory()
    caso = ClienteCaso(nome_cliente="C")
    session.add(caso)
    session.commit()
    # Uma nota só, com a chave real do XML (a fixture parseia e conta como processada).
    chave = "25240812345678000199550010000004561234567895"
    xml = uploads / "n.xml"
    shutil.copy(FIXTURE, xml)
    _nota(session, caso, chave, xml)
    session.close()

    chamadas = []
    resultado = script.reprocessar_campos_auditoria(ao_progredir=lambda: chamadas.append(1))
    # menos que um lote: só as 2 conferências antes dos commits de eventos e cancelamentos
    assert resultado["processadas"] == 1 and chamadas == [1, 1]

    monkeypatch.setattr(script, "_TAMANHO_LOTE_COMMIT", 1)
    chamadas.clear()
    script.reprocessar_campos_auditoria(ao_progredir=lambda: chamadas.append(1))
    assert chamadas == [1, 1, 1]  # o lote cheio + as 2 das fases finais


def test_ao_progredir_que_levanta_interrompe_a_varredura(db_session_factory, uploads, monkeypatch):
    monkeypatch.setattr(script, "_TAMANHO_LOTE_COMMIT", 1)
    session = db_session_factory()
    caso = ClienteCaso(nome_cliente="C")
    session.add(caso)
    session.commit()
    xml = uploads / "n.xml"
    shutil.copy(FIXTURE, xml)
    _nota(session, caso, "25240812345678000199550010000004561234567895", xml)
    session.close()

    def perdeu():
        raise RuntimeError("trava perdida")

    with pytest.raises(RuntimeError):
        script.reprocessar_campos_auditoria(ao_progredir=perdeu)


def test_registro_real_executa_o_script_e_trunca_problemas(db_session_factory, uploads):
    session = db_session_factory()
    caso = ClienteCaso(nome_cliente="C")
    session.add(caso)
    session.commit()
    for i in range(MAX_PROBLEMAS_NO_RESUMO + 5):
        _nota(session, caso, f"{i:044d}", None)  # arquivo ausente -> problema
    session.close()
    chamadas = []

    resumo = REPROCESSAMENTOS["2026-10-campos-auditoria"].executar(None, lambda: chamadas.append(1))

    assert resumo["notas_processadas"] == 0
    assert resumo["notas_com_problema"] == MAX_PROBLEMAS_NO_RESUMO + 5
    assert len(resumo["problemas"]) == MAX_PROBLEMAS_NO_RESUMO


def test_fluxo_completo_da_task_com_o_registro_real(db_session_factory, uploads):
    session = db_session_factory()
    caso = ClienteCaso(nome_cliente="C")
    session.add(caso)
    session.commit()
    xml = uploads / "n.xml"
    shutil.copy(FIXTURE, xml)
    _nota(session, caso, "25240812345678000199550010000004561234567895", xml)
    execucao = ExecucaoReprocessamento(
        nome="2026-10-campos-auditoria", escopo="todos", status="na_fila", iniciado_em=datetime.utcnow(),
    )
    session.add(execucao)
    session.commit()

    assert tasks.executar_reprocessamento(execucao.id)["status"] == "ok"

    session.expire_all()
    assert session.get(ExecucaoReprocessamento, execucao.id).status == "concluido"
    assert session.query(LogAuditoria).filter_by(reprocessamento_id=execucao.id).count() == 2
