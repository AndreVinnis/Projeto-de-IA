"""
Fase 6 (B5): o script que PROPÕE a fusão de canônicos que diferem só pela
embalagem no nome. Função pura testada à parte; o CLI não funde nada.
"""

import csv

import pytest

from app.models.models import ItemNota, Nota, ProdutoCanonico, SituacaoNota, TipoNota
from app.scripts import propor_fusao_canonicos as script
from app.contagem.nome_canonico import limpar_nome_embalagem
from app.scripts.propor_fusao_canonicos import CanonicoResumo, propor_fusoes
from tests.test_normalizacao_por_caso import _criar_caso


@pytest.mark.parametrize(
    "nome, esperado",
    [
        ("Linguiça Calabresa Perdigão 10kg", "Linguiça Calabresa Perdigão"),
        ("Linguiça Calabresa Perdigão CX C/20 KG", "Linguiça Calabresa Perdigão"),
        ("Linguiça Tipo Calabresa Nutribras CX.15KG", "Linguiça Tipo Calabresa Nutribras"),
        ("Carré Suíno Sadia CX 4PCT 18KG", "Carré Suíno Sadia"),
        ("Linguiça de Carne Suína - Aurora - 5 KG - Churrasco", "Linguiça de Carne Suína - Aurora - Churrasco"),
        ("Cerveja Stella 350ml", "Cerveja Stella"),
        ("Leite Italac 12 x 1L", "Leite Italac"),
        ("Arroz Tio João 5,5kg", "Arroz Tio João"),
        ("Presunto Sadia PCT 500 G", "Presunto Sadia"),
        ("Queijo Frico 2 UN", "Queijo Frico"),
        ("Peito de Frango Sadia", "Peito de Frango Sadia"),  # nada a remover
        ("5KG", "5KG"),  # esvaziaria o nome: devolve o original
    ],
)
def test_limpar_nome_embalagem(nome, esperado):
    assert limpar_nome_embalagem(nome) == esperado


def _c(id, nome, marca, itens):
    return CanonicoResumo(id=id, nome=nome, marca=marca, itens_vinculados=itens)


def test_agrupa_por_nome_sem_embalagem_e_marca():
    canonicos = [
        _c(1, "Linguiça Calabresa Perdigão 18kg", "Perdigão", 30),
        _c(2, "LINGUICA CALABRESA PERDIGAO CX C/10", "Perdigão", 5),
        _c(3, "Linguiça Calabresa Perdigão", "Perdigão", 30),  # empate de itens com o 1: menor id
        _c(4, "Linguiça Calabresa Sadia 18kg", "Sadia", 9),  # outra marca: grupo próprio, sozinho
        _c(5, "Linguiça Calabresa 18kg", None, 4),  # sem marca: não mistura com Perdigão
        _c(6, "Presunto de Peru Sadia", "Sadia", 7),  # sozinho
    ]
    linhas = propor_fusoes(canonicos)

    assert {l.id for l in linhas} == {1, 2, 3}
    assert {l.grupo for l in linhas} == {1}
    assert {l.destino_sugerido_id for l in linhas} == {1}
    assert [l.id for l in linhas] == [1, 2, 3]  # destino primeiro, demais por id
    assert {l.nome_sugerido for l in linhas} == {"Linguiça Calabresa Perdigão"}
    assert linhas[1].nome_atual == "LINGUICA CALABRESA PERDIGAO CX C/10"
    assert linhas[0].itens_vinculados == 30 and linhas[0].marca == "Perdigão"


def test_destino_e_o_canonico_com_mais_itens():
    linhas = propor_fusoes([
        _c(10, "Carré Sadia 20kg", "Sadia", 2),
        _c(11, "Carré Sadia CX C/10", "Sadia", 40),
        _c(12, "Carré Sadia", "Sadia", 0),
    ])
    assert {l.destino_sugerido_id for l in linhas} == {11}
    assert [l.id for l in linhas][0] == 11


def test_numera_grupos_na_ordem_do_menor_id_e_ignora_unitarios():
    linhas = propor_fusoes([
        _c(5, "Arroz Tio João 5kg", None, 1),
        _c(1, "Feijão 1kg", None, 1),
        _c(2, "Feijão 2kg", None, 3),
        _c(6, "Arroz Tio João 1kg", None, 8),
        _c(9, "Sal", None, 1),
    ])
    assert [(l.grupo, l.id) for l in linhas] == [(1, 2), (1, 1), (2, 6), (2, 5)]


def test_sem_candidatos_devolve_vazio():
    assert propor_fusoes([]) == []
    assert propor_fusoes([_c(1, "Sal", None, 1)]) == []


def test_main_grava_csv_conta_so_notas_autorizadas_e_nao_funde(db_session_factory, monkeypatch, tmp_path, capsys):
    session = db_session_factory()
    caso = _criar_caso(session, "Cliente Fusão")
    outro = _criar_caso(session, "Outro Caso")
    a = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Calabresa Perdigão 18kg", marca="Perdigão")
    b = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico="Calabresa Perdigão 10kg", marca="Perdigão")
    de_outro_caso = ProdutoCanonico(cliente_caso_id=outro.id, nome_canonico="Calabresa Perdigão 5kg", marca="Perdigão")
    session.add_all([a, b, de_outro_caso])
    session.commit()

    def nota(chave, situacao):
        n = Nota(chave_acesso=chave, tipo=TipoNota.ENTRADA, cliente_caso_id=caso.id, situacao=situacao)
        session.add(n)
        session.commit()
        return n

    boa, cancelada = nota("1" * 44, SituacaoNota.AUTORIZADA), nota("2" * 44, SituacaoNota.CANCELADA)
    session.add_all([
        ItemNota(nota_id=boa.id, descricao_original="x", produto_canonico_id=b.id),
        ItemNota(nota_id=boa.id, descricao_original="y", produto_canonico_id=b.id),
        ItemNota(nota_id=boa.id, descricao_original="z", produto_canonico_id=a.id),
        ItemNota(nota_id=cancelada.id, descricao_original="w", produto_canonico_id=a.id),  # não conta
    ])
    session.commit()
    antes = session.query(ProdutoCanonico).count()
    a_id, b_id = a.id, b.id
    session.close()

    monkeypatch.setattr(script, "SessionLocal", db_session_factory)
    saida = tmp_path / "fusoes.csv"
    assert script.main(["--cliente-caso-id", str(caso.id), "--saida", str(saida)]) == 0

    with open(saida, encoding="utf-8-sig", newline="") as f:
        linhas = list(csv.DictReader(f, delimiter=";"))
    assert saida.read_bytes().startswith(b"\xef\xbb\xbf")
    assert [l["id"] for l in linhas] == [str(b_id), str(a_id)]  # b tem 2 itens, a só 1 (o cancelado não conta)
    assert {l["destino sugerido"] for l in linhas} == {str(b_id)}
    assert {l["nome sugerido"] for l in linhas} == {"Calabresa Perdigão"}
    assert linhas[0]["itens vinculados"] == "2" and linhas[1]["itens vinculados"] == "1"
    assert list(linhas[0]) == script.CABECALHO

    saida_console = capsys.readouterr().out
    assert "Nada foi fundido" in saida_console and "/transferir" in saida_console
    s2 = db_session_factory()
    assert s2.query(ProdutoCanonico).count() == antes  # nada foi fundido


def test_marca_efetiva_agrupa_legado_sem_marca_com_o_novo_da_mesma_marca():
    """Legado 'Linguiça Calabresa Perdigão 18kg' (marca NULL) e o novo
    'Linguiça Calabresa Perdigão' (marca Perdigão) são o mesmo produto."""
    linhas = propor_fusoes([
        _c(1, "Linguiça Calabresa Perdigão 18kg", None, 30),
        _c(2, "Linguiça Calabresa Perdigão", "Perdigão", 4),
        _c(3, "Linguiça Calabresa Sadia 18kg", None, 2),  # marca efetiva Sadia: grupo à parte
        _c(4, "Linguiça Calabresa 18kg", None, 2),  # sem marca em lugar nenhum: à parte
    ])
    assert [l.id for l in linhas] == [1, 2]
    assert {l.destino_sugerido_id for l in linhas} == {1}


def test_csv_neutraliza_formula_nos_textos(tmp_path):
    linhas = propor_fusoes([
        _c(1, "=HYPERLINK(\"http://x\") 10kg", "+cmd", 5),
        _c(2, "=HYPERLINK(\"http://x\") 5kg", "+cmd", 1),
    ])
    saida = tmp_path / "f.csv"
    script.escrever_csv(linhas, str(saida))

    with open(saida, encoding="utf-8-sig", newline="") as f:
        lidas = list(csv.DictReader(f, delimiter=";"))
    assert len(lidas) == 2
    for l in lidas:
        assert l["nome atual"].startswith("'=")
        assert l["nome sugerido"].startswith("'=")
        assert l["marca"] == "'+cmd"


def test_agrupa_quem_difere_so_pela_conservacao_ou_embalagem():
    linhas = propor_fusoes([
        _c(1, "Carré Suíno Sadia", "Sadia", 3),
        _c(2, "Carré Suíno Congelado Sadia", "Sadia", 10),
        _c(3, "CARRE SUI CONG SADIA IWP", "Sadia", 1),
        _c(4, "Carré Suíno Defumado Sadia", "Sadia", 5),
        _c(5, "Bisteca Suína Sadia", "Sadia", 5),
    ])
    fusao = [l for l in linhas if l.tipo == script.TIPO_FUSAO]
    assert [l.id for l in fusao] == [2, 1, 3]
    assert {l.destino_sugerido_id for l in fusao} == {2}
    assert {l.nome_sugerido for l in fusao} == {"Carré Suíno Sadia"}
    assert not [l for l in linhas if l.tipo != script.TIPO_FUSAO]


def test_termo_em_duvida_sai_a_parte_sem_destino():
    linhas = propor_fusoes([
        _c(1, "Carré Suíno Sadia", "Sadia", 3),
        _c(2, "Carré Suíno Congelado Sadia", "Sadia", 10),
        _c(3, "Carré Suíno Fatiado Sadia", "Sadia", 2),
        _c(4, "Peito de Frango Sadia", "Sadia", 1),  # sozinho em qualquer chave
    ])
    assert [(l.grupo, l.id, l.tipo) for l in linhas] == [
        (1, 2, "fusao"), (1, 1, "fusao"),
        (2, 1, "duvida"), (2, 2, "duvida"), (2, 3, "duvida: FATIADO"),
    ]
    duvida = [l for l in linhas if l.grupo == 2]
    assert {l.destino_sugerido_id for l in duvida} == {None}
    assert {l.nome_sugerido for l in duvida} == {""}
