import pytest

from app.ai.consulta_nl_sql import ConsultaPlanejada, PlanoConsulta
from app.models.models import (
    ClienteCaso,
    ItemNota,
    LogAuditoria,
    Nota,
    ProdutoCanonico,
    RoleUsuario,
    StatusCadastro,
    TipoNota,
    Usuario,
)


def _criar_usuario(session, email="advogado@x.com"):
    usuario = Usuario(
        nome="Advogada",
        email=email,
        hashed_password="x",
        role=RoleUsuario.COMUM,
        status_cadastro=StatusCadastro.APROVADO,
        is_active=True,
    )
    session.add(usuario)
    session.commit()
    session.refresh(usuario)
    return usuario


def _montar_nota_com_item(session, chave_acesso):
    caso = ClienteCaso(nome_cliente="Cliente Teste")
    session.add(caso)
    session.commit()
    session.refresh(caso)

    nota = Nota(
        chave_acesso=chave_acesso,
        tipo=TipoNota.ENTRADA,
        cliente_caso_id=caso.id,
        valor_total=100,
    )
    session.add(nota)
    session.commit()
    session.refresh(nota)

    canonico = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Arroz 5kg")
    session.add(canonico)
    session.commit()
    session.refresh(canonico)

    item = ItemNota(
        nota_id=nota.id,
        descricao_original="ARROZ TIO JOAO 5KG",
        produto_canonico_id=canonico.id,
        unidade="KG",
        quantidade=10,
        valor_total=100,
    )
    session.add(item)
    session.commit()
    session.refresh(item)

    return caso, nota, item


def _mockar_plano(monkeypatch, plano_ou_fake):
    if callable(plano_ou_fake) and not isinstance(plano_ou_fake, PlanoConsulta):
        monkeypatch.setattr("app.api.routes_consulta.gerar_plano_consulta", plano_ou_fake)
    else:
        monkeypatch.setattr(
            "app.api.routes_consulta.gerar_plano_consulta",
            lambda pergunta, canonicos_existentes, canceladas="excluir": plano_ou_fake,
        )


def test_consulta_listagem_sem_resposta_executa_sql_e_grava_log(
    client, db_session_factory, logar_usuario, monkeypatch
):
    session = db_session_factory()
    usuario = _criar_usuario(session)
    caso, nota, item = _montar_nota_com_item(session, "1" * 44)
    session.close()
    logar_usuario(usuario)

    # SQLite (usado nesta suíte) compara string com case sensitivo; MySQL
    # (produção) usa collation case-insensitive por padrão. SAEnum grava o
    # NOME do membro em maiúsculo (AUTORIZADA), não o valor Python
    # ("autorizada") -- daí o literal aqui precisar do case exato para bater
    # em SQLite, mesmo a IA normalmente gerando em minúsculo (funciona igual
    # em produção, graças à collation do MySQL).
    sql_fixo = (
        "SELECT n.id AS nota_id, i.descricao_original, i.valor_total FROM notas n "
        "JOIN itens_nota i ON i.nota_id = n.id "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA'"
    )
    chamadas = []

    def _gerar_plano_fake(pergunta, canonicos_existentes, canceladas="excluir"):
        chamadas.append((pergunta, canonicos_existentes))
        return PlanoConsulta(
            consultas=[ConsultaPlanejada(finalidade="listagem", sql=sql_fixo)],
            resposta_modelo=None,
        )

    _mockar_plano(monkeypatch, _gerar_plano_fake)

    resp = client.post(
        "/api/consulta",
        json={"pergunta": "quais notas tem arroz?", "cliente_caso_id": caso.id},
    )

    assert resp.status_code == 200
    corpo = resp.json()
    assert corpo["pergunta"] == "quais notas tem arroz?"
    assert corpo["resposta"] is None
    assert corpo["resposta_pretendida"] is False
    assert corpo["fontes_truncadas"] is False
    assert "LIMIT" in corpo["sql_gerado"]
    assert corpo["total_linhas"] == 1
    assert corpo["colunas"] == ["nota_id", "descricao_original", "valor_total"]
    assert corpo["linhas"][0][1] == "ARROZ TIO JOAO 5KG"
    assert len(corpo["consultas"]) == 1
    assert corpo["consultas"][0]["finalidade"] == "listagem"
    assert corpo["consultas"][0]["truncado"] is False

    session = db_session_factory()
    log = session.query(LogAuditoria).filter_by(usuario_id=usuario.id).one()
    assert log.acao == "consulta_ia"
    assert log.pergunta_usuario == "quais notas tem arroz?"
    assert "1 linha" in log.resultado_resumo
    session.close()

    assert len(chamadas) == 1
    pergunta_recebida, canonicos_recebidos = chamadas[0]
    assert pergunta_recebida == "quais notas tem arroz?"
    assert canonicos_recebidos == [
        {"id": item.produto_canonico_id, "nome_canonico": "Arroz 5kg", "categoria": None, "marca": None}
    ]


def test_consulta_objetiva_monta_resposta_com_valor_real_e_mostra_fontes(
    client, db_session_factory, logar_usuario, monkeypatch
):
    session = db_session_factory()
    usuario = _criar_usuario(session, "advogado3@x.com")
    caso, nota, item = _montar_nota_com_item(session, "3" * 44)
    session.close()
    logar_usuario(usuario)

    sql_resposta = (
        "SELECT i.unidade, SUM(i.quantidade) AS total_itens FROM notas n "
        "JOIN itens_nota i ON i.nota_id = n.id "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA' "
        "GROUP BY i.unidade"
    )
    sql_fontes = (
        "SELECT n.id AS nota_id, n.numero, i.descricao_original, i.quantidade FROM notas n "
        "JOIN itens_nota i ON i.nota_id = n.id "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA'"
    )

    def _gerar_plano_fake(pergunta, canonicos_existentes, canceladas="excluir"):
        return PlanoConsulta(
            consultas=[
                ConsultaPlanejada(finalidade="resposta", sql=sql_resposta),
                ConsultaPlanejada(finalidade="fontes", sql=sql_fontes),
            ],
            resposta_modelo="Foram encontrados {1.total_itens|numero} de arroz.",
        )

    _mockar_plano(monkeypatch, _gerar_plano_fake)

    resp = client.post(
        "/api/consulta",
        json={"pergunta": "quantos itens de arroz?", "cliente_caso_id": caso.id},
    )

    assert resp.status_code == 200
    corpo = resp.json()
    assert corpo["resposta"] == "Foram encontrados 10 KG de arroz (notas canceladas excluídas)."
    assert corpo["unidades"] == ["KG"]
    assert corpo["resposta_pretendida"] is True
    assert corpo["fontes_truncadas"] is False
    assert corpo["colunas"] == ["nota_id", "numero", "descricao_original", "quantidade"]
    assert corpo["total_linhas"] == 1
    assert len(corpo["consultas"]) == 2
    assert corpo["consultas"][0]["finalidade"] == "resposta"
    assert corpo["consultas"][1]["finalidade"] == "fontes"
    assert "Consulta 1 (resposta)" in corpo["sql_gerado"]
    assert "Consulta 2 (fontes)" in corpo["sql_gerado"]
    assert "Modelo de resposta" in corpo["sql_gerado"]

    session = db_session_factory()
    log = session.query(LogAuditoria).filter_by(usuario_id=usuario.id).one()
    assert "Foram encontrados 10 KG" in log.resultado_resumo
    assert "2 consulta(s)" in log.resultado_resumo
    assert "Consulta 1 (resposta)" in log.sql_gerado
    assert "Consulta 2 (fontes)" in log.sql_gerado
    assert "Modelo de resposta" in log.sql_gerado
    session.close()


def test_consulta_com_sql_inseguro_bloqueia_o_plano_inteiro(
    client, db_session_factory, logar_usuario, monkeypatch
):
    session = db_session_factory()
    usuario = _criar_usuario(session, "advogado2@x.com")
    caso, _, _ = _montar_nota_com_item(session, "2" * 44)
    session.close()
    logar_usuario(usuario)

    sql_seguro = "SELECT COUNT(*) AS total FROM notas WHERE cliente_caso_id = :cliente_caso_id AND situacao = 'AUTORIZADA'"
    sql_inseguro = (
        "SELECT * FROM notas WHERE cliente_caso_id = :cliente_caso_id; DROP TABLE notas"
    )

    _mockar_plano(
        monkeypatch,
        PlanoConsulta(
            consultas=[
                ConsultaPlanejada(finalidade="resposta", sql=sql_seguro),
                ConsultaPlanejada(finalidade="fontes", sql=sql_inseguro),
            ],
            resposta_modelo="Total: {1.total|numero}.",
        ),
    )

    resp = client.post(
        "/api/consulta",
        json={"pergunta": "apague as notas", "cliente_caso_id": caso.id},
    )

    assert resp.status_code == 422
    assert "bloqueada" in resp.json()["detail"].lower()

    session = db_session_factory()
    log = session.query(LogAuditoria).filter_by(usuario_id=usuario.id).one()
    assert log.acao == "consulta_ia"
    assert "bloqueada" in log.resultado_resumo.lower()
    assert "DROP TABLE" in log.sql_gerado
    session.close()


def test_consulta_com_plano_maior_que_max_consultas_bloqueia(
    client, db_session_factory, logar_usuario, monkeypatch
):
    session = db_session_factory()
    usuario = _criar_usuario(session, "advogado4@x.com")
    caso, _, _ = _montar_nota_com_item(session, "4" * 44)
    session.close()
    logar_usuario(usuario)

    sql_base = "SELECT COUNT(*) AS total FROM notas WHERE cliente_caso_id = :cliente_caso_id AND situacao = 'AUTORIZADA'"

    _mockar_plano(
        monkeypatch,
        PlanoConsulta(
            consultas=[ConsultaPlanejada(finalidade="resposta", sql=sql_base) for _ in range(4)],
            resposta_modelo="Total: {1.total|numero}.",
        ),
    )

    resp = client.post(
        "/api/consulta",
        json={"pergunta": "pergunta qualquer", "cliente_caso_id": caso.id},
    )

    assert resp.status_code == 422
    assert "bloqueada" in resp.json()["detail"].lower()


def test_consulta_com_modelo_de_resposta_invalido_devolve_200_com_resposta_nula(
    client, db_session_factory, logar_usuario, monkeypatch
):
    session = db_session_factory()
    usuario = _criar_usuario(session, "advogado5@x.com")
    caso, _, _ = _montar_nota_com_item(session, "5" * 44)
    session.close()
    logar_usuario(usuario)

    sql_resposta = "SELECT COUNT(*) AS total FROM notas WHERE cliente_caso_id = :cliente_caso_id AND situacao = 'AUTORIZADA'"
    sql_fontes = "SELECT n.id AS nota_id FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA'"

    _mockar_plano(
        monkeypatch,
        PlanoConsulta(
            consultas=[
                ConsultaPlanejada(finalidade="resposta", sql=sql_resposta),
                ConsultaPlanejada(finalidade="fontes", sql=sql_fontes),
            ],
            # "coluna_que_nao_existe" não está no resultado da consulta 1.
            resposta_modelo="Total: {1.coluna_que_nao_existe|numero}.",
        ),
    )

    resp = client.post(
        "/api/consulta",
        json={"pergunta": "quantas notas existem?", "cliente_caso_id": caso.id},
    )

    assert resp.status_code == 200
    corpo = resp.json()
    assert corpo["resposta"] is None
    assert corpo["resposta_pretendida"] is True
    # A tabela de fontes continua aparecendo mesmo sem a frase.
    assert corpo["colunas"] == ["nota_id"]

    session = db_session_factory()
    log = session.query(LogAuditoria).filter_by(usuario_id=usuario.id).one()
    assert "Resposta não montada" in log.resultado_resumo
    session.close()


def test_consulta_com_resposta_sem_fontes_e_bloqueada(
    client, db_session_factory, logar_usuario, monkeypatch
):
    session = db_session_factory()
    usuario = _criar_usuario(session, "advogado6@x.com")
    caso, _, _ = _montar_nota_com_item(session, "6" * 44)
    session.close()
    logar_usuario(usuario)

    sql_resposta = "SELECT COUNT(*) AS total FROM notas WHERE cliente_caso_id = :cliente_caso_id AND situacao = 'AUTORIZADA'"

    _mockar_plano(
        monkeypatch,
        PlanoConsulta(
            consultas=[ConsultaPlanejada(finalidade="resposta", sql=sql_resposta)],
            resposta_modelo="Total: {1.total|numero}.",
        ),
    )

    resp = client.post(
        "/api/consulta",
        json={"pergunta": "quantas notas existem?", "cliente_caso_id": caso.id},
    )

    assert resp.status_code == 422
    assert "fontes" in resp.json()["detail"].lower()


def test_consulta_com_modelo_de_resposta_sem_consulta_resposta_e_bloqueada(
    client, db_session_factory, logar_usuario, monkeypatch
):
    session = db_session_factory()
    usuario = _criar_usuario(session, "advogado7@x.com")
    caso, _, _ = _montar_nota_com_item(session, "7" * 44)
    session.close()
    logar_usuario(usuario)

    sql_listagem = "SELECT n.id AS nota_id FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA'"

    _mockar_plano(
        monkeypatch,
        PlanoConsulta(
            consultas=[ConsultaPlanejada(finalidade="listagem", sql=sql_listagem)],
            resposta_modelo="Total: {1.total|numero}.",
        ),
    )

    resp = client.post(
        "/api/consulta",
        json={"pergunta": "liste as notas", "cliente_caso_id": caso.id},
    )

    assert resp.status_code == 422
    assert "modelo de frase-resposta" in resp.json()["detail"].lower()


def test_consulta_com_erro_de_execucao_grava_log_e_retorna_502(
    client, db_session_factory, logar_usuario, monkeypatch
):
    session = db_session_factory()
    usuario = _criar_usuario(session, "advogado8@x.com")
    caso, _, _ = _montar_nota_com_item(session, "8" * 44)
    session.close()
    logar_usuario(usuario)

    sql_com_coluna_inexistente = (
        "SELECT n.id AS nota_id, n.coluna_que_nao_existe FROM notas n "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA'"
    )

    _mockar_plano(
        monkeypatch,
        PlanoConsulta(
            consultas=[ConsultaPlanejada(finalidade="listagem", sql=sql_com_coluna_inexistente)],
            resposta_modelo=None,
        ),
    )

    resp = client.post(
        "/api/consulta",
        json={"pergunta": "liste algo quebrado", "cliente_caso_id": caso.id},
    )

    assert resp.status_code == 502

    session = db_session_factory()
    log = session.query(LogAuditoria).filter_by(usuario_id=usuario.id).one()
    assert "Erro ao executar consulta gerada" in log.resultado_resumo
    assert "coluna_que_nao_existe" in log.sql_gerado
    assert log.sql_gerado.startswith("-- Notas canceladas: excluir\n")
    session.close()


def test_consulta_com_fontes_no_limite_marca_truncado(
    client, db_session_factory, logar_usuario, monkeypatch
):
    session = db_session_factory()
    usuario = _criar_usuario(session, "advogado9@x.com")
    caso, nota, item = _montar_nota_com_item(session, "9" * 44)
    session.close()
    logar_usuario(usuario)

    sql_com_limit_baixo = (
        "SELECT n.id AS nota_id FROM notas n "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA' LIMIT 1"
    )

    _mockar_plano(
        monkeypatch,
        PlanoConsulta(
            consultas=[ConsultaPlanejada(finalidade="listagem", sql=sql_com_limit_baixo)],
            resposta_modelo=None,
        ),
    )

    resp = client.post(
        "/api/consulta",
        json={"pergunta": "liste as notas", "cliente_caso_id": caso.id},
    )

    assert resp.status_code == 200
    corpo = resp.json()
    assert corpo["total_linhas"] == 1
    assert corpo["fontes_truncadas"] is True
    assert corpo["consultas"][0]["truncado"] is True


def test_consulta_sem_autenticacao_retorna_401(client, db_session_factory):
    db_session_factory()
    resp = client.post(
        "/api/consulta", json={"pergunta": "qualquer coisa", "cliente_caso_id": 1}
    )
    assert resp.status_code == 401


def test_pergunta_acima_do_tamanho_maximo_retorna_422_sem_chamar_ia(
    client, db_session_factory, logar_usuario, monkeypatch
):
    from unittest.mock import MagicMock

    from app.api.routes_consulta import TAMANHO_MAXIMO_PERGUNTA

    gerar = MagicMock()
    monkeypatch.setattr("app.api.routes_consulta.gerar_plano_consulta", gerar)
    session = db_session_factory()
    usuario = _criar_usuario(session)
    session.close()
    logar_usuario(usuario)

    resp = client.post(
        "/api/consulta",
        json={"pergunta": "x" * (TAMANHO_MAXIMO_PERGUNTA + 1), "cliente_caso_id": 1},
    )

    assert resp.status_code == 422
    gerar.assert_not_called()


def test_sql_da_ia_roda_na_conexao_de_consulta_e_nao_na_principal(
    client, db_session_factory, logar_usuario, monkeypatch
):
    """O SELECT gerado precisa passar por SessionConsulta (usuário só-SELECT
    em produção); a conexão principal só grava o LogAuditoria."""
    from unittest.mock import MagicMock

    session = db_session_factory()
    usuario = _criar_usuario(session)
    caso = ClienteCaso(nome_cliente="Caso")
    session.add(caso)
    session.commit()
    session.close()
    logar_usuario(usuario)

    sessoes_consulta = []

    def fabrica_consulta():
        s = db_session_factory()
        sessoes_consulta.append(s)
        return s

    monkeypatch.setattr("app.api.routes_consulta.SessionConsulta", fabrica_consulta)
    monkeypatch.setattr(
        "app.api.routes_consulta.gerar_plano_consulta",
        MagicMock(
            return_value=PlanoConsulta(
                consultas=[
                    ConsultaPlanejada(
                        finalidade="listagem",
                        sql=(
                            "SELECT n.id AS nota_id FROM notas n WHERE "
                            "n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'autorizada'"
                        ),
                    )
                ],
                resposta_modelo=None,
            )
        ),
    )

    resp = client.post("/api/consulta", json={"pergunta": "liste as notas", "cliente_caso_id": caso.id})

    assert resp.status_code == 200
    assert len(sessoes_consulta) == 1


def test_consulta_soma_sem_unidade_e_recusada_com_422_e_logada(
    client, db_session_factory, logar_usuario, monkeypatch
):
    session = db_session_factory()
    usuario = _criar_usuario(session, "advogado5@x.com")
    caso, _, _ = _montar_nota_com_item(session, "5" * 44)
    session.close()
    logar_usuario(usuario)

    sql_sem_unidade = (
        "SELECT SUM(i.quantidade) AS total FROM notas n JOIN itens_nota i ON i.nota_id = n.id "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA'"
    )
    sql_fontes = (
        "SELECT n.id AS nota_id, i.id AS item_id FROM notas n JOIN itens_nota i ON i.nota_id = n.id "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA'"
    )
    _mockar_plano(
        monkeypatch,
        PlanoConsulta(
            consultas=[
                ConsultaPlanejada(finalidade="resposta", sql=sql_sem_unidade),
                ConsultaPlanejada(finalidade="fontes", sql=sql_fontes),
            ],
            resposta_modelo="Total: {1.total|numero}.",
        ),
    )

    resp = client.post("/api/consulta", json={"pergunta": "quanto?", "cliente_caso_id": caso.id})

    assert resp.status_code == 422
    assert "unidade" in resp.json()["detail"].lower()
    session = db_session_factory()
    log = session.query(LogAuditoria).filter_by(usuario_id=usuario.id).one()
    assert "bloqueada" in log.resultado_resumo.lower()
    session.close()


def test_consulta_agrupada_por_unidade_lista_cada_parcela_e_unidades(
    client, db_session_factory, logar_usuario, monkeypatch
):
    session = db_session_factory()
    usuario = _criar_usuario(session, "advogado6@x.com")
    caso, nota, _ = _montar_nota_com_item(session, "6" * 44)
    session.add(
        ItemNota(nota_id=nota.id, descricao_original="ARROZ CX", unidade="CX", quantidade=3, valor_total=10)
    )
    session.commit()
    session.close()
    logar_usuario(usuario)

    sql_resposta = (
        "SELECT i.unidade, SUM(i.quantidade) AS total FROM notas n "
        "JOIN itens_nota i ON i.nota_id = n.id "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA' "
        "GROUP BY i.unidade ORDER BY i.unidade"
    )
    sql_fontes = (
        "SELECT n.id AS nota_id, i.id AS item_id, i.unidade, i.quantidade FROM notas n "
        "JOIN itens_nota i ON i.nota_id = n.id "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA'"
    )
    _mockar_plano(
        monkeypatch,
        PlanoConsulta(
            consultas=[
                ConsultaPlanejada(finalidade="resposta", sql=sql_resposta),
                ConsultaPlanejada(finalidade="fontes", sql=sql_fontes),
            ],
            resposta_modelo="Entraram {1.total|numero}.",
        ),
    )

    resp = client.post("/api/consulta", json={"pergunta": "quanto entrou?", "cliente_caso_id": caso.id})

    assert resp.status_code == 200
    corpo = resp.json()
    assert corpo["resposta"] == "Entraram 3 CX e 10 KG (notas canceladas excluídas)."
    assert corpo["unidades"] == ["CX", "KG"]


def test_consulta_listagem_sem_coluna_de_unidade_devolve_unidades_vazio(
    client, db_session_factory, logar_usuario, monkeypatch
):
    session = db_session_factory()
    usuario = _criar_usuario(session, "advogado7@x.com")
    caso, _, _ = _montar_nota_com_item(session, "7" * 44)
    session.close()
    logar_usuario(usuario)

    sql = (
        "SELECT n.id AS nota_id FROM notas n "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA'"
    )
    _mockar_plano(
        monkeypatch,
        PlanoConsulta(consultas=[ConsultaPlanejada(finalidade="listagem", sql=sql)], resposta_modelo=None),
    )
    resp = client.post("/api/consulta", json={"pergunta": "liste", "cliente_caso_id": caso.id})
    assert resp.status_code == 200
    assert resp.json()["unidades"] == []


_SQL_LISTAGEM_CONTAGEM = (
    "SELECT i.id AS item_id, c.situacao FROM itens_nota i "
    "JOIN contagem_itens c ON c.item_nota_id = i.id "
    "WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou'"
)


def _consulta_listagem(client, caso_id, monkeypatch, sql):
    _mockar_plano(
        monkeypatch,
        PlanoConsulta(
            consultas=[ConsultaPlanejada(finalidade="listagem", sql=sql)], resposta_modelo=None
        ),
    )
    return client.post("/api/consulta", json={"pergunta": "liste", "cliente_caso_id": caso_id})


def test_aviso_contagem_conta_itens_sem_calculo_e_cita_ultima_falha(
    client, db_session_factory, logar_usuario, monkeypatch, trava_contagem
):
    from datetime import datetime

    from app.models.models import ContagemItem

    session = db_session_factory()
    usuario = _criar_usuario(session, "aviso@x.com")
    caso, nota, item = _montar_nota_com_item(session, "8" * 44)
    session.add(ItemNota(nota_id=nota.id, descricao_original="OUTRO", unidade="KG", quantidade=1))
    session.add(
        ContagemItem(
            item_nota_id=item.id,
            cliente_caso_id=caso.id,
            situacao="entrou",
            calculado_em=datetime(2026, 1, 2, 3, 4),
        )
    )
    session.commit()
    caso_id = caso.id
    session.close()
    logar_usuario(usuario)

    corpo = _consulta_listagem(client, caso_id, monkeypatch, _SQL_LISTAGEM_CONTAGEM).json()
    assert "1 item(ns) do caso ainda não entraram" in corpo["aviso_contagem"]
    assert "02/01/2026 03:04" in corpo["aviso_contagem"]
    assert "falhou" not in corpo["aviso_contagem"]

    trava_contagem.registrar_falha(caso_id, "RuntimeError: boom")
    corpo = _consulta_listagem(client, caso_id, monkeypatch, _SQL_LISTAGEM_CONTAGEM).json()
    assert "falhou (RuntimeError: boom" in corpo["aviso_contagem"]


def test_aviso_contagem_e_nulo_sem_contagem_na_consulta_ou_com_tudo_calculado(
    client, db_session_factory, logar_usuario, monkeypatch
):
    from app.models.models import ContagemItem

    session = db_session_factory()
    usuario = _criar_usuario(session, "aviso2@x.com")
    caso, nota, item = _montar_nota_com_item(session, "7" * 44)
    caso_id = caso.id
    item_id = item.id
    session.close()
    logar_usuario(usuario)

    # Consulta que não usa contagem_itens: sem aviso, mesmo com item sem cálculo.
    sql_notas = (
        "SELECT n.id AS nota_id FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id "
        "AND n.situacao = 'autorizada'"
    )
    assert _consulta_listagem(client, caso_id, monkeypatch, sql_notas).json()["aviso_contagem"] is None

    # Usa contagem_itens, mas todos os itens têm linha e uTrib: sem aviso.
    session = db_session_factory()
    item = session.get(ItemNota, item_id)
    item.unidade_trib, item.quantidade_trib = item.unidade, item.quantidade
    session.add(ContagemItem(item_nota_id=item_id, cliente_caso_id=caso_id, situacao="entrou"))
    session.commit()
    session.close()
    corpo = _consulta_listagem(client, caso_id, monkeypatch, _SQL_LISTAGEM_CONTAGEM).json()
    assert corpo["aviso_contagem"] is None


@pytest.fixture
def diagnostico(db_session_factory, logar_usuario):
    from decimal import Decimal
    from types import SimpleNamespace
    from app.models.models import ContagemItem
    with db_session_factory() as s:
        logar_usuario(_criar_usuario(s))
        a = ClienteCaso(nome_cliente="A", cnpj_cliente="12345678000199")
        b = ClienteCaso(nome_cliente="B", cnpj_cliente="12345678000280")
        s.add_all([a, b])
        s.flush()
        s.add_all([
            ProdutoCanonico(id=3, cliente_caso_id=a.id, nome_canonico="PRODUTO X"),
            ProdutoCanonico(id=5, cliente_caso_id=a.id, nome_canonico="PRODUTO Y"),
            ProdutoCanonico(id=9, cliente_caso_id=b.id, nome_canonico="PRODUTO EXTERNO"),
        ])
        na = Nota(chave_acesso="1" * 44, cliente_caso_id=a.id, tipo=TipoNota.ENTRADA)
        nb = Nota(chave_acesso="2" * 44, cliente_caso_id=b.id, tipo=TipoNota.ENTRADA)
        s.add_all([na, nb])
        s.commit()

        def item(situacao=None, codigo=None, produto=3, produto_contagem=3, outro_caso=False):
            caso, nota = (b, nb) if outro_caso else (a, na)
            valor = ItemNota(nota_id=nota.id, descricao_original="PRODUTO X CX", produto_canonico_id=produto,
                             unidade="KG", quantidade=Decimal(1), unidade_trib="KG", quantidade_trib=Decimal(1))
            s.add(valor)
            s.flush()
            if situacao:
                s.add(ContagemItem(item_nota_id=valor.id, cliente_caso_id=caso.id,
                                  produto_canonico_id=produto_contagem, situacao=situacao,
                                  motivo_codigo=codigo, unidade_final="KG", quantidade_convertida=Decimal(1)))
            s.commit()
            return valor
        yield SimpleNamespace(s=s, caso=a.id, outro=b.id, item=item)


def _plano_zero(condicao="c.produto_canonico_id IN (3)", extra=""):
    base = (
        "FROM contagem_itens c WHERE c.cliente_caso_id = :cliente_caso_id "
        "AND c.situacao = 'entrou' AND c.unidade_final = 'KG'"
        + (f" AND {condicao}" if condicao else "") + extra
    )
    return PlanoConsulta([
        ConsultaPlanejada("resposta", "SELECT c.unidade_final, COALESCE(SUM(c.quantidade_convertida), 0) AS total " + base),
        ConsultaPlanejada("fontes", "SELECT c.item_nota_id AS item_id " + base),
    ], "Total: {1.total|numero}.")


def _consultar_diagnostico(client, monkeypatch, cenario, plano=None):
    from unittest.mock import MagicMock
    fake = MagicMock(return_value=plano or _plano_zero())
    _mockar_plano(monkeypatch, fake)
    r = client.post("/api/consulta", json={"pergunta": "Quanto de produto X?", "cliente_caso_id": cenario.caso})
    assert r.status_code == 200, r.text
    fake.assert_called_once()
    return r.json()


def test_zero_diagnostica_motivos_e_contagens_sem_segunda_chamada_ia(client, monkeypatch, diagnostico):
    diagnostico.item("fora", "campos_trib_ausentes")
    diagnostico.item("fora", "campos_trib_ausentes")
    diagnostico.item("fora", "unidade_sem_conversao")
    corpo = _consultar_diagnostico(client, monkeypatch, diagnostico)
    assert corpo["resposta"] == "Total: 0 KG."
    aviso = corpo["aviso_contagem"]
    assert "nenhum item dos produtos (ids 3) entrou na conta" in aviso
    assert "3 item(ns) desses produtos ficaram fora" in aviso
    assert "uTrib/qTrib não importados (reprocessar campos de auditoria) (2)" in aviso
    assert "Unidade sem conversão para KG (1)" in aviso
    assert "desatualizada" not in aviso


@pytest.mark.parametrize("modo", ["sem_filtro", "nao_zero", "mais_de_cem"])
def test_nao_chama_diagnostico_fora_das_condicoes(client, monkeypatch, diagnostico, modo):
    from unittest.mock import MagicMock
    espionagem = MagicMock(side_effect=AssertionError("diagnóstico indevido"))
    monkeypatch.setattr("app.api.routes_consulta._diagnostico_do_zero", espionagem)
    if modo == "nao_zero":
        diagnostico.item("entrou")
    condicao = "" if modo == "sem_filtro" else "c.produto_canonico_id IN (3)"
    if modo == "mais_de_cem":
        condicao = "c.produto_canonico_id IN (" + ",".join(str(i) for i in range(1, 102)) + ")"
    corpo = _consultar_diagnostico(client, monkeypatch, diagnostico, _plano_zero(condicao))
    espionagem.assert_not_called()
    assert "Diagnóstico do zero" not in (corpo["aviso_contagem"] or "")


def test_zero_com_ids_do_outro_caso_nao_expoe_contagem(client, monkeypatch, diagnostico):
    diagnostico.item("fora", "unidade_sem_conversao", produto=9, produto_contagem=9, outro_caso=True)
    corpo = _consultar_diagnostico(client, monkeypatch, diagnostico, _plano_zero("c.produto_canonico_id IN (9)"))
    assert corpo["aviso_contagem"] == "Diagnóstico do zero: nenhum item do caso está ligado aos produtos (ids 9)."


def test_zero_com_vinculo_sem_linha_diagnostica_defasagem(client, monkeypatch, diagnostico):
    diagnostico.item()
    diagnostico.item(outro_caso=True)
    corpo = _consultar_diagnostico(client, monkeypatch, diagnostico)
    assert "Diagnóstico do zero: 1 item(ns) do caso estão ligados" in corpo["aviso_contagem"]
    assert "a contagem pode estar desatualizada; recalcule" in corpo["aviso_contagem"]


@pytest.mark.parametrize("produto_anterior", [5, None])
def test_zero_com_vinculo_mudado_diagnostica_item_a_item(client, monkeypatch, diagnostico, produto_anterior):
    diagnostico.item("fora", "unidade_sem_conversao")
    diagnostico.item("fora", "unidade_sem_conversao", produto_contagem=produto_anterior)
    diagnostico.item("fora", "unidade_sem_conversao", produto_contagem=produto_anterior, outro_caso=True)
    # Duas devoluções sem canônico atribuídas à compra: T_contagem > ligados
    # não pode esconder o item cujo vínculo mudou.
    diagnostico.item("devolucao_descontada", produto=None)
    diagnostico.item("devolucao_descontada", produto=None)
    corpo = _consultar_diagnostico(client, monkeypatch, diagnostico)
    aviso = corpo["aviso_contagem"]
    assert "nenhum item dos produtos (ids 3) entrou" in aviso
    assert "1 item(ns) do caso estão ligados" in aviso
    assert "Devolução descontada: 2 item(ns)." in aviso
    assert "devolucao_descontada" not in aviso and "saiu:" not in aviso
    assert "a contagem pode estar desatualizada; recalcule" in aviso


def test_devolucao_atribuida_a_compra_nao_cria_falsa_defasagem(client, monkeypatch, diagnostico):
    diagnostico.item("fora", "unidade_sem_conversao")
    diagnostico.item("devolucao_descontada", produto=None)
    corpo = _consultar_diagnostico(client, monkeypatch, diagnostico)
    aviso = corpo["aviso_contagem"]
    assert "Devolução descontada: 1 item(ns)." in aviso
    assert "devolucao_descontada" not in aviso and "saiu:" not in aviso
    assert "desatualizada" not in corpo["aviso_contagem"]


def test_zero_por_demais_filtros_com_entrou_fora_e_saida(client, monkeypatch, diagnostico):
    diagnostico.item("entrou")
    diagnostico.item("fora", None)
    diagnostico.item("fora", "codigo_futuro")
    diagnostico.item("saiu")
    corpo = _consultar_diagnostico(client, monkeypatch, diagnostico, _plano_zero(extra=" AND c.item_nota_id = 99999"))
    aviso = corpo["aviso_contagem"]
    assert "(entrou 1), então o zero vem dos demais filtros da pergunta" in aviso
    assert "Sem código do motivo (recalcule a contagem) (1)" in aviso
    assert "codigo_futuro (1)" in aviso
    assert "Saída: 1 item(ns)." in aviso
    assert "devolucao_descontada" not in aviso and "saiu:" not in aviso
    assert "desatualizada" not in aviso


def test_aviso_utrib_nulo_inclui_kg_sem_afirmar_que_ficou_fora(client, monkeypatch, diagnostico):
    item = diagnostico.item("entrou")
    item.unidade_trib = None
    item.quantidade_trib = None
    diagnostico.s.commit()
    diagnostico.item("entrou", outro_caso=True).unidade_trib = None
    diagnostico.s.commit()
    corpo = _consultar_diagnostico(client, monkeypatch, diagnostico)
    aviso = corpo["aviso_contagem"]
    assert "1 item(ns) do caso, de qualquer unidade, estão com uTrib/qTrib vazios" in aviso
    assert "Isso não quer dizer que estejam fora da conta" in aviso


@pytest.mark.parametrize("falha_na_consulta", [1, 2])
def test_falha_orm_no_diagnostico_loga_e_preserva_resposta(client, monkeypatch, diagnostico, caplog, falha_na_consulta):
    import logging
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.orm import Session
    original = Session.query
    chamadas = []

    def query(self, *entidades, **kwargs):
        # As consultas do diagnóstico são as únicas projeções agrupadas por
        # situação/motivo (3 colunas) e count/sum (2 colunas) nesta rota.
        if len(entidades) in (2, 3):
            chamadas.append(entidades)
            if len(chamadas) == falha_na_consulta:
                raise SQLAlchemyError("falha sintética")
        return original(self, *entidades, **kwargs)
    monkeypatch.setattr(Session, "query", query)
    with caplog.at_level(logging.WARNING, logger="app.api.routes_consulta"):
        corpo = _consultar_diagnostico(client, monkeypatch, diagnostico)
    assert corpo["resposta"] == "Total: 0 KG."
    assert corpo["aviso_contagem"] is None
    assert "falha no diagnóstico do zero" in caplog.text and "falha sintética" in caplog.text


@pytest.mark.parametrize("filtro, parcial", [
    ("c.produto_canonico_id IN (3)", True),
    ("c.produto_canonico_id IN (3, 5)", False),
    ("(c.produto_canonico_id IN (3) OR c.item_nota_id = 0)", False),
    ("c.item_nota_id IN (SELECT j.item_nota_id FROM contagem_itens j WHERE j.produto_canonico_id IN (3))", False),
])
def test_grupo_parcial_avisa_sem_alterar_sql_validado(client, monkeypatch, diagnostico, filtro, parcial):
    from sqlalchemy import event
    from app.core.sql_seguranca import validar_e_finalizar_sql
    diagnostico.s.get(ProdutoCanonico, 5).nome_canonico = "PRODUTO X CX 5KG"
    diagnostico.s.commit()
    plano = _plano_zero(filtro)
    esperados = [validar_e_finalizar_sql(c.sql) for c in plano.consultas]
    executados = []
    engine = diagnostico.s.get_bind()
    def capturar(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT c."):
            executados.append(statement)
    event.listen(engine, "before_cursor_execute", capturar)
    try:
        corpo = _consultar_diagnostico(client, monkeypatch, diagnostico, plano)
    finally:
        event.remove(engine, "before_cursor_execute", capturar)
    assert [c["sql"] for c in corpo["consultas"]] == esperados
    assert executados == [sql.replace(":cliente_caso_id", "?") for sql in esperados]
    aviso = corpo["aviso_contagem"] or ""
    assert ("os ids 5 do grupo não foram incluídos" in aviso) is parcial
    assert aviso.count("pertence a um grupo de canônicos equivalentes") == int(parcial)
    if parcial:
        assert aviso.startswith('O produto "PRODUTO X"')
        assert aviso.index("grupo") < aviso.index("Diagnóstico do zero")


def test_aviso_de_grupo_ignora_not_in_e_on():
    from app.api.routes_consulta import _avisos_de_grupo_parcial
    canonicos = [{"id": 3, "nome_canonico": "PRODUTO X"}, {"id": 5, "nome_canonico": "PRODUTO X CX"}]
    sqls = [
        ("listagem", "SELECT * FROM contagem_itens c WHERE c.produto_canonico_id NOT IN (3)"),
        ("listagem", "SELECT * FROM contagem_itens c JOIN produtos_canonicos p ON p.id = 3"),
    ]
    assert _avisos_de_grupo_parcial(sqls, [[3, 5]], canonicos) == []


from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.core.resposta_consulta import (
    AVISO_CONTAGEM_COM_OPCAO,
    AVISO_CONTAGEM_SEM_NOTAS,
    AVISO_MENCAO,
    AVISO_OPCAO_NAO_SE_APLICA,
    OBSERVACAO_CANCELADAS,
)
from app.core.sql_seguranca import ROTULO_ESCOLHA_CANCELADAS
from app.models.models import ContagemItem, SituacaoNota


@pytest.fixture
def cenario_canceladas(db_session_factory, logar_usuario):
    with db_session_factory() as s:
        usuario = _criar_usuario(s)
        caso, autorizada, item = _montar_nota_com_item(s, "4" * 44)
        cancelada = Nota(
            chave_acesso="5" * 44, tipo=TipoNota.ENTRADA, cliente_caso_id=caso.id,
            situacao=SituacaoNota.CANCELADA, valor_total=Decimal(20),
        )
        s.add(cancelada)
        s.flush()
        item_cancelado = ItemNota(
            nota_id=cancelada.id, descricao_original="PRODUTO TESTE", unidade="KG",
            quantidade=Decimal(2), valor_total=Decimal(20), produto_canonico_id=item.produto_canonico_id,
        )
        s.add(item_cancelado)
        s.commit()
        logar_usuario(usuario)
        yield SimpleNamespace(s=s, caso=caso.id, usuario=usuario.id, item=item, item_cancelado=item_cancelado)


def _base_notas(escolha):
    forma = {
        "excluir": "= 'AUTORIZADA'",
        "incluir": "IN ('AUTORIZADA','CANCELADA')",
        "somente": "= 'CANCELADA'",
    }[escolha]
    return (
        "FROM notas n JOIN itens_nota i ON i.nota_id = n.id "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao " + forma
    )


def _plano_notas(escolha="excluir", sql_resposta=None, modelo="Foram encontradas {1.total|numero} notas."):
    base = _base_notas(escolha)
    return PlanoConsulta([
        ConsultaPlanejada("resposta", sql_resposta or "SELECT COUNT(*) AS total " + base),
        ConsultaPlanejada("fontes", "SELECT n.id AS nota_id, i.id AS item_id, n.situacao " + base),
    ], modelo)


def _post_canceladas(client, monkeypatch, cenario, plano, **campos):
    fake = MagicMock(return_value=plano)
    _mockar_plano(monkeypatch, fake)
    r = client.post("/api/consulta", json={"pergunta": "quanto entrou?", "cliente_caso_id": cenario.caso, **campos})
    fake.assert_called_once()
    return r, fake


@pytest.mark.parametrize("campos", [{}, {"canceladas": None}])
def test_canceladas_ausente_ou_null_usa_excluir(client, monkeypatch, cenario_canceladas, campos):
    r, fake = _post_canceladas(client, monkeypatch, cenario_canceladas, _plano_notas(), **campos)
    assert r.status_code == 200, r.text
    assert fake.call_args.args[2] == "excluir"
    corpo = r.json()
    assert corpo["canceladas"] == "excluir"
    assert corpo["canceladas_conferida"] is True
    assert corpo["aviso_canceladas"] is None
    assert corpo["resposta"] == "Foram encontradas 1 notas (notas canceladas excluídas)."
    assert corpo["sql_gerado"].startswith("-- Notas canceladas: excluir\n")


@pytest.mark.parametrize("escolha, total", [("incluir", 2), ("somente", 1)])
def test_cada_opcao_confere_e_observa_notas_ligadas(client, monkeypatch, cenario_canceladas, escolha, total):
    r, fake = _post_canceladas(client, monkeypatch, cenario_canceladas, _plano_notas(escolha), canceladas=escolha)
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert fake.call_args.args[2] == escolha
    assert corpo["canceladas"] == escolha
    assert corpo["canceladas_conferida"] is True
    assert corpo["aviso_canceladas"] is None
    assert corpo["resposta"] == f"Foram encontradas {total} notas" + OBSERVACAO_CANCELADAS[escolha] + "."
    assert corpo["sql_gerado"].startswith(f"-- Notas canceladas: {escolha}\n")


@pytest.mark.parametrize("escolha", ["todas", "EXCLUIR", 1, ""])
def test_opcao_invalida_nao_chama_ia(client, monkeypatch, cenario_canceladas, escolha):
    fake = MagicMock()
    _mockar_plano(monkeypatch, fake)
    r = client.post("/api/consulta", json={"pergunta": "quanto?", "cliente_caso_id": cenario_canceladas.caso, "canceladas": escolha})
    assert r.status_code == 422
    fake.assert_not_called()


@pytest.mark.parametrize("escolha, plano, trecho", [
    ("incluir", _plano_notas("excluir"), "Incluir canceladas"),
    ("excluir", _plano_notas("excluir", "SELECT COUNT(*) AS total FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id"), "Sem canceladas"),
    *[
        (escolha, PlanoConsulta([ConsultaPlanejada("listagem", "SELECT i.unidade, SUM(i.quantidade) AS t FROM itens_nota i WHERE i.produto_canonico_id = 3 AND EXISTS (SELECT 1 FROM contagem_itens c WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou') GROUP BY i.unidade")], None), "Com a opção")
        for escolha in ("incluir", "somente")
    ],
    ("excluir", _plano_notas("incluir"), "Sem canceladas"),
    ("somente", PlanoConsulta([ConsultaPlanejada("listagem", "SELECT i.id AS item_id FROM itens_nota i JOIN produtos_canonicos p ON p.id = i.produto_canonico_id WHERE p.cliente_caso_id = :cliente_caso_id")], None), "Com a opção"),
])
def test_forma_fora_da_opcao_bloqueia_tudo_e_audita(client, monkeypatch, cenario_canceladas, escolha, plano, trecho):
    sessoes = MagicMock()
    monkeypatch.setattr("app.api.routes_consulta.SessionConsulta", sessoes)
    r, _ = _post_canceladas(client, monkeypatch, cenario_canceladas, plano, canceladas=escolha)
    assert r.status_code == 422, r.text
    assert trecho in r.json()["detail"]
    sessoes.assert_not_called()
    log = cenario_canceladas.s.query(LogAuditoria).one()
    assert log.sql_gerado.startswith(f"-- Notas canceladas: {escolha}\n")
    assert log.resultado_resumo == r.json()["detail"]


@pytest.mark.parametrize("escolha", ["excluir", "incluir", "somente"])
def test_listagem_de_contagem_avisa_sem_recusar(client, monkeypatch, cenario_canceladas, escolha):
    plano = PlanoConsulta([ConsultaPlanejada("listagem", _SQL_LISTAGEM_CONTAGEM)], None)
    r, _ = _post_canceladas(client, monkeypatch, cenario_canceladas, plano, canceladas=escolha, pergunta="liste")
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["canceladas_conferida"] is False
    esperado = AVISO_CONTAGEM_SEM_NOTAS if escolha == "excluir" else AVISO_CONTAGEM_COM_OPCAO.format(marcada=ROTULO_ESCOLHA_CANCELADAS[escolha])
    assert corpo["aviso_canceladas"] == esperado
    assert corpo["sql_gerado"].startswith(f"-- Notas canceladas: {escolha}\n")
    resumo = cenario_canceladas.s.query(LogAuditoria).one().resultado_resumo
    assert "não conferida" in resumo
    if escolha != "excluir":
        assert "contagem_fora_da_opcao" in resumo


@pytest.mark.parametrize("escolha", ["incluir", "somente"])
def test_contagem_com_opcao_preserva_frase_da_ia_sem_observacao(client, monkeypatch, diagnostico, escolha):
    r, _ = _post_canceladas(client, monkeypatch, diagnostico, _plano_zero(), canceladas=escolha)
    assert r.status_code == 200, r.text
    assert r.json()["resposta"] == "Total: 0 KG."
    assert r.json()["canceladas_conferida"] is False
    assert r.json()["aviso_canceladas"] == AVISO_CONTAGEM_COM_OPCAO.format(marcada=ROTULO_ESCOLHA_CANCELADAS[escolha])


def test_bloqueio_com_pergunta_divergente_tem_complemento_no_detail_e_log(client, monkeypatch, cenario_canceladas):
    sessoes = MagicMock()
    monkeypatch.setattr("app.api.routes_consulta.SessionConsulta", sessoes)
    r, _ = _post_canceladas(client, monkeypatch, cenario_canceladas, _plano_notas("incluir"), pergunta="quanto entrou incluindo as notas canceladas?")
    assert r.status_code == 422, r.text
    assert r.json()["detail"].endswith('marque "Incluir canceladas" e pergunte de novo.')
    log = cenario_canceladas.s.query(LogAuditoria).one()
    assert log.resultado_resumo == r.json()["detail"]
    assert log.sql_gerado.startswith("-- Notas canceladas: excluir\n")
    sessoes.assert_not_called()


@pytest.mark.parametrize("listagem", [False, True])
def test_pergunta_divergente_avisa_e_mantem_opcao_no_sucesso(client, monkeypatch, cenario_canceladas, listagem):
    plano = _plano_notas()
    if listagem:
        plano = PlanoConsulta([ConsultaPlanejada("listagem", plano.consultas[1].sql)], None)
    r, _ = _post_canceladas(client, monkeypatch, cenario_canceladas, plano, pergunta="quanto entrou incluindo as notas canceladas?")
    assert r.status_code == 200, r.text
    assert "A consulta foi gerada com a opção marcada." in r.json()["aviso_canceladas"]
    assert r.json()["canceladas"] == "excluir"
    assert "aviso de canceladas" in cenario_canceladas.s.query(LogAuditoria).one().resultado_resumo


@pytest.mark.parametrize("listagem", [False, True])
@pytest.mark.parametrize("escolha, pergunta", [
    ("excluir", "Valor total sem as canceladas"),
    ("incluir", "Total incluindo as notas canceladas"),
    ("somente", "Liste só as canceladas"),
])
def test_mencao_igual_a_opcao_tambem_avisa_na_rota(client, monkeypatch, cenario_canceladas, escolha, pergunta, listagem):
    plano = _plano_notas(escolha)
    if listagem:
        plano = PlanoConsulta([ConsultaPlanejada("listagem", plano.consultas[1].sql)], None)
    r, _ = _post_canceladas(client, monkeypatch, cenario_canceladas, plano, canceladas=escolha, pergunta=pergunta)
    assert r.status_code == 200, r.text
    assert r.json()["canceladas_conferida"] is True
    assert r.json()["aviso_canceladas"] == AVISO_MENCAO.format(marcada=ROTULO_ESCOLHA_CANCELADAS[escolha])
    assert "aviso de canceladas" in cenario_canceladas.s.query(LogAuditoria).one().resultado_resumo


def test_contagem_com_notas_e_incluir_fica_sem_observacao(client, monkeypatch, cenario_canceladas):
    base = _base_notas("incluir").replace("WHERE", "JOIN contagem_itens c ON c.item_nota_id = i.id WHERE")
    plano = PlanoConsulta([
        ConsultaPlanejada("resposta", "SELECT COUNT(*) AS total " + base),
        ConsultaPlanejada("fontes", "SELECT i.id AS item_id, n.situacao " + base),
    ], "Total: {1.total|numero}.")
    r, _ = _post_canceladas(client, monkeypatch, cenario_canceladas, plano, canceladas="incluir")
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["resposta"] == "Total: 0."
    assert corpo["canceladas_conferida"] is False
    assert 'que não segue a opção "Incluir canceladas"' in corpo["aviso_canceladas"]
    assert "não conferida" in cenario_canceladas.s.query(LogAuditoria).one().resultado_resumo


@pytest.mark.parametrize("escolha, sql, motivo", [
    ("excluir", "SELECT (SELECT COALESCE(SUM(c.quantidade_convertida), 0) FROM contagem_itens c WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou' AND c.unidade_final = 'KG') AS total FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA' LIMIT 1", "continua contando até o próximo recálculo"),
    ("excluir", "SELECT d.total FROM notas n JOIN (SELECT COALESCE(SUM(c.quantidade_convertida), 0) AS total FROM contagem_itens c WHERE c.cliente_caso_id = :cliente_caso_id AND c.situacao = 'entrou' AND c.unidade_final = 'KG') d ON 1 = 1 WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA' LIMIT 1", "continua contando até o próximo recálculo"),
    ("excluir", "SELECT COUNT(*) AS total FROM notas n JOIN itens_nota i ON i.nota_id = n.id JOIN contagem_itens c ON 1 = 1 WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA' AND c.situacao = 'entrou'", "continua contando até o próximo recálculo"),
    ("somente", "SELECT (SELECT COALESCE(SUM(i.valor_total), 0) FROM itens_nota i WHERE i.produto_canonico_id = 5) AS total FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'CANCELADA' LIMIT 1", "parte do resultado vem de um cálculo à parte"),
    ("somente", "SELECT d.total FROM notas n JOIN (SELECT COALESCE(SUM(i.valor_total), 0) AS total FROM itens_nota i WHERE i.produto_canonico_id = 5) d ON 1 = 1 WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'CANCELADA' LIMIT 1", "parte dela lê itens sem ligar cada item à sua nota"),
    ("incluir", "SELECT COALESCE(SUM(n.valor_total), 0) AS total FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao IN ('AUTORIZADA','CANCELADA') GROUP BY n.situacao ORDER BY n.situacao LIMIT 1", "ela limita o número de linhas depois de ordenar ou agrupar pela situação da nota"),
    ("incluir", "SELECT COALESCE(SUM(n.valor_total), 0) AS total FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao IN ('AUTORIZADA','CANCELADA') GROUP BY n.situacao ORDER BY n.situacao DESC LIMIT 200 OFFSET 1", "ela limita o número de linhas depois de ordenar ou agrupar pela situação da nota"),
    ("excluir", "SELECT i.unidade, SUM(i.quantidade) AS total FROM notas n JOIN itens_nota i ON i.nota_id = i.nota_id WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA' GROUP BY i.unidade", "parte dela lê itens sem ligar cada item à sua nota"),
    ("excluir", "SELECT (SELECT COALESCE(SUM(i.valor_total), 0) FROM itens_nota i JOIN produtos_canonicos p ON p.id = i.produto_canonico_id WHERE p.cliente_caso_id = :cliente_caso_id) AS total FROM notas n WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao = 'AUTORIZADA' LIMIT 1", 'Não foi possível conferir a opção "Sem canceladas"'),
])
def test_resposta_sem_prova_tem_aviso_e_nao_recebe_observacao(client, monkeypatch, cenario_canceladas, escolha, sql, motivo):
    r, _ = _post_canceladas(client, monkeypatch, cenario_canceladas, _plano_notas(escolha, sql), canceladas=escolha)
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["resposta"] is not None
    assert OBSERVACAO_CANCELADAS[escolha] not in corpo["resposta"]
    assert corpo["canceladas_conferida"] is False
    assert motivo in corpo["aviso_canceladas"]
    if escolha == "somente":
        assert 'Não foi possível conferir a opção "Só canceladas"' in corpo["aviso_canceladas"]


def test_nota_cancelada_na_contagem_defasada_nao_vaza_no_total_excluir(client, monkeypatch, cenario_canceladas):
    c = cenario_canceladas
    for item, quantidade in ((c.item, Decimal(4)), (c.item_cancelado, Decimal(10))):
        c.s.add(ContagemItem(
            item_nota_id=item.id, cliente_caso_id=c.caso, situacao="entrou",
            unidade_final="KG", quantidade_convertida=quantidade,
        ))
    c.s.commit()
    base = _base_notas("excluir").replace("WHERE", "JOIN contagem_itens c ON c.item_nota_id = i.id WHERE") + " AND c.situacao = 'entrou'"
    plano = PlanoConsulta([
        ConsultaPlanejada("resposta", "SELECT c.unidade_final, COALESCE(SUM(c.quantidade_convertida), 0) AS kg " + base + " GROUP BY c.unidade_final"),
        ConsultaPlanejada("fontes", "SELECT i.id AS item_id, n.id AS nota_id, c.unidade_final " + base),
    ], "Entraram {1.kg|numero}.")
    r, _ = _post_canceladas(client, monkeypatch, c, plano)
    assert r.status_code == 200, r.text
    assert r.json()["resposta"] == "Entraram 4 KG (notas canceladas excluídas)."
    assert r.json()["canceladas_conferida"] is True
    assert r.json()["aviso_canceladas"] is None


@pytest.mark.parametrize("escolha", ["excluir", "incluir", "somente"])
@pytest.mark.parametrize("marcador", [False, True])
@pytest.mark.parametrize("texto", ["incluindo canceladas", "incluindo as notas canceladas", "com cancelamento", "o fornecedor cancelou"])
def test_cancelamento_na_frase_ou_marcador_derruba_resposta(client, monkeypatch, cenario_canceladas, escolha, marcador, texto):
    sql = f"SELECT COUNT(*) AS total, '{texto}' AS obs " + _base_notas(escolha)
    modelo = "Total: {1.total|numero}, {1.obs}." if marcador else "Total: {1.total|numero}, " + texto + "."
    r, _ = _post_canceladas(client, monkeypatch, cenario_canceladas, _plano_notas(escolha, sql, modelo), canceladas=escolha)
    assert r.status_code == 200, r.text
    assert r.json()["resposta"] is None
    resumo = cenario_canceladas.s.query(LogAuditoria).one().resultado_resumo
    assert "Resposta não montada" in resumo and "cancelamento" in resumo


@pytest.mark.parametrize("escolha, chamadas", [("somente", 0), ("incluir", 1)])
def test_diagnostico_zero_nao_roda_so_com_somente(client, monkeypatch, diagnostico, escolha, chamadas):
    from app.api.routes_consulta import _diagnostico_do_zero
    espiao = MagicMock(wraps=_diagnostico_do_zero)
    monkeypatch.setattr("app.api.routes_consulta._diagnostico_do_zero", espiao)
    r, _ = _post_canceladas(client, monkeypatch, diagnostico, _plano_zero(), canceladas=escolha)
    assert r.status_code == 200, r.text
    assert espiao.call_count == chamadas
    if escolha == "somente":
        assert "Diagnóstico do zero" not in (r.json()["aviso_contagem"] or "")
    assert f'que não segue a opção "{ROTULO_ESCOLHA_CANCELADAS[escolha]}"' in r.json()["aviso_canceladas"]


def test_diagnostico_zero_nao_devolve_prefixo_vazio(diagnostico):
    from app.api.routes_consulta import _diagnostico_do_zero
    nota = diagnostico.s.query(Nota).filter_by(cliente_caso_id=diagnostico.caso).one()
    item = ItemNota(nota_id=nota.id, produto_canonico_id=3, descricao_original="PRODUTO TESTE", unidade="KG", quantidade=Decimal(1))
    diagnostico.s.add(item)
    diagnostico.s.flush()
    diagnostico.s.add(ContagemItem(
        item_nota_id=item.id, cliente_caso_id=diagnostico.outro, produto_canonico_id=3,
        situacao="entrou", unidade_final="KG", quantidade_convertida=Decimal(1),
    ))
    diagnostico.s.commit()
    assert _diagnostico_do_zero(diagnostico.s, diagnostico.caso, {3}) is None


@pytest.mark.parametrize("escolha", ["excluir", "incluir", "somente"])
def test_listagem_so_catalogo_nao_confere_e_avisa_conforme_opcao(client, monkeypatch, cenario_canceladas, escolha):
    sql = "SELECT p.id, p.nome_canonico FROM produtos_canonicos p WHERE p.cliente_caso_id = :cliente_caso_id"
    plano = PlanoConsulta([ConsultaPlanejada("listagem", sql)], None)
    r, _ = _post_canceladas(client, monkeypatch, cenario_canceladas, plano, canceladas=escolha, pergunta="liste")
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["canceladas_conferida"] is False
    esperado = None if escolha == "excluir" else AVISO_OPCAO_NAO_SE_APLICA.format(marcada=ROTULO_ESCOLHA_CANCELADAS[escolha])
    assert corpo["aviso_canceladas"] == esperado


def test_plano_de_notas_e_catalogo_nao_e_so_catalogo(client, monkeypatch, cenario_canceladas):
    plano = _plano_notas("incluir")
    plano.consultas[1].sql = "SELECT p.id, p.nome_canonico FROM produtos_canonicos p WHERE p.cliente_caso_id = :cliente_caso_id"
    r, _ = _post_canceladas(client, monkeypatch, cenario_canceladas, plano, canceladas="incluir")
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["canceladas_conferida"] is False
    assert 'Não foi possível conferir a opção "Incluir canceladas"' in corpo["aviso_canceladas"]
    assert "A consulta gerada não lê notas fiscais" not in corpo["aviso_canceladas"]


def test_catalogo_com_excluir_e_mencao_so_exibe_aviso_da_pergunta(client, monkeypatch, cenario_canceladas):
    sql = "SELECT p.id, p.nome_canonico FROM produtos_canonicos p WHERE p.cliente_caso_id = :cliente_caso_id"
    plano = PlanoConsulta([ConsultaPlanejada("listagem", sql)], None)
    r, _ = _post_canceladas(client, monkeypatch, cenario_canceladas, plano, pergunta="Liste as notas com cancelamento")
    assert r.status_code == 200, r.text
    assert r.json()["canceladas_conferida"] is False
    assert r.json()["aviso_canceladas"] == AVISO_MENCAO.format(marcada="Sem canceladas")


def test_incluir_com_using_e_pergunta_divergente_bloqueia_antes_de_executar(client, monkeypatch, cenario_canceladas):
    sql = (
        "SELECT SUM(n.valor_total) AS total FROM notas n "
        "JOIN (SELECT 'AUTORIZADA' AS situacao) v USING (situacao) "
        "WHERE n.cliente_caso_id = :cliente_caso_id AND n.situacao IN ('AUTORIZADA','CANCELADA')"
    )
    sessoes = MagicMock()
    monkeypatch.setattr("app.api.routes_consulta.SessionConsulta", sessoes)
    r, _ = _post_canceladas(
        client, monkeypatch, cenario_canceladas, _plano_notas("incluir", sql),
        canceladas="incluir", pergunta="Quanto entrou sem as canceladas?",
    )
    assert r.status_code == 422, r.text
    assert "JOIN com USING ou NATURAL" in r.json()["detail"]
    assert r.json()["detail"].endswith('marque "Sem canceladas" e pergunte de novo.')
    sessoes.assert_not_called()
    log = cenario_canceladas.s.query(LogAuditoria).one()
    assert log.sql_gerado.startswith("-- Notas canceladas: incluir\n")
    assert log.resultado_resumo == r.json()["detail"]
