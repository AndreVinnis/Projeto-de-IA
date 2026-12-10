"""
Teste de aceitação da Parte C: reproduz, com XML sintéticos, os casos da
conferência com a contagem externa (Carré Sadia 2.000, Calabresa Perdigão
2.483, Presunto de Peru 830, Churrasco Aurora 3.190, Frango Aurora 4.625) e as
armadilhas que não podem entrar nos totais. Os XML são gerados em tmp_path.

Cliente, fornecedores e CNPJs são fictícios. A "revisão humana" da
normalização é simulada assim: só os itens que NÃO são devolução ao fornecedor
recebem produto canônico (a devolução real costuma vir sem canônico e precisa
casar com a compra por GTIN, cProd ou descrição); Frango e Churrasco Aurora
recebem o canônico pela marca determinística (marca == Aurora e a descrição
diz FRANGO/FRG ou CHURRASCO), nunca por semelhança de texto.
"""

import csv
import io
from datetime import datetime
from decimal import Decimal

import openpyxl

from app.contagem.motor import atribuir_marcas, recalcular_contagem
from app.models.models import (
    ArquivoLote,
    ClienteCaso,
    ContagemItem,
    ItemNota,
    Lote,
    Nota,
    ProdutoCanonico,
    RoleUsuario,
    SituacaoNota,
    StatusCadastro,
    Usuario,
)
from app.scripts.conferir_contagem import conferir
from app.workers.tasks import processar_xml_nfe
from tests.fixtures.auditoria.gerar import (
    ItemXml,
    NotaXml,
    Parte,
    cnpj_valido,
    construir_evento_cancelamento,
    construir_nfe,
    gtin13,
)

D = Decimal

CLIENTE = Parte(cnpj_valido("112223330001"), "DISTRIBUIDORA DE FRIOS ESPERANCA")
NUTRI = Parte(cnpj_valido("220330440001"), "NUTRI MAIS ALIMENTOS LTDA")
BOA_SERRA = Parte(cnpj_valido("330440550001"), "FRIGORIFICO BOA SERRA LTDA")
ATACADO_SUL = Parte(cnpj_valido("440550660001"), "ATACADO SUL FRIOS LTDA")
AURORA = Parte(cnpj_valido("550660770001"), "COOPERATIVA CENTRAL AURORA")
DIST_NORTE = Parte(cnpj_valido("660770880001"), "DISTRIBUIDORA NORTE LTDA")
NUTRIBRAS = Parte(cnpj_valido("770880990001"), "FRIGORIFICO NUTRIBRAS SA")
MERCADO = Parte(cnpj_valido("880990110001"), "MERCADINHO BOM PRECO LTDA")

GTIN_FRANGO = gtin13("789123400010")
GTIN_INTERNO = "0000000012345"  # código interno (zeros à esquerda): nunca é GTIN


def dia(mes, d, ano=2021):
    return datetime(ano, mes, d, 10, 0, 0)


def compra(emit, numero, data, itens, **kw):
    return NotaXml(emitente=emit, destinatario=CLIENTE, data=data, numero=numero, itens=itens, **kw)


def kg(cprod, desc, qtd, preco, cfop="5102", **kw):
    return ItemXml(cprod, desc, cfop, "KG", D(qtd), D(qtd) * D(preco), **kw)


def devolucao(numero, data, refs, itens):
    return NotaXml(
        emitente=NUTRI, destinatario=CLIENTE, data=data, numero=numero, itens=itens,
        tp_nf=0, fin_nfe=4, nat_op="DEVOL VENDA", refs=refs, transporte=True,
    )


def montar_cenario():
    """Lista de (nome, NotaXml) na ordem de importação. A devolução 899289
    vem ANTES da compra 898760 que ela devolve."""
    notas: dict[str, NotaXml] = {}
    ordem: list[str] = []

    def add(nome, nota):
        notas[nome] = nota
        ordem.append(nome)

    # Carré Suíno Sadia: 1000 (50 CX x 20 kg) + 1000 KG = 2000
    add("carre_cx", compra(BOA_SERRA, 866246, dia(8, 2), [ItemXml(
        "CARRE1", "CARRE SUINO SADIA CX C/20 KG", "5102", "CX", D(50), D("13300.50"),
        utrib="CX", qtrib=D(50))]))
    add("carre_kg", compra(BOA_SERRA, 107482, dia(9, 10), [kg("CARRE2", "CARRE SUINO SADIA", 1000, "12.35")]))
    # Fora do período da conferência (2022): dão ao grupo >= 3 preços para a
    # conferência de preço/kg ser real. A segunda tem preço absurdo (alerta).
    add("carre_2022", compra(BOA_SERRA, 120001, dia(2, 10, 2022), [kg("CARRE2", "CARRE SUINO SADIA", 500, "12.90")]))
    add("carre_absurdo", compra(BOA_SERRA, 120002, dia(3, 10, 2022), [kg("CARRE2", "CARRE SUINO SADIA", 100, "90")]))

    # Calabresa Perdigão (Nutri Mais): 9 compras = 3493 kg
    add("c1", compra(NUTRI, 864486, dia(8, 5), [
        ItemXml("CAL18", "LINGUICA CALABRESA PERDIGAO CX 18KG", "5102", "CX", D(30), D("9720.00")),
        kg("PRES1", "PRESUNTO DE PERU SADIA", 300, "32"),
    ]))
    add("c2", compra(NUTRI, 871481, dia(8, 12), [
        ItemXml("CAL10", "LINGUICA CALABRESA PERDIGAO CX 10KG", "5102", "CX", D(20), D("3700.00"))]))
    add("c4_reemissao", compra(NUTRI, 871683, dia(8, 25), [
        kg("CALKG", "LINGUICA CALABRESA PERDIGAO", 200, "20.5")]))
    add("c6", compra(NUTRI, 872100, dia(9, 3), [
        ItemXml("CAL12", "LINGUICA CALABRESA PERDIGAO CX 12KG", "5102", "CX", D(50), D("10800.00"))]))
    add("c7", compra(NUTRI, 872200, dia(9, 20), [kg("CALKG", "LINGUICA CALABRESA PERDIGAO", 513, "18")]))
    add("c8", compra(NUTRI, 880100, dia(10, 4), [kg("CALKG", "LINGUICA CALABRESA PERDIGAO", 450, "18")]))
    add("c9", compra(NUTRI, 880200, dia(10, 18), [kg("CALKG", "LINGUICA CALABRESA PERDIGAO", 450, "18.5")]))

    chaves = {n: construir_nfe(x)[0] for n, x in notas.items()}

    # Devolução 899289 ANTES da compra 898760 (ordem invertida de importação)
    c3 = compra(NUTRI, 898760, dia(11, 5), [
        ItemXml("CAL18", "LINGUICA CALABRESA PERDIGAO CX 18KG", "5102", "CX", D(15), D("4860.00"))])
    chave_c3 = construir_nfe(c3)[0]
    add("d3", devolucao(899289, dia(11, 20), [chave_c3], [
        ItemXml("CAL18", "LINGUICA CALABRESA PERDIGAO CX 18KG", "1202", "CX", D(15), D("4860.00"))]))
    add("c3", c3)
    add("c5_reemissao", compra(NUTRI, 899298, dia(11, 25), [kg("CALKG", "LINGUICA CALABRESA PERDIGAO", 270, "17")]))

    add("d1", devolucao(864709, dia(8, 20), [chaves["c1"]], [
        ItemXml("CAL18", "LINGUICA CALABRESA PERDIGAO CX 18KG", "1202", "CX", D(30), D("9720.00")),
        kg("PRES1", "PRESUNTO DE PERU SADIA", 276, "32", cfop="1202"),
    ]))
    add("d2", devolucao(871682, dia(8, 30), [chaves["c2"]], [
        ItemXml("CAL10", "LINGUICA CALABRESA PERDIGAO CX 10KG", "1202", "CX", D(20), D("3700.00"))]))

    # Presunto de Peru Sadia: 300 (dentro da NF 864486) + 400 + 406 = 1106
    add("p2", compra(ATACADO_SUL, 55001, dia(9, 15), [kg("PRES1", "PRESUNTO DE PERU SADIA", 400, "32.5")]))
    add("p3", compra(ATACADO_SUL, 55002, dia(10, 10), [kg("PRES1", "PRESUNTO DE PERU SADIA", 406, "33")]))
    add("p_sem_peso", compra(ATACADO_SUL, 55003, dia(10, 20), [
        ItemXml("PRES1", "PRESUNTO DE PERU SADIA", "5102", "UN", D(40), D("1200.00"))]))

    # Churrasco Aurora: 1000 + 750 + 500 (uTrib KG) + 940 = 3190
    desc_ch = "LINGUICA DE CARNE SUINA - AURORA - 5KG - CHURRASCO"
    add("h1", compra(AURORA, 70001, dia(8, 9), [ItemXml("CH1", desc_ch, "5102", "UN", D(200), D("14000.00"))]))
    add("h2", compra(AURORA, 70002, dia(9, 9), [ItemXml("CH1", desc_ch, "5102", "PCT", D(150), D("10500.00"))]))
    add("h3", compra(AURORA, 70003, dia(10, 9), [
        ItemXml("CH1", desc_ch, "5102", "UN", D(100), D("7000.00"), utrib="KG", qtrib=D(500))]))
    add("h4", compra(AURORA, 70004, dia(11, 9), [
        ItemXml("CH2", "LINGUICA SUINA CHURRASCO AURORA PCT 5KG", "5102", "PCT", D(188), D("13160.00"))]))

    # Frango Aurora: 9 notas da Aurora (9 x 250) + 1500 + 875 = 4625
    for n in range(9):
        add(f"f_aurora{n}", compra(AURORA, 80001 + n, dia(8 + n // 3, 1 + n), [
            ItemXml("FRG5", "FRG IND LINGUICA 5 KG", "5102", "PCT", D(50), D("3500.00"), cean=GTIN_FRANGO)]))
    add("f10", compra(DIST_NORTE, 90001, dia(10, 12), [
        ItemXml("F5", "LINGUICA DE FRANGO AURORA 5KG", "5102", "UN", D(300), D("21000.00"), cean=GTIN_FRANGO)]))
    add("f11", compra(DIST_NORTE, 90002, dia(11, 12), [
        ItemXml("F5", "LINGUICA DE FRANGO AURORA 5KG", "5102", "UN", D(175), D("12250.00"), cean=GTIN_FRANGO)]))

    # Armadilhas
    add("t_cancelada", compra(DIST_NORTE, 90003, dia(11, 15), [kg("F5", "LINGUICA DE FRANGO AURORA 5KG", 400, "14")]))
    add("t_nutribras", compra(NUTRIBRAS, 3300, dia(3, 12, 2024), [
        ItemXml("NB15", "LINGUICA TIPO CALABRESA CX.15KG", "6101", "CX", D(10), D("2550.00"))], uf="35"))
    add("t_cliente_do_cliente", NotaXml(
        emitente=MERCADO, destinatario=CLIENTE, data=dia(10, 25), numero=4100, tp_nf=1, fin_nfe=4,
        nat_op="DEVOLUCAO DE VENDA", refs=["1" * 44],
        itens=[ItemXml("CAL18", "LINGUICA CALABRESA PERDIGAO CX 18KG", "5202", "CX", D(10), D("3240.00"))]))
    add("t_bonificacao", compra(BOA_SERRA, 51910, dia(10, 5), [
        kg("CARRE2", "CARRE SUINO SADIA", 100, "0", cfop="5910")], nat_op="BONIFICACAO"))

    # Armadilhas de marca (2024, sem conversão para kg: ficam fora da conta)
    add("t_mortadela_nobre", compra(AURORA, 95001, dia(5, 3, 2024), [
        ItemXml("MORT1", "MORTADELA NOBRE FATIADA", "5102", "UN", D(10), D("100.00"))]))
    add("t_pd_sem_gtin", compra(DIST_NORTE, 95002, dia(5, 4, 2024), [
        ItemXml("PD5", "LING CALAB PD 5KG", "5102", "UN", D(10), D("100.00"))]))
    add("t_gtin_interno_com_marca", compra(DIST_NORTE, 95003, dia(5, 5, 2024), [
        ItemXml("X1", "LINGUICA TOSCANA AURORA", "5102", "UN", D(10), D("100.00"), cean=GTIN_INTERNO)]))
    add("t_gtin_interno_sem_marca", compra(DIST_NORTE, 95004, dia(5, 6, 2024), [
        ItemXml("X2", "LINGUICA TOSCANA SEM MARCA", "5102", "UN", D(10), D("100.00"), cean=GTIN_INTERNO)]))
    return notas, ordem


CANONICOS = {
    "carre": ("Carré Suíno Sadia", "Sadia"),
    "calabresa": ("Linguiça Calabresa Perdigão", "Perdigão"),
    "presunto": ("Presunto de Peru Sadia", "Sadia"),
    "churrasco": ("Linguiça de Carne Suína Churrasco Aurora", "Aurora"),
    "frango": ("Linguiça de Frango Aurora", "Aurora"),
    "nutribras": ("Linguiça Calabresa Nutribras", "Nutribras"),
}


def chave_canonico(item) -> str | None:
    """Revisão humana simulada: item -> produto canônico (None = sem canônico).
    Frango e Churrasco Aurora saem da MARCA determinística do item, que já foi
    atribuída pelo motor."""
    descricao = item.descricao_original
    if "TIPO CALABRESA" in descricao:
        return "nutribras"
    if "CALABRESA PERDIGAO" in descricao:
        return "calabresa"
    if "CARRE" in descricao:
        return "carre"
    if "PRESUNTO" in descricao:
        return "presunto"
    if item.marca == "Aurora":
        if "FRANGO" in descricao or "FRG" in descricao:
            return "frango"
        if "CHURRASCO" in descricao:
            return "churrasco"
    return None


def _importar(db_session_factory, tmp_path):
    session = db_session_factory()
    caso = ClienteCaso(nome_cliente=CLIENTE.nome, cnpj_cliente=CLIENTE.cnpj)
    usuario = Usuario(nome="Advogada", email="adv@x.com", hashed_password="x", role=RoleUsuario.COMUM,
                      status_cadastro=StatusCadastro.APROVADO, is_active=True)
    session.add_all([caso, usuario])
    session.commit()
    lote = Lote(id="lote-parte-c", cliente_caso_id=caso.id, cnpj_cliente=CLIENTE.cnpj,
                total_arquivos=0, criado_por_usuario_id=usuario.id)
    session.add(lote)
    session.commit()

    notas, ordem = montar_cenario()
    chaves = {}
    arquivos = []
    for nome in ordem:
        chave, xml = construir_nfe(notas[nome])
        chaves[nome] = chave
        arquivos.append((nome, xml))
    arquivos.append(("evento_cancelamento", construir_evento_cancelamento(
        chaves["t_cancelada"], notas["t_cancelada"].emitente.cnpj, dia(11, 16))))

    for indice, (nome, xml) in enumerate(arquivos):
        caminho = tmp_path / f"{indice:03d}_{nome}.xml"
        caminho.write_text(xml, encoding="utf-8")
        arquivo = ArquivoLote(lote_id=lote.id, nome_arquivo=caminho.name)
        session.add(arquivo)
        session.commit()
        resultado = processar_xml_nfe(str(caminho), CLIENTE.cnpj, caso.id, arquivo.id)
        assert resultado["status"] in ("ok", "evento"), (nome, resultado)

    canonicos = {}
    for chave, (nome, marca) in CANONICOS.items():
        c = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico=nome, marca=marca)
        session.add(c)
        session.flush()
        canonicos[chave] = c
    session.commit()

    # 1ª passada: atribui as marcas (determinísticas). Depois, o canônico só
    # vai para itens que não são devolução ao fornecedor.
    recalcular_contagem(session, caso.id)
    session.commit()
    devolucoes_ids = {
        n.id for n in session.query(Nota).filter(Nota.tp_nf == 0, Nota.fin_nfe == 4).all()
    }
    assert devolucoes_ids
    for item in session.query(ItemNota).all():
        if item.nota_id in devolucoes_ids:
            continue
        chave = chave_canonico(item)
        if chave is not None:
            item.produto_canonico_id = canonicos[chave].id
    session.commit()

    recalcular_contagem(session, caso.id)
    session.commit()
    return session, caso, usuario, chaves, canonicos


def _csv_linhas(conteudo: bytes):
    texto = conteudo.decode("utf-8-sig")
    return list(csv.DictReader(io.StringIO(texto), delimiter=";"))


def _num(texto: str) -> Decimal:
    return Decimal(texto.replace(",", ".")) if texto else Decimal(0)


def test_parte_c_totais_exportacao_armadilhas_e_conferencia(
    db_session_factory, tmp_path, client, logar_usuario
):
    session, caso, usuario, chaves, canonicos = _importar(db_session_factory, tmp_path)
    logar_usuario(usuario)

    # a nota cancelada de fato foi cancelada pelo evento
    assert session.query(Nota).filter_by(chave_acesso=chaves["t_cancelada"]).one().situacao == SituacaoNota.CANCELADA

    # ------------------------------------------------------------ resumo
    periodo = {"cliente_caso_id": caso.id, "data_inicio": "2021-07-15", "data_fim": "2021-12-31"}
    resposta = client.get("/api/contagem/resumo", params=periodo)
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["calculado"] is True

    por_nome = {}
    for p in corpo["produtos"]:
        por_nome.setdefault(p["produto"], {})[p["unidade"]] = p
    assert "Sem produto normalizado" not in por_nome
    assert "Linguiça Calabresa Nutribras" not in por_nome  # 2024, fora do período

    esperado = {
        "Carré Suíno Sadia": (2000, 0, 2000),
        "Linguiça Calabresa Perdigão": (3493, 1010, 2483),
        "Presunto de Peru Sadia": (1106, 276, 830),
        "Linguiça de Carne Suína Churrasco Aurora": (3190, 0, 3190),
        "Linguiça de Frango Aurora": (4625, 0, 4625),
    }
    for nome, (bruto, devolvido, liquido) in esperado.items():
        p = por_nome[nome]["KG"]
        assert (D(p["bruto"]), D(p["devolvido"]), D(p["liquido"])) == (D(bruto), D(devolvido), D(liquido)), nome
        assert [a["ano"] for a in p["por_ano"]] == [2021], nome
        ano = p["por_ano"][0]
        assert (D(ano["bruto"]), D(ano["devolvido"]), D(ano["liquido"])) == (D(bruto), D(devolvido), D(liquido))

    # itens fora de cada produto (armadilhas)
    assert por_nome["Carré Suíno Sadia"]["KG"]["itens_fora"] == 1  # bonificação 5910
    assert por_nome["Linguiça Calabresa Perdigão"]["KG"]["itens_fora"] == 1  # cliente do cliente
    assert por_nome["Linguiça de Frango Aurora"]["KG"]["itens_fora"] == 1  # nota cancelada
    assert por_nome["Presunto de Peru Sadia"][None]["itens_fora"] == 1  # UN sem peso

    # sem período: a Nutribras (2024) aparece SOZINHA, sem tocar na Perdigão
    sem_periodo = client.get("/api/contagem/resumo", params={"cliente_caso_id": caso.id}).json()
    nutribras = next(p for p in sem_periodo["produtos"] if p["produto"] == "Linguiça Calabresa Nutribras")
    assert (D(nutribras["bruto"]), [a["ano"] for a in nutribras["por_ano"]]) == (D(150), [2024])
    perdigao = next(p for p in sem_periodo["produtos"] if p["produto"] == "Linguiça Calabresa Perdigão")
    assert D(perdigao["liquido"]) == D(2483)

    # ------------------------------------------------- exportação por produto
    for chave, (nome, _) in CANONICOS.items():
        if chave == "nutribras":
            continue
        _, (bruto, devolvido, liquido) = nome, esperado[nome]
        filtro = {**periodo, "produto_canonico_id": canonicos[chave].id}

        r_csv = client.get("/api/contagem/itens/exportar", params={**filtro, "formato": "csv"})
        assert r_csv.status_code == 200
        assert r_csv.content.startswith(b"\xef\xbb\xbf")
        linhas = _csv_linhas(r_csv.content)
        entrou = sum((_num(l["Quantidade convertida"]) for l in linhas if l["Situação"] == "entrou"), D(0))
        descontada = sum(
            (_num(l["Quantidade descontada"]) for l in linhas if l["Situação"] == "devolucao_descontada"), D(0)
        )
        assert entrou - descontada == D(liquido), nome
        assert (entrou, descontada) == (D(bruto), D(devolvido)), nome
        if chave == "carre":
            assert all("Preço" not in l["Alertas"] for l in linhas)  # sem alerta de preço
            assert sum(1 for l in linhas if l["Situação"] == "entrou") == 2  # as duas compras do período

        r_xlsx = client.get("/api/contagem/itens/exportar", params={**filtro, "formato": "xlsx"})
        assert r_xlsx.status_code == 200
        planilha = openpyxl.load_workbook(io.BytesIO(r_xlsx.content)).active
        cab = [c.value for c in planilha[1]]
        i_sit, i_qc, i_qd = cab.index("Situação"), cab.index("Quantidade convertida"), cab.index("Quantidade descontada")
        soma = D(0)
        for linha in planilha.iter_rows(min_row=2, values_only=True):
            if linha[i_sit] == "entrou":
                soma += D(str(linha[i_qc]))
            elif linha[i_sit] == "devolucao_descontada":
                soma -= D(str(linha[i_qd]))
        assert soma == D(liquido), nome

    # ------------------------------------------------------------ armadilhas
    todas = _csv_linhas(
        client.get("/api/contagem/itens/exportar", params={"cliente_caso_id": caso.id, "formato": "csv"}).content
    )
    por_chave = {}
    for l in todas:
        por_chave.setdefault(l["Chave de acesso"], []).append(l)

    def linha_da(nome):
        (l,) = por_chave[f'="{chaves[nome]}"']  # chave protegida contra notação científica
        return l

    # conferência de preço real: o grupo do carré tem 4 compras (2 no período);
    # a de preço coerente fora do período não alerta, a de R$ 90/kg alerta
    assert "Preço" not in linha_da("carre_2022")["Alertas"]
    absurdo = linha_da("carre_absurdo")
    assert absurdo["Situação"] == "entrou" and "Preço" in absurdo["Alertas"]  # alerta, mas continua na conta
    assert "Preço" not in linha_da("carre_cx")["Alertas"] and "Preço" not in linha_da("carre_kg")["Alertas"]

    cancelada = linha_da("t_cancelada")
    assert (cancelada["Situação"], cancelada["Motivo"], cancelada["Situação da nota"]) == (
        "fora", "nota cancelada", "cancelada")
    cc = linha_da("t_cliente_do_cliente")
    assert cc["Situação"] == "fora" and "cliente do cliente" in cc["Motivo"]
    assert cc["Produto efetivo"] == "Linguiça Calabresa Perdigão"
    bonificacao = linha_da("t_bonificacao")
    assert bonificacao["Situação"] == "fora" and "bonificação (CFOP 5910)" in bonificacao["Motivo"]
    sem_peso = linha_da("p_sem_peso")
    assert sem_peso["Situação"] == "fora" and sem_peso["Motivo"] == "unidade UN sem conversão para KG"
    nb = linha_da("t_nutribras")
    assert nb["Produto efetivo"] == "Linguiça Calabresa Nutribras" and nb["Situação"] == "entrou"
    assert nb["Marca"] == "Nutribras"

    # devolução 864709: dois itens, cada um ligado à compra 864486
    d1 = por_chave[f'="{chaves["d1"]}"']
    assert {l["Situação"] for l in d1} == {"devolucao_descontada"}
    assert sorted(_num(l["Quantidade descontada"]) for l in d1) == [D(276), D(540)]
    assert all(l["Compra casada (chave)"] == f'="{chaves["c1"]}"' for l in d1)
    assert all(l["Chaves refNFe"] == f'="{chaves["c1"]}"' for l in d1)

    # a mesma contagem pela API paginada
    pagina = client.get("/api/contagem/itens", params={**periodo, "situacao": "fora", "limit": 100}).json()
    assert pagina["calculado"] is True and pagina["total"] == 4
    assert pagina["total"] == len(pagina["itens"])


def test_parte_c_conferencia_com_contagem_externa(db_session_factory, tmp_path):
    session, caso, usuario, chaves, canonicos = _importar(db_session_factory, tmp_path)
    from app.scripts.conferir_contagem import carregar_sistema

    efetiva, detalhes = carregar_sistema(caso.id)
    # inclui a Nutribras (2024), os dois carrés de 2022 (500 + 100) e "LING CALAB PD
    # 5KG" (10 UN x 5 kg = 50, 2024)
    assert sum(efetiva.values()) == D(2000 + 2483 + 830 + 3190 + 4625 + 150 + 500 + 100 + 50)

    # "externo": o mesmo do sistema, mas sem um item, com uma quantidade errada
    # e com um item que o sistema deixou de fora (a nota cancelada)
    itens = sorted(efetiva)
    faltando = itens[0]
    errado = itens[1]
    cancelado = (chaves["t_cancelada"], 1)
    externo = tmp_path / "externo.csv"
    with open(externo, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["chave", "nItem", "quantidade"])
        for item in itens:
            if item == faltando:
                continue
            quantidade = efetiva[item] + (D(5) if item == errado else D(0))
            w.writerow([f'="{item[0]}"', item[1], str(quantidade).replace(".", ",")])
        w.writerow([cancelado[0], cancelado[1], "400,000"])

    resultado = conferir(caso.id, externo)
    assert [(d["chave"], d["numero_item"]) for d in resultado.so_sistema] == [faltando]
    assert [(d["chave"], d["numero_item"]) for d in resultado.so_externo] == [cancelado]
    assert resultado.so_externo[0]["situacao_sistema"] == "fora"
    assert resultado.so_externo[0]["motivo_sistema"] == "nota cancelada"
    (diferente,) = resultado.diferentes
    assert (diferente["chave"], diferente["numero_item"]) == errado
    assert diferente["diferenca"] == D(-5)


def test_parte_c_marcas_deterministicas(db_session_factory, tmp_path):
    """Fase 4 (B3): a marca de cada item vem de regra determinística, nunca do
    emitente nem de semelhança de texto."""
    session, caso, usuario, chaves, canonicos = _importar(db_session_factory, tmp_path)
    itens = session.query(ItemNota).all()

    # os 9 "FRG IND LINGUICA 5 KG" não escrevem a marca; o GTIN completo é o
    # mesmo de "LINGUICA DE FRANGO AURORA 5KG" (compra da NF 90001, a primeira)
    frango = [i for i in itens if i.descricao_original == "FRG IND LINGUICA 5 KG"]
    assert len(frango) == 9
    for i in frango:
        assert (i.marca, i.marca_origem) == ("Aurora", "gtin"), i.id
        assert f"NF 90001 item 1 (chave {chaves['f10']})" in i.marca_evidencia
        assert GTIN_FRANGO in i.marca_evidencia

    # a Nutribras (CX.15KG) não escreve marca e não tem GTIN: indeterminada,
    # e nunca Perdigão (o canônico simulado tem marca Nutribras, o item não)
    (nutribras,) = [i for i in itens if i.descricao_original == "LINGUICA TIPO CALABRESA CX.15KG"]
    assert (nutribras.marca, nutribras.marca_origem) == (None, "indeterminada")

    # a marca está escrita na descrição, entre hifens
    (churrasco,) = [i for i in itens if i.descricao_original == "LINGUICA DE CARNE SUINA - AURORA - 5KG - CHURRASCO"
                    and i.nota_id == session.query(Nota).filter_by(chave_acesso=chaves["h1"]).one().id]
    assert (churrasco.marca, churrasco.marca_origem) == ("Aurora", "descricao")

    # a nota cancelada não alimentou o índice, mas o próprio item tem a marca escrita
    cancelada = session.query(Nota).filter_by(chave_acesso=chaves["t_cancelada"]).one()
    (item_cancelado,) = session.query(ItemNota).filter_by(nota_id=cancelada.id).all()
    assert (item_cancelado.marca, item_cancelado.marca_origem) == ("Aurora", "descricao")

    # armadilhas: a Aurora vende outras marcas (o emitente não decide)
    (mortadela,) = [i for i in itens if i.descricao_original == "MORTADELA NOBRE FATIADA"]
    assert (mortadela.marca, mortadela.marca_origem) == ("Nobre", "descricao")
    # "PD" sem GTIN nunca vira Perdigão
    (pd,) = [i for i in itens if i.descricao_original == "LING CALAB PD 5KG"]
    assert (pd.marca, pd.marca_origem) == (None, "indeterminada")
    # cEAN interno (zeros à esquerda) não é GTIN: não ensina a marca ao outro item
    (com_marca,) = [i for i in itens if i.descricao_original == "LINGUICA TOSCANA AURORA"]
    (sem_marca,) = [i for i in itens if i.descricao_original == "LINGUICA TOSCANA SEM MARCA"]
    assert com_marca.cean == GTIN_INTERNO and sem_marca.cean == GTIN_INTERNO
    assert (com_marca.marca, com_marca.marca_origem) == ("Aurora", "descricao")
    assert (sem_marca.marca, sem_marca.marca_origem) == (None, "indeterminada")

    # idempotente
    assert atribuir_marcas(session, caso.id)["alterados"] == 0


def test_parte_c_devolucao_sem_canonico_conta_no_produto_da_compra(db_session_factory, tmp_path):
    """Achado 2: a devolução real vem sem canônico; ela desconta no produto da
    compra e nada cai em "Sem produto normalizado"."""
    session, caso, usuario, chaves, canonicos = _importar(db_session_factory, tmp_path)
    devolvidos = (
        session.query(ItemNota)
        .join(Nota, Nota.id == ItemNota.nota_id)
        .filter(Nota.tp_nf == 0, Nota.fin_nfe == 4)
        .all()
    )
    assert len(devolvidos) == 4 and all(i.produto_canonico_id is None for i in devolvidos)


# ---------------------------------------------------------------------------
# Caso de aceitação: Carré Suíno Sadia de 2021 a 2024 (retorno do escritório).
# Só os TOTAIS vêm do escritório; os valores por nota são do fixture.
#
#   2021  bruto  2.000,00
#   2022  bruto 20.560,00 (inclui caixas "CX C/ 20 KG" multiplicadas pela regra 3)
#   2023  bruto 29.420,00, devolvido 4.000,00 (BRF NF 5394664), líquido 25.420,00
#   2024  bruto 55.540,30 (32.540,30 kg de "CARRE SUI CONG IWP PVAR SD" com o
#         GTIN-14 de caixa 27893000018772, marca Sadia vinda pelo GTIN)
#   total bruto 107.520,30, devolvido 4.000,00, líquido 103.520,30
#
# A devolução BRF 5394664 é modelada como o motor trata devolução de compra:
# emitida pelo FORNECEDOR (BRF), tpNF 0, finNFe 4, CFOP 2202, nota de entrada
# do cliente, com refNFe da compra 5391347. É exatamente o que o escritório
# descreve (tpNF 0, finNFe 4, CFOP 2202), sem divergência.
# ---------------------------------------------------------------------------

BRF = Parte(cnpj_valido("123450000001"), "BRF SA")
OUTRO_ATACADO = Parte(cnpj_valido("123460000001"), "ATACADO DO PORCO LTDA")
SUPERMERCADO = Parte(cnpj_valido("123470000001"), "SUPERMERCADO BOM DIA LTDA")

GTIN_CAIXA_SADIA = "27893000018772"  # GTIN-14 de caixa, indicador 2
GTIN_CAIXA_SADIA_B = "17893000018775"  # outra caixa, indicador 1
GTIN_UNIDADE_SADIA = "7893000018778"
GTIN_SEARA_IND9 = "97894904279794"  # indicador 9: não deriva, só casa exato

DESC_SADIA = "CARRE SUINO SADIA"
DESC_SD = "CARRE SUI CONG IWP PVAR SD"


def montar_cenario_sadia():
    """Lista de (nome, NotaXml) na ordem de importação."""
    notas: dict[str, NotaXml] = {}
    ordem: list[str] = []

    def add(nome, nota):
        notas[nome] = nota
        ordem.append(nome)

    # 2021: 2.000
    add("s2021", compra(BRF, 810001, dia(5, 10, 2021), [kg("C1", DESC_SADIA, 2000, "12.40", cfop="6102")]))

    # 2022: 8.000 (400 CX x 20) + 6.000 (300 CX x 20, uTrib KG suspeita) + 6.560 = 20.560
    add("s2022_cx", compra(BRF, 820001, dia(3, 14, 2022), [ItemXml(
        "C1", "CARRE SUINO SADIA CX C/ 20 KG", "6102", "CX", D(400), D("99200.00"), utrib="CX", qtrib=D(400))]))
    add("s2022_cx_utrib_kg", compra(BRF, 820002, dia(6, 20, 2022), [ItemXml(
        "C1", "CARRE SUINO SADIA CX C/ 20 KG", "6102", "CX", D(300), D("74400.00"), utrib="KG", qtrib=D(300))]))
    add("s2022_kg", compra(BRF, 820003, dia(9, 1, 2022), [kg("C1", DESC_SADIA, 6560, "12.50", cfop="6102")]))

    # 2023: 10.000 (NF 5391347) + 19.420 = 29.420; devolução de 4.000 da primeira
    compra_5391347 = compra(BRF, 5391347, dia(10, 26, 2023), [kg("C1", DESC_SADIA, 10000, "12.60", cfop="6102")])
    chave_5391347 = construir_nfe(compra_5391347)[0]
    add("s2023_outra_a", compra(BRF, 830001, dia(2, 7, 2023), [kg("C1", DESC_SADIA, 9420, "12.30", cfop="6102")]))
    add("s2023_outra_b", compra(OUTRO_ATACADO, 830002, dia(7, 18, 2023), [kg("C1", DESC_SADIA, 10000, "12.55")]))
    add("s2023_devolucao", NotaXml(
        emitente=BRF, destinatario=CLIENTE, data=dia(10, 28, 2023), numero=5394664, tp_nf=0, fin_nfe=4,
        nat_op="DEVOLUCAO DE VENDA", refs=[chave_5391347], transporte=True,
        itens=[kg("C1", DESC_SADIA, 4000, "12.60", cfop="2202")]))
    add("s2023_compra_devolvida", compra_5391347)  # chega DEPOIS da devolução

    # 2024: duas compras escrevem SADIA com GTINs de caixa diferentes (mesmo produto)
    add("s2024_a", compra(BRF, 840001, dia(1, 15, 2024), [
        kg("C2", DESC_SADIA, 12000, "12.70", cfop="6102", cean=GTIN_CAIXA_SADIA_B)]))
    add("s2024_b", compra(BRF, 840002, dia(2, 15, 2024), [
        kg("C3", DESC_SADIA, 11000, "12.80", cfop="6102", cean=GTIN_UNIDADE_SADIA)]))
    # 32.540,30 kg sem a marca escrita: só o GTIN-14 de caixa 27893000018772 diz que é Sadia
    for n, quantidade in enumerate(["8000", "7000", "6540.30", "6000", "5000"]):
        add(f"s2024_sd{n}", compra(BRF, 5400000 + n, dia(3 + n, 10, 2024), [
            kg("C4", DESC_SD, quantidade, "12.60", cfop="6102", cean=GTIN_CAIXA_SADIA)]))

    # Fora do Sadia: carré da Seara (GTIN indicador 9) e devolução de cliente de 1,21 kg
    add("seara_a", compra(OUTRO_ATACADO, 850001, dia(4, 2, 2024), [
        kg("S1", "CARRE SUINO SEARA", 3000, "11.90", cean=GTIN_SEARA_IND9)]))
    add("seara_b", compra(OUTRO_ATACADO, 850002, dia(4, 9, 2024), [
        kg("S1", "CARRE SUINO SEARA", 2000, "11.95", cean=GTIN_SEARA_IND9)]))
    add("seara_sem_marca", compra(OUTRO_ATACADO, 850003, dia(4, 16, 2024), [
        kg("S1", "CARRE SUINO", 1500, "11.90", cean=GTIN_SEARA_IND9)]))
    add("devolucao_de_cliente", NotaXml(
        emitente=SUPERMERCADO, destinatario=CLIENTE, data=dia(8, 3, 2024), numero=9100, tp_nf=1, fin_nfe=4,
        nat_op="DEVOLUCAO DE VENDA", refs=["1" * 44],
        itens=[ItemXml("C4", DESC_SD, "5202", "KG", D("1.21"), D("15.25"), cean=GTIN_CAIXA_SADIA)]))
    return notas, ordem


def _canonico_sadia(item) -> str | None:
    """Revisão humana simulada: o carré vai para o canônico da MARCA
    determinística do item (Sadia ou Seara), nunca por semelhança de texto."""
    if "CARRE" not in item.descricao_original:
        return None
    return {"Sadia": "sadia", "Seara": "seara"}.get(item.marca)


def _importar_sadia(db_session_factory, tmp_path):
    session = db_session_factory()
    caso = ClienteCaso(nome_cliente=CLIENTE.nome, cnpj_cliente=CLIENTE.cnpj)
    usuario = Usuario(nome="Advogada", email="adv@x.com", hashed_password="x", role=RoleUsuario.COMUM,
                      status_cadastro=StatusCadastro.APROVADO, is_active=True)
    session.add_all([caso, usuario])
    session.commit()
    lote = Lote(id="lote-sadia", cliente_caso_id=caso.id, cnpj_cliente=CLIENTE.cnpj, total_arquivos=0,
                criado_por_usuario_id=usuario.id)
    session.add(lote)
    session.commit()

    notas, ordem = montar_cenario_sadia()
    chaves = {}
    for indice, nome in enumerate(ordem):
        chave, xml = construir_nfe(notas[nome])
        chaves[nome] = chave
        caminho = tmp_path / f"{indice:03d}_{nome}.xml"
        caminho.write_text(xml, encoding="utf-8")
        arquivo = ArquivoLote(lote_id=lote.id, nome_arquivo=caminho.name)
        session.add(arquivo)
        session.commit()
        resultado = processar_xml_nfe(str(caminho), CLIENTE.cnpj, caso.id, arquivo.id)
        assert resultado["status"] == "ok", (nome, resultado)

    canonicos = {}
    for chave, (nome, marca) in {"sadia": ("Carré Suíno Sadia", "Sadia"), "seara": ("Carré Suíno Seara", "Seara")}.items():
        c = ProdutoCanonico(cliente_caso_id=caso.id, nome_canonico=nome, marca=marca)
        session.add(c)
        session.flush()
        canonicos[chave] = c
    session.commit()

    recalcular_contagem(session, caso.id)  # 1ª passada: atribui as marcas
    session.commit()
    devolucoes_ids = {n.id for n in session.query(Nota).filter(Nota.tp_nf == 0, Nota.fin_nfe == 4).all()}
    assert len(devolucoes_ids) == 1
    for item in session.query(ItemNota).all():
        if item.nota_id in devolucoes_ids:
            continue  # a devolução real vem sem canônico e herda o da compra
        chave = _canonico_sadia(item)
        if chave is not None:
            item.produto_canonico_id = canonicos[chave].id
    session.commit()
    recalcular_contagem(session, caso.id)
    session.commit()
    return session, caso, usuario, chaves, canonicos


def test_carre_sadia_de_2021_a_2024_reproduz_os_totais_do_escritorio(
    db_session_factory, tmp_path, client, logar_usuario
):
    session, caso, usuario, chaves, canonicos = _importar_sadia(db_session_factory, tmp_path)
    logar_usuario(usuario)

    resposta = client.get("/api/contagem/resumo", params={"cliente_caso_id": caso.id})
    assert resposta.status_code == 200
    por_nome = {}
    for p in resposta.json()["produtos"]:
        por_nome.setdefault(p["produto"], {})[p["unidade"]] = p
    assert "Sem produto normalizado" not in por_nome  # nada ficou sem canônico
    assert set(por_nome["Carré Suíno Sadia"]) == {"KG"}  # tudo convertido para kg

    sadia = por_nome["Carré Suíno Sadia"]["KG"]
    assert (D(sadia["bruto"]), D(sadia["devolvido"]), D(sadia["liquido"])) == (
        D("107520.30"), D("4000"), D("103520.30"))
    por_ano = {a["ano"]: (D(a["bruto"]), D(a["devolvido"]), D(a["liquido"])) for a in sadia["por_ano"]}
    assert por_ano == {
        2021: (D("2000.00"), D(0), D("2000.00")),
        2022: (D("20560.00"), D(0), D("20560.00")),
        2023: (D("29420.00"), D("4000.00"), D("25420.00")),
        2024: (D("55540.30"), D(0), D("55540.30")),
    }
    # o 1,21 kg devolvido por cliente é o único item fora do Sadia
    assert sadia["itens_fora"] == 1

    # o carré da Seara (GTIN de indicador 9) fica em outro canônico
    seara = por_nome["Carré Suíno Seara"]["KG"]
    assert D(seara["bruto"]) == D(3000 + 2000 + 1500)


def test_carre_sadia_2022_caixas_multiplicadas_pela_regra_3(db_session_factory, tmp_path):
    session, caso, usuario, chaves, canonicos = _importar_sadia(db_session_factory, tmp_path)
    for nome, esperado in (("s2022_cx", D(8000)), ("s2022_cx_utrib_kg", D(6000))):
        nota = session.query(Nota).filter_by(chave_acesso=chaves[nome]).one()
        (item,) = session.query(ItemNota).filter_by(nota_id=nota.id).all()
        c = session.get(ContagemItem, item.id)
        assert (c.situacao, c.quantidade_convertida, c.fator, c.papel) == ("entrou", esperado, D(20), "compra"), nome
        assert "peso da caixa na descrição" in c.fator_descricao


def test_carre_sadia_2023_devolucao_brf_desfaz_4000_kg_da_compra_5391347(db_session_factory, tmp_path):
    session, caso, usuario, chaves, canonicos = _importar_sadia(db_session_factory, tmp_path)
    nota_dev = session.query(Nota).filter_by(chave_acesso=chaves["s2023_devolucao"]).one()
    assert (nota_dev.numero, nota_dev.tp_nf, nota_dev.fin_nfe) == ("5394664", 0, 4)
    (item_dev,) = session.query(ItemNota).filter_by(nota_id=nota_dev.id).all()
    assert item_dev.cfop == "2202"
    c = session.get(ContagemItem, item_dev.id)
    assert (c.situacao, c.papel, c.quantidade_descontada) == ("devolucao_descontada", "devolucao_ao_fornecedor", D(4000))
    assert c.produto_canonico_id == canonicos["sadia"].id  # herdou o canônico da compra
    nota_compra = session.query(Nota).filter_by(chave_acesso=chaves["s2023_compra_devolvida"]).one()
    assert nota_compra.numero == "5391347"
    (item_compra,) = session.query(ItemNota).filter_by(nota_id=nota_compra.id).all()
    assert c.item_compra_id == item_compra.id
    assert nota_dev.emitente_cnpj == nota_compra.emitente_cnpj  # mesmo CNPJ do fornecedor


def test_carre_sadia_2024_marca_vem_do_gtin_de_caixa(db_session_factory, tmp_path):
    session, caso, usuario, chaves, canonicos = _importar_sadia(db_session_factory, tmp_path)
    total = D(0)
    for n in range(5):
        nota = session.query(Nota).filter_by(chave_acesso=chaves[f"s2024_sd{n}"]).one()
        (item,) = session.query(ItemNota).filter_by(nota_id=nota.id).all()
        assert (item.marca, item.marca_origem) == ("Sadia", "gtin")
        assert "GTIN 27893000018772 (caixa do GTIN-13 7893000018778) equivalente ao de 2 notas de compra que escrevem a marca" in item.marca_evidencia
        assert "abreviação 'SD' confirmada pelo GTIN" in item.marca_evidencia
        assert item.produto_canonico_id == canonicos["sadia"].id
        total += session.get(ContagemItem, item.id).quantidade_convertida
    assert total == D("32540.30")


def test_carre_fora_do_sadia_gtin_de_indicador_9_e_devolucao_de_cliente(db_session_factory, tmp_path):
    session, caso, usuario, chaves, canonicos = _importar_sadia(db_session_factory, tmp_path)

    # o GTIN de indicador 9 tem dígito verificador válido e casa só exato: o
    # "CARRE SUINO" sem marca vira Seara (as duas compras que a escrevem), não Sadia
    (sem_marca,) = [
        i for i in session.query(ItemNota).all() if i.descricao_original == "CARRE SUINO"
    ]
    assert sem_marca.cean == GTIN_SEARA_IND9
    assert (sem_marca.marca, sem_marca.marca_origem) == ("Seara", "gtin")
    assert sem_marca.produto_canonico_id == canonicos["seara"].id

    nota = session.query(Nota).filter_by(chave_acesso=chaves["devolucao_de_cliente"]).one()
    (item,) = session.query(ItemNota).filter_by(nota_id=nota.id).all()
    c = session.get(ContagemItem, item.id)
    assert (c.situacao, c.papel, c.motivo_codigo) == ("fora", "fora", "devolucao_de_cliente")
    assert c.quantidade_convertida == D("1.21")  # convertido, mas fora da conta
    assert "cliente do cliente" in c.motivo
