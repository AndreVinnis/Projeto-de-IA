"""
Correções da revisão crítica da contagem: exportação paginada por chave,
devolução contada no produto da compra, FKs/exclusão de caso, motivos curtos
e claros, falha do recálculo visível, trava sem corrida e alertas de finNFe.
"""

import csv
import io
import json
from datetime import datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from app.contagem.motor import TAMANHO_MOTIVO, _cortar, recalcular_contagem
from app.models.models import (
    ContagemItem,
    ItemNota,
    Nota,
    NotaReferencia,
    TipoNota,
)
from app.relatorios import exportacao_itens
from app.relatorios.exportacao_itens import filtrar_itens, linhas_exportacao
from app.workers import tasks
from app.workers.tasks import recalcular_contagem_caso
from tests.test_contagem_motor import (
    CLIENTE,
    FORNECEDOR,
    OUTRO_FORNECEDOR,
    _alertas,
    _canonico,
    _caso,
    _compra,
    _contagem,
    _devolucao,
    _nota,
    _rodar,
)
from tests.test_routes_contagem import _csv, _usuario


# ----------------------------------------------------------------- 1. paginação


def test_exportacao_pagina_por_chave_e_traz_todas_as_linhas(db_session_factory, monkeypatch):
    s = db_session_factory()
    caso = _caso(s)
    notas = [
        _compra(s, caso, [dict(quantidade=Decimal(n + 1)) for n in range(3)], numero="1", data=datetime(2021, 1, 1)),
        _compra(s, caso, [dict(quantidade=Decimal(n + 10)) for n in range(3)], numero="2", data=datetime(2021, 2, 1)),
        _compra(s, caso, [dict(quantidade=Decimal(n + 20)) for n in range(2)], numero="3", data=datetime(2021, 3, 1)),
    ]
    _devolucao(s, caso, [dict(quantidade=Decimal(1)), dict(quantidade=Decimal(2))],
               refs=[notas[0].chave_acesso], numero="4", data=datetime(2021, 4, 1))
    _rodar(s, caso)

    monkeypatch.setattr(exportacao_itens, "_CHUNK", 3)
    blocos = []
    original = exportacao_itens._bloco

    def espiao(db, registros):
        blocos.append(len(registros))
        return original(db, registros)

    monkeypatch.setattr(exportacao_itens, "_bloco", espiao)

    linhas = list(linhas_exportacao(s, filtrar_itens(s, cliente_caso_id=caso.id)))

    assert len(linhas) == 10
    assert blocos == [3, 3, 3, 1]
    # ordem da query preservada (data, nota, nItem) e referências carregadas por bloco
    assert [l["numero_item"] for l in linhas] == [1, 2, 3, 1, 2, 3, 1, 2, 1, 2]
    assert [l["chaves_referenciadas"] for l in linhas[-2:]] == [notas[0].chave_acesso] * 2
    assert len({(l["chave_acesso"], l["numero_item"]) for l in linhas}) == 10


def test_exportacao_csv_pela_api_com_bloco_menor_que_o_total(client, db_session_factory, logar_usuario, monkeypatch):
    s = db_session_factory()
    logar_usuario(_usuario(s))
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal(n + 1)) for n in range(10)])
    _rodar(s, caso)
    monkeypatch.setattr(exportacao_itens, "_CHUNK", 3)

    r = client.get("/api/contagem/itens/exportar", params={"cliente_caso_id": caso.id})

    assert r.status_code == 200
    assert len(_csv(r)) == 10


# ---------------------------------------------------- 2. devolução no produto da compra


@pytest.mark.parametrize("criterio", ["gtin", "descricao"])
def test_devolucao_sem_canonico_desconta_no_produto_da_compra(
    client, db_session_factory, logar_usuario, criterio
):
    s = db_session_factory()
    logar_usuario(_usuario(s))
    caso = _caso(s)
    a = _canonico(s, caso, "Produto A")
    extra = dict(cean="7891000100103") if criterio == "gtin" else {}
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"), produto_canonico_id=a.id,
                                     descricao_original="LINGUICA AAA", **extra)])
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("40"), descricao_original="LINGUICA AAA", **extra)],
                     refs=[compra.chave_acesso])
    _rodar(s, caso)

    c = _contagem(s, dev.itens_criados[0])
    assert c.situacao == "devolucao_descontada" and c.quantidade_descontada == Decimal("40")

    resumo = client.get("/api/contagem/resumo", params={"cliente_caso_id": caso.id}).json()
    assert [p["produto"] for p in resumo["produtos"]] == ["Produto A"]
    (p,) = resumo["produtos"]
    assert (Decimal(p["bruto"]), Decimal(p["devolvido"]), Decimal(p["liquido"])) == (
        Decimal(100), Decimal(40), Decimal(60))

    # o filtro por produto e a coluna "Produto efetivo" também usam o da compra
    r = client.get("/api/contagem/itens/exportar", params={"cliente_caso_id": caso.id, "produto_canonico_id": a.id})
    linhas = _csv(r)
    assert len(linhas) == 2
    assert {l["Produto efetivo"] for l in linhas} == {"Produto A"}
    assert dev.itens_criados[0].produto_canonico_id is None


def test_devolucao_com_canonico_diferente_nao_desconta_da_compra(client, db_session_factory, logar_usuario):
    s = db_session_factory()
    logar_usuario(_usuario(s))
    caso = _caso(s)
    a, b = _canonico(s, caso, "Produto A"), _canonico(s, caso, "Produto B")
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"), produto_canonico_id=a.id,
                                     descricao_original="LINGUICA AAA", cean="7891000100103")])
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("40"), produto_canonico_id=b.id,
                                     descricao_original="LINGUICA AAA", cean="7891000100103")],
                     refs=[compra.chave_acesso])
    _rodar(s, caso)

    c = _contagem(s, dev.itens_criados[0])
    assert c.situacao == "fora" and c.item_compra_id is None
    assert "produto normalizado diferente" in c.motivo

    resumo = client.get("/api/contagem/resumo", params={"cliente_caso_id": caso.id}).json()
    por_nome = {p["produto"]: p for p in resumo["produtos"]}
    assert (Decimal(por_nome["Produto A"]["devolvido"]), Decimal(por_nome["Produto A"]["liquido"])) == (
        Decimal(0), Decimal(100))


def test_devolucao_com_canonico_diferente_escolhe_outro_candidato_compativel(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    a, b = _canonico(s, caso, "Produto A"), _canonico(s, caso, "Produto B")
    compra = _compra(s, caso, [
        dict(quantidade=Decimal("100"), produto_canonico_id=a.id, descricao_original="MESMA"),
        dict(quantidade=Decimal("100"), produto_canonico_id=b.id, descricao_original="MESMA"),
    ])
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("40"), produto_canonico_id=b.id, descricao_original="MESMA")],
                     refs=[compra.chave_acesso])
    _rodar(s, caso)
    c = _contagem(s, dev.itens_criados[0])
    assert c.situacao == "devolucao_descontada"
    assert c.item_compra_id == compra.itens_criados[1].id  # o do canônico B


# ----------------------------------------------------- 3. FK e exclusão de caso


def test_fk_item_compra_id_e_set_null():
    (fk,) = ContagemItem.__table__.c.item_compra_id.foreign_keys
    assert fk.ondelete == "SET NULL"


def _ligar_fks_sqlite(session):
    session.connection().exec_driver_sql("PRAGMA foreign_keys=ON")
    session.commit()
    assert session.connection().exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_apagar_item_de_compra_zera_item_compra_id_com_fk_ativa(db_session_factory):
    s = db_session_factory()
    _ligar_fks_sqlite(s)
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))])
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("40"))], refs=[compra.chave_acesso])
    _rodar(s, caso)
    assert _contagem(s, dev.itens_criados[0]).item_compra_id == compra.itens_criados[0].id

    s.query(ContagemItem).filter(ContagemItem.item_nota_id == compra.itens_criados[0].id).delete()
    s.query(ItemNota).filter(ItemNota.id == compra.itens_criados[0].id).delete()
    s.commit()

    assert _contagem(s, dev.itens_criados[0]).item_compra_id is None


def test_excluir_caso_apaga_contagem_e_referencias(client, db_session_factory, logar_usuario):
    from tests.test_routes_casos import _criar_admin

    s = db_session_factory()
    _ligar_fks_sqlite(s)
    admin = _criar_admin(s)
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))])
    _devolucao(s, caso, [dict(quantidade=Decimal("40"))], refs=[compra.chave_acesso])
    _rodar(s, caso)
    assert s.query(ContagemItem).count() == 2 and s.query(NotaReferencia).count() == 1
    logar_usuario(admin)

    resp = client.delete(f"/api/casos/{caso.id}")

    assert resp.status_code == 204
    s.expire_all()
    assert s.query(ContagemItem).count() == 0
    assert s.query(NotaReferencia).count() == 0
    assert s.query(Nota).count() == 0 and s.query(ItemNota).count() == 0


# -------------------------------------------------------------- 4. motivo curto


def _chaves_ficticias(n):
    return [f"{9000 + i:044d}" for i in range(n)]


def test_devolucao_com_12_refnfe_sem_compra_tem_motivo_curto_e_lista_nos_alertas(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    refs = _chaves_ficticias(12)
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("40"))], refs=refs)
    _rodar(s, caso)

    c = _contagem(s, dev.itens_criados[0])
    assert c.situacao == "fora"
    assert len(c.motivo) <= TAMANHO_MOTIVO
    assert "12 chaves citadas" in c.motivo and "12 não importada(s)" in c.motivo
    for chave in refs:
        assert chave not in c.motivo
        assert chave in " ".join(_alertas(c))


def test_devolucao_com_12_refnfe_sem_item_correspondente_tem_motivo_curto(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"), descricao_original="OUTRO PRODUTO")])
    refs = [compra.chave_acesso] + _chaves_ficticias(11)
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("40"), descricao_original="ALGO DIFERENTE")], refs=refs)
    _rodar(s, caso)

    c = _contagem(s, dev.itens_criados[0])
    assert c.situacao == "fora" and len(c.motivo) <= TAMANHO_MOTIVO
    assert "12 chaves citadas" in c.motivo
    assert all(chave in " ".join(_alertas(c)) for chave in refs)


def test_cortar_respeita_o_tamanho_da_coluna():
    assert _cortar(None, 500) is None
    assert _cortar("x" * 500, 500) == "x" * 500
    longo = _cortar("y" * 900, 500)
    assert len(longo) == 500 and longo.endswith("...")
    assert _cortar("KG-LONGO-DEMAIS", 10) == "KG-LONGO-D"


def test_gravacao_trunca_fator_e_unidade_defensivamente(db_session_factory, monkeypatch):
    from app.contagem import motor
    from app.contagem.conversao import Conversao

    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("5"))])
    monkeypatch.setattr(
        motor, "converter_item",
        lambda *a, **k: Conversao(Decimal(5), "QUILOGRAMAS-LONGO", Decimal(1), "f" * 400, "descricao"),
    )
    _rodar(s, caso)
    c = _contagem(s, compra.itens_criados[0])
    assert len(c.fator_descricao) == 255 and len(c.unidade_final) == 10


# ------------------------------------------ 5. falha do recálculo visível para a tela


def test_falha_no_recalculo_loga_e_fica_legivel_no_resumo(
    client, db_session_factory, logar_usuario, trava_contagem, monkeypatch
):
    s = db_session_factory()
    logar_usuario(_usuario(s))
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal("10"))])
    log = MagicMock()
    monkeypatch.setattr(tasks, "logger", log)
    original = tasks.recalcular_contagem

    def explode(db, caso_id):
        raise RuntimeError("banco fora")

    monkeypatch.setattr(tasks, "recalcular_contagem", explode)
    resultado = recalcular_contagem_caso(caso.id)

    assert resultado["status"] == "erro_inesperado"
    log.exception.assert_called_once()
    assert caso.id in log.exception.call_args.args
    assert "banco fora" in trava_contagem.falhas[caso.id]
    r = client.get("/api/contagem/resumo", params={"cliente_caso_id": caso.id}).json()
    assert "banco fora" in r["ultima_falha"]["texto"] and r["ultima_falha"]["em"]

    # o próximo sucesso apaga a falha
    monkeypatch.setattr(tasks, "recalcular_contagem", original)
    assert recalcular_contagem_caso(caso.id)["status"] == "ok"
    assert trava_contagem.falhas == {}
    assert client.get("/api/contagem/resumo", params={"cliente_caso_id": caso.id}).json()["ultima_falha"] is None


# -------------------------------------------------------------- 7. corrida na trava


def test_quem_nao_consegue_a_trava_ja_marcou_sujo_antes_de_tentar(db_session_factory, trava_contagem, monkeypatch):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal("10"))])
    vistos = []
    original = trava_contagem.adquirir

    def adquirir_espiao(caso_id, task_id):
        vistos.append(caso_id in trava_contagem.sujos)  # a marca já existe nesse instante?
        return original(caso_id, task_id)

    monkeypatch.setattr("app.core.trava_contagem.adquirir", adquirir_espiao)
    trava_contagem.donos[caso.id] = "outra-task"

    assert recalcular_contagem_caso(caso.id)["status"] == "ja_em_andamento"
    assert vistos == [True]
    assert caso.id in trava_contagem.sujos


def test_dono_consome_a_propria_marca_ao_adquirir(db_session_factory, trava_contagem):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal("10"))])
    resultado = recalcular_contagem_caso(caso.id)
    assert resultado["status"] == "ok" and resultado["rodadas"] == 1  # a marca própria não gera 2ª rodada
    assert trava_contagem.sujos == set()


def test_trava_perdida_antes_de_gravar_descarta_o_calculo(db_session_factory, trava_contagem, monkeypatch):
    s = db_session_factory()
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal("10"))])
    monkeypatch.setattr("app.core.trava_contagem.renovar", lambda caso_id, task_id: False)

    resultado = recalcular_contagem_caso(caso.id)

    assert resultado["status"] == "trava_perdida"
    assert s.query(ContagemItem).count() == 0  # nada gravado
    assert caso.id in trava_contagem.sujos  # outra execução deve recalcular


# --------------------------------------------------- 9. itens sem cálculo no resumo


def test_resumo_informa_itens_sem_calculo(client, db_session_factory, logar_usuario):
    s = db_session_factory()
    logar_usuario(_usuario(s))
    caso = _caso(s)
    _compra(s, caso, [dict(quantidade=Decimal("10"))], numero="1")

    antes = client.get("/api/contagem/resumo", params={"cliente_caso_id": caso.id}).json()
    assert antes["calculado"] is False and antes["itens_sem_calculo"] == 1 and antes["produtos"] == []

    _rodar(s, caso)
    depois = client.get("/api/contagem/resumo", params={"cliente_caso_id": caso.id}).json()
    assert depois["calculado"] is True and depois["itens_sem_calculo"] == 0

    _compra(s, caso, [dict(quantidade=Decimal("5")), dict(quantidade=Decimal("6"))], numero="2")  # depois do cálculo
    r = client.get("/api/contagem/resumo", params={"cliente_caso_id": caso.id}).json()
    assert r["itens_sem_calculo"] == 2
    assert Decimal(r["produtos"][0]["bruto"]) == Decimal(10)  # os 2 itens novos não entram nos totais


# ------------------------------------------------------- 10. motivos que explicam


def test_motivo_compra_citada_nao_importada(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    ausente = "7" * 44
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("5"))], refs=[ausente])
    _rodar(s, caso)
    motivo = _contagem(s, dev.itens_criados[0]).motivo
    assert f"{ausente}: compra citada não importada" in motivo


def test_motivo_compra_citada_importada_mas_fora_da_conta(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("5"), unidade="UN", descricao_original="ALGO SEM PESO")])
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("5"), descricao_original="ALGO SEM PESO")],
                     refs=[compra.chave_acesso])
    _rodar(s, caso)
    motivo = _contagem(s, dev.itens_criados[0]).motivo
    assert "importada, mas fora da conta" in motivo and "sem conversão para KG" in motivo
    assert "não importada" not in motivo


def test_motivo_compra_citada_de_outro_fornecedor(db_session_factory):
    s = db_session_factory()
    caso = _caso(s)
    compra = _compra(s, caso, [dict(quantidade=Decimal("100"))], emitente=OUTRO_FORNECEDOR)
    dev = _devolucao(s, caso, [dict(quantidade=Decimal("10"))], refs=[compra.chave_acesso], emitente=FORNECEDOR)
    _rodar(s, caso)
    motivo = _contagem(s, dev.itens_criados[0]).motivo
    assert f"compra citada é de outro fornecedor (CNPJ {OUTRO_FORNECEDOR})" in motivo


# ------------------------------------------------ 12. complementar/ajuste (finNFe 2/3)


@pytest.mark.parametrize("fin_nfe", [2, 3])
def test_nota_complementar_ou_ajuste_conta_mas_alerta(db_session_factory, fin_nfe):
    s = db_session_factory()
    caso = _caso(s)
    nota = _nota(s, caso, [dict(quantidade=Decimal("10"))], TipoNota.ENTRADA, 1, fin_nfe, FORNECEDOR, CLIENTE,
                 datetime(2021, 8, 1), "9")
    normal = _compra(s, caso, [dict(quantidade=Decimal("10"))], numero="8")
    _rodar(s, caso)

    c = _contagem(s, nota.itens_criados[0])
    assert c.situacao == "entrou" and c.quantidade_convertida == Decimal(10)  # continua contando
    assert (
        f"nota complementar/ajuste (finNFe {fin_nfe}): conferir se a quantidade não repete a da nota original"
        in _alertas(c)
    )
    assert not any("complementar" in a for a in _alertas(_contagem(s, normal.itens_criados[0])))
