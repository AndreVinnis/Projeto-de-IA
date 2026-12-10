"""Contexto por caso e marca em memória, com dados inteiramente sintéticos."""

from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy import event

from app.contagem import triagem, triagem_nucleo as nucleo
from app.models.models import (
    ClienteCaso, ItemNota, Nota, ProdutoCanonico, SituacaoNota, StatusRevisao,
    SugestaoNormalizacao, TipoNota,
)


DESCRICAO_CARRE = "CARRE SUI CONG SADIA IWP"


def _adicionar(db, objeto):
    db.add(objeto)
    db.flush()
    return objeto


def _base(db):
    a = _adicionar(db, ClienteCaso(nome_cliente="Caso sintético A"))
    b = _adicionar(db, ClienteCaso(nome_cliente="Caso sintético B"))
    dados = {"a": a, "b": b}
    for nome, caso, digito, situacao in (
        ("na", a, "1", SituacaoNota.AUTORIZADA),
        ("nac", a, "2", SituacaoNota.CANCELADA),
        ("nb", b, "3", SituacaoNota.AUTORIZADA),
    ):
        dados[nome] = _adicionar(db, Nota(
            cliente_caso_id=caso.id, chave_acesso=digito * 44,
            tipo=TipoNota.ENTRADA, situacao=situacao,
        ))
    return dados


def _canonico(db, caso, nome, marca):
    return _adicionar(db, ProdutoCanonico(
        cliente_caso_id=caso.id, nome_canonico=nome, marca=marca,
    ))


def _item(db, nota, descricao, ncm="02031900", marca=None, canonico=None):
    return _adicionar(db, ItemNota(
        nota_id=nota.id, descricao_original=descricao, ncm=ncm, marca=marca,
        produto_canonico_id=canonico.id if canonico else None,
        cfop="1102", unidade="KG", quantidade=Decimal("1"),
    ))


def _sugestao(db, item, canonico, status, **campos):
    return _adicionar(db, SugestaoNormalizacao(
        item_nota_id=item.id, produto_canonico_sugerido_id=canonico.id,
        confianca=Decimal("0.9000"), status=status, **campos,
    ))


def _cenario_estimativa(fabrica):
    with fabrica() as db:
        d = _base(db)
        d["c1"] = _canonico(db, d["a"], "Carré Suíno Sadia", "Sadia")
        d["c2"] = _canonico(db, d["a"], "Linguiça Toscana Perdigão", "Perdigão")
        d["c4"] = _canonico(db, d["a"], "Picanha Bovina Friboi", "Friboi")
        d["cb"] = _canonico(db, d["b"], "Picanha Bovina Friboi", "Friboi")
        linhas = (
            ("i1", "na", DESCRICAO_CARRE, "02031900", "Sadia", "c1"),
            ("i2", "na", DESCRICAO_CARRE, "02031900", "Sadia", "c1"),
            ("i3", "na", "LINGUICA TOSCANA PERDIGAO 5KG", "16010000", None, "c2"),
            ("p1", "na", DESCRICAO_CARRE, "02031900", None, None),
            ("p2", "na", DESCRICAO_CARRE, "02031900", "Sadia", None),
            ("p3", "na", "CARRE SUINO SADIA 18KG", "02031900", None, None),
            ("p4", "na", "LINGUICA TOSCANA PERDIGAO 5KG", "16010000", None, None),
            ("p5", "na", "LINGUICA TOSCANA PERDIGAO 5KG", None, None, None),
            ("p6", "na", "SADIA", "02031900", None, None),
            ("p7", "na", "PICANHA BOVINA FRIBOI", "02013000", "Friboi", None),
            ("p8", "na", "PRESUNTO COZIDO SADIA", "16010000", None, None),
            ("i4", "nac", "PICANHA BOVINA FRIBOI", "02013000", "Friboi", "c4"),
            ("p9", "nac", "PRESUNTO COZIDO SADIA", "16010000", None, None),
            ("ib", "nb", "PICANHA BOVINA FRIBOI", "02013000", "Friboi", "cb"),
        )
        for nome, nota, descricao, ncm, marca, canonico in linhas:
            d[nome] = _item(db, d[nota], descricao, ncm, marca, d.get(canonico))
        _sugestao(db, d["p8"], d["c1"], StatusRevisao.PENDENTE)
        db.commit()
    return d


def _triar(item, marcas, contexto):
    return nucleo.triar(nucleo.ItemTriagem(
        item.id, item.descricao_original, marcas[item.id], item.ncm,
    ), contexto)


def test_contexto_isola_caso_canceladas_e_simula_marca(db_session_factory):
    d = _cenario_estimativa(db_session_factory)
    with db_session_factory() as db:
        cb = _canonico(db, d["b"], "Carré Suíno Sadia", "Sadia")
        for _ in range(5):
            _item(db, d["nb"], DESCRICAO_CARRE, marca="Sadia", canonico=cb)
        db.commit()
        marcas = triagem.marcas_em_memoria(db, d["a"].id)
        contexto = triagem.carregar_contexto(db, d["a"].id, marcas)
        assert tuple(c.id for c in contexto.canonicos) == (d["c1"].id, d["c2"].id)
        sim = _triar(d["p1"], marcas, contexto)
        assert (sim.classe, sim.canonico_id, sim.itens_historico) == ("SIM", d["c1"].id, 2)
        assert _triar(d["p7"], marcas, contexto).classe == "NAO"
        assert _triar(d["p4"], marcas, contexto).classe == "SIM"
        gravado = triagem.carregar_contexto(db, d["a"].id)
        talvez = _triar(d["p4"], marcas, gravado)
        assert (talvez.classe, talvez.canonico_id) == ("TALVEZ_SIM", d["c2"].id)


@pytest.mark.parametrize("status,nota,vinculo,veta", [
    (StatusRevisao.REJEITADO, "na", None, True),
    (StatusRevisao.REJEITADO, "nac", None, True),
    (StatusRevisao.CONFIRMADO, "na", "outro", True),
    (StatusRevisao.CONFIRMADO, "na", None, True),
    (StatusRevisao.CONFIRMADO, "na", "mesmo", False),
    (StatusRevisao.REJEITADO, "nb", None, False),
])
def test_recusas_e_correcoes_inclusive_canceladas(db_session_factory, status, nota, vinculo, veta):
    with db_session_factory() as db:
        d = _base(db)
        c1 = _canonico(db, d["a"], "Carré Suíno Sadia", "Sadia")
        c2 = _canonico(db, d["a"], "Carré Especial Sadia", "Sadia")
        _item(db, d["na"], DESCRICAO_CARRE, marca="Sadia", canonico=c1)
        pendente = _item(db, d["na"], DESCRICAO_CARRE)
        r = _item(db, d[nota], DESCRICAO_CARRE, ncm="02032900",
                  canonico={"mesmo": c1, "outro": c2}.get(vinculo))
        _sugestao(db, r, c1, status)
        db.commit()
        marcas = triagem.marcas_em_memoria(db, d["a"].id)
        contexto = triagem.carregar_contexto(db, d["a"].id, marcas)
        resultado = _triar(pendente, marcas, contexto)
        assert resultado.canonico_id == c1.id
        assert (resultado.classe, resultado.trava) == (("TALVEZ_NAO", 6) if veta else ("SIM", None))
        assert ((DESCRICAO_CARRE, "SADIA", c1.id) in contexto.recusas) is veta


@pytest.mark.parametrize("apagado", [False, True])
def test_vinculo_invalido_nao_carrega_canonico_por_id(db_session_factory, apagado):
    with db_session_factory() as db:
        d = _base(db)
        c = _canonico(db, d["a" if apagado else "b"], "Paleta Suína Sadia", "Sadia")
        item = _item(db, d["na"], "PALETA SUINA SADIA", "02032900", "Sadia", c)
        canonico_id = c.id
        if apagado:
            # DELETE direto preserva o vínculo inválido no SQLite sem FK.
            db.query(ProdutoCanonico).filter_by(id=canonico_id).delete(synchronize_session=False)
        db.commit()
        contexto = triagem.carregar_contexto(db, d["a"].id)
        resultado = _triar(item, {item.id: "Sadia"}, contexto)
        assert (resultado.classe, resultado.trava, resultado.canonico_id, resultado.motivo) == (
            "TALVEZ_NAO", 5, canonico_id, "canônico inexistente no caso",
        )


def test_chave_do_historico_usa_descricao_original(db_session_factory):
    with db_session_factory() as db:
        d = _base(db)
        c = _canonico(db, d["a"], "Carré Suíno Sadia Bandeja Especial", "Sadia")
        _item(db, d["na"], "CARRE SUINO SADIA 5,5KG", marca="Sadia", canonico=c)
        db.commit()
        contexto = triagem.carregar_contexto(db, d["a"].id)
        assert contexto.historico[0].chave == "CARRE SUINO"
        resultado = nucleo.triar(nucleo.ItemTriagem(100, "CARRE SUINO SADIA 18KG", "Sadia", "02031900"), contexto)
        assert (resultado.classe, resultado.canonico_id) == ("TALVEZ_SIM", c.id)


def test_ncm4_filtra_incompletos_e_soma_itens_dos_grupos(db_session_factory):
    with db_session_factory() as db:
        d = _base(db)
        c = _canonico(db, d["a"], "Carré Suíno Sadia", "Sadia")
        for ncm in (None, "00000000", "0203190", "02031900"):
            _item(db, d["na"], DESCRICAO_CARRE, ncm, "Sadia", c)
        db.commit()
        canonico, = triagem.carregar_contexto(db, d["a"].id).canonicos
        assert canonico.ncm4 == frozenset({"0203"})
        assert isinstance(canonico.ncm4, frozenset)
        assert canonico.itens_vinculados == 4
        _item(db, d["na"], DESCRICAO_CARRE, "02031900", "Sadia", c)
        db.commit()
        contexto = triagem.carregar_contexto(db, d["a"].id)
        assert len(contexto.historico) == 4
        assert contexto.canonicos[0].itens_vinculados == 5


def test_historico_so_em_outro_caso_nao_da_candidato(db_session_factory):
    with db_session_factory() as db:
        d = _base(db)
        cb = _canonico(db, d["b"], "Carré Suíno Sadia", "Sadia")
        _item(db, d["nb"], DESCRICAO_CARRE, marca="Sadia", canonico=cb)
        db.commit()
        contexto = triagem.carregar_contexto(db, d["a"].id)
        assert contexto.historico == contexto.canonicos == ()
        assert nucleo.triar(nucleo.ItemTriagem(100, "CARRE SUINO SADIA 18KG", "Sadia", "02031900"), contexto).classe == "NAO"


def test_classificar_recusa_id_repetido():
    contexto = nucleo.ContextoTriagem((), (), frozenset(), *triagem.listas_do_fiscalis())
    item = nucleo.ItemTriagem(1, "FRANGO SADIA", "Sadia", "02071400")
    with pytest.raises(ValueError, match="item repetido"):
        triagem.classificar([item, item], contexto)


def test_mapa_incompleto_falha_explicitamente(db_session_factory):
    d = _cenario_estimativa(db_session_factory)
    with db_session_factory() as db:
        with pytest.raises(KeyError):
            triagem.carregar_contexto(db, d["a"].id, {})


def test_leitura_sem_autoflush_e_sem_mudar_marca(db_session_factory, monkeypatch):
    d = _cenario_estimativa(db_session_factory)
    with db_session_factory() as db:
        antes = db.query(ItemNota.id, ItemNota.marca).order_by(ItemNota.id).all()
    consultas = []
    with db_session_factory() as db:
        db.autoflush = True
        flush = MagicMock(side_effect=AssertionError("flush proibido"))
        commit = MagicMock(side_effect=AssertionError("commit proibido"))
        monkeypatch.setattr(db, "flush", flush)
        monkeypatch.setattr(db, "commit", commit)

        def registrar(conn, cursor, statement, parameters, context, executemany):
            consultas.append(statement)

        engine = db.get_bind()
        event.listen(engine, "before_cursor_execute", registrar)
        try:
            marcas = triagem.marcas_em_memoria(db, d["a"].id)
            contexto = triagem.carregar_contexto(db, d["a"].id, marcas)
            p = d["p1"]
            resultado = triagem.classificar([
                nucleo.ItemTriagem(p.id, p.descricao_original, marcas[p.id], p.ncm),
            ], contexto)
            assert resultado[p.id].classe == "SIM"
            assert not db.new and not db.dirty and not db.deleted
        finally:
            event.remove(engine, "before_cursor_execute", registrar)
            db.rollback()
        flush.assert_not_called()
        commit.assert_not_called()
    assert consultas and all(sql.lstrip().upper().startswith("SELECT") for sql in consultas)
    with db_session_factory() as db:
        assert db.query(ItemNota.id, ItemNota.marca).order_by(ItemNota.id).all() == antes
