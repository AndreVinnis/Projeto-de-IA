"""Busca e agrupamento por descrição original, com dados exclusivamente sintéticos."""

from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from app.api.routes_contagem import ROTULO_SEM_CODIGO, SEM_CODIGO
from app.contagem import motivos
from app.models.models import (
    ClienteCaso, ContagemItem, ItemNota, Nota, ProdutoCanonico, SituacaoNota,
    StatusRevisao, SugestaoNormalizacao, TipoNota,
)
from tests.test_routes_produtos_canonicos import _criar_usuario


@pytest.fixture
def descricoes(db_session_factory, logar_usuario):
    with db_session_factory() as s:
        usuario = _criar_usuario(s)
        caso = ClienteCaso(nome_cliente="Caso A", cnpj_cliente="12345678000199")
        outro = ClienteCaso(nome_cliente="Caso B", cnpj_cliente="12345678000280")
        s.add_all([caso, outro])
        s.flush()
        a, b, externo = [ProdutoCanonico(cliente_caso_id=c.id, nome_canonico=nome)
                         for c, nome in ((caso, "PRODUTO X"), (caso, "PRODUTO Y"), (outro, "PRODUTO EXTERNO"))]
        s.add_all([a, b, externo])
        s.flush()
        notas = [Nota(chave_acesso=f"{i:044d}", cliente_caso_id=c.id, tipo=tipo,
                      data_emissao=datetime(2026, 1, i), situacao=situacao)
                 for i, c, tipo, situacao in [
                     (1, caso, TipoNota.ENTRADA, SituacaoNota.AUTORIZADA),
                     (2, caso, TipoNota.SAIDA, SituacaoNota.CANCELADA),
                     (3, outro, TipoNota.ENTRADA, SituacaoNota.AUTORIZADA),
                 ]]
        s.add_all(notas)
        s.flush()
        def item(nota, descricao="PRODUTO X CX", marca=None, canonico=a):
            valor = ItemNota(nota_id=nota.id, descricao_original=descricao, marca=marca,
                             produto_canonico_id=canonico.id if canonico else None)
            s.add(valor)
            s.flush()
            return valor
        principais = [item(notas[0]), item(notas[0]), item(notas[1]), item(notas[1]), item(notas[0])]
        item(notas[0], marca="Marca A")
        item(notas[0], canonico=b)
        item(notas[0], "PRODUTO Y", canonico=None)
        item(notas[0], "PRODUTO 50% X", canonico=None)
        item(notas[0], "PRODUTO_X", canonico=None)
        item(notas[0], "PRODUTO 50A X", canonico=None)
        item(notas[0], "PRODUTO / X", canonico=None)
        item(notas[2], canonico=externo)
        # Mesmo canônico e descrição, mas outro caso: nunca entra na soma.
        item(notas[2], canonico=a)
        for valor, situacao, codigo in zip(principais, ["entrou", "fora", "fora", "fora"],
                                           [None, "unidade_sem_conversao", "campos_trib_ausentes", None]):
            s.add(ContagemItem(item_nota_id=valor.id, cliente_caso_id=caso.id,
                              produto_canonico_id=a.id, situacao=situacao, motivo_codigo=codigo))
        # Duas sugestões pendentes para o mesmo item contam uma vez só.
        for valor, status in [(principais[0], StatusRevisao.PENDENTE),
                              (principais[0], StatusRevisao.PENDENTE),
                              (principais[1], StatusRevisao.CONFIRMADO)]:
            s.add(SugestaoNormalizacao(item_nota_id=valor.id, produto_canonico_sugerido_id=a.id,
                                      confianca=Decimal("0.9"), status=status))
        s.commit()
        logar_usuario(usuario)
        return SimpleNamespace(caso=caso.id, a=a.id, b=b.id, externo=externo.id,
                               principais=[i.id for i in principais])


def _listar(client, dados, **params):
    return client.get("/api/produtos/descricoes", params={"cliente_caso_id": dados.caso, **params})


def test_agrupa_por_tupla_completa_sem_multiplicar_itens(client, descricoes):
    r = _listar(client, descricoes)
    assert r.status_code == 200
    corpo = r.json()
    assert corpo["total"] == 8
    grupo = next(g for g in corpo["itens"] if g["descricao_original"] == "PRODUTO X CX"
                 and g["marca"] is None and g["produto_canonico_id"] == descricoes.a)
    assert grupo == {
        "descricao_original": "PRODUTO X CX", "marca": None,
        "produto_canonico_id": descricoes.a, "nome_canonico": "PRODUTO X",
        "itens": 5, "notas": 2,
        "primeira_emissao": "2026-01-01T00:00:00", "ultima_emissao": "2026-01-02T00:00:00",
        "sugestoes_pendentes": 1,
        "contagem": {"entrou": 1, "fora": 3, "sem_calculo": 1, "saiu": 0, "devolucao_descontada": 0},
        "motivo_fora_mais_frequente": {"codigo": "campos_trib_ausentes", "itens": 1,
                                       "rotulo": motivos.ROTULOS["campos_trib_ausentes"]},
    }
    assert len([g for g in corpo["itens"] if g["descricao_original"] == "PRODUTO X CX"]) == 3
    assert all(g["nome_canonico"] is None for g in corpo["itens"] if g["produto_canonico_id"] is None)


def test_motivo_nulo_e_desconhecido_e_demais_situacoes(client, descricoes, db_session_factory):
    with db_session_factory() as s:
        for item_id in descricoes.principais[1:4]:
            s.get(ContagemItem, item_id).motivo_codigo = None
        s.commit()
    params = {"produto_canonico_id": descricoes.a, "tipo": "saida"}
    grupo = _listar(client, descricoes, **params).json()["itens"][0]
    assert grupo["motivo_fora_mais_frequente"] == {"codigo": SEM_CODIGO, "rotulo": ROTULO_SEM_CODIGO, "itens": 2}
    with db_session_factory() as s:
        s.get(ContagemItem, descricoes.principais[1]).motivo_codigo = "codigo_futuro"
        s.get(ContagemItem, descricoes.principais[2]).situacao = "saiu"
        s.get(ContagemItem, descricoes.principais[3]).situacao = "devolucao_descontada"
        s.commit()
    grupo = next(g for g in _listar(client, descricoes, produto_canonico_id=descricoes.a).json()["itens"] if g["marca"] is None)
    assert grupo["contagem"] == {"entrou": 1, "fora": 1, "sem_calculo": 1, "saiu": 1, "devolucao_descontada": 1}
    assert grupo["motivo_fora_mais_frequente"] == {"codigo": "codigo_futuro", "rotulo": "codigo_futuro", "itens": 1}


@pytest.mark.parametrize("busca, descricoes_esperadas", [
    ("  produto   cx  ", {"PRODUTO X CX"}),
    ("X CX", {"PRODUTO X CX"}),
    ("50%", {"PRODUTO 50% X"}),
    ("_", {"PRODUTO_X"}),
    ("/", {"PRODUTO / X"}),
    ("Y CX", set()),
])
def test_busca_tokens_and_e_curingas_literais(client, descricoes, busca, descricoes_esperadas):
    r = _listar(client, descricoes, busca=busca)
    assert r.status_code == 200
    assert {g["descricao_original"] for g in r.json()["itens"]} == descricoes_esperadas


def test_busca_so_espacos_equivale_a_sem_busca(client, descricoes):
    assert _listar(client, descricoes, busca="   ").json() == _listar(client, descricoes).json()


@pytest.mark.parametrize("params, status", [
    ({"busca": "x " * 11}, 422), ({"busca": "x" * 201}, 422),
    ({"limit": 201}, 422), ({"limit": 0}, 422), ({"offset": -1}, 422),
    ({"sem_canonico": True, "produto_canonico_id": 1}, 422),
    ({"tipo": "xyz"}, 400),
])
def test_valida_parametros(client, descricoes, params, status):
    r = _listar(client, descricoes, **params)
    assert r.status_code == status
    if status == 400:
        assert r.json()["detail"] == "Tipo inválido: xyz"


def test_filtros_de_vinculo_tipo_e_isolamento(client, descricoes):
    sem = _listar(client, descricoes, sem_canonico=True).json()["itens"]
    assert len(sem) == 5 and all(g["produto_canonico_id"] is None for g in sem)
    can = _listar(client, descricoes, produto_canonico_id=descricoes.b).json()["itens"]
    assert len(can) == 1 and can[0]["itens"] == 1
    assert _listar(client, descricoes, produto_canonico_id=descricoes.externo).json() == {"itens": [], "total": 0}
    saida = _listar(client, descricoes, tipo="saida").json()["itens"]
    assert len(saida) == 1 and saida[0]["itens"] == 2
    entrada = _listar(client, descricoes, tipo="entrada").json()["itens"]
    assert sum(g["itens"] for g in entrada) == 10
    assert client.get("/api/produtos/descricoes").status_code == 422


def test_paginacao_estavel_e_limite_200(client, descricoes, db_session_factory):
    with db_session_factory() as s:
        nota_id = s.get(ItemNota, descricoes.principais[0]).nota_id
        s.add_all(ItemNota(nota_id=nota_id, descricao_original=f"ITEM SINTETICO {i:03d}") for i in range(205))
        s.commit()
    pagina = _listar(client, descricoes, limit=200).json()
    assert len(pagina["itens"]) == 200 and pagina["total"] == 213
    a = _listar(client, descricoes, limit=2).json()
    b = _listar(client, descricoes, limit=2, offset=2).json()
    quatro = _listar(client, descricoes, limit=4).json()
    assert a["itens"] + b["itens"] == quatro["itens"]
    assert _listar(client, descricoes, limit=2).json() == a
    assert _listar(client, descricoes, offset=999).json() == {"itens": [], "total": 213}


def test_exige_autenticacao(client):
    assert client.get("/api/produtos/descricoes?cliente_caso_id=1").status_code == 401
