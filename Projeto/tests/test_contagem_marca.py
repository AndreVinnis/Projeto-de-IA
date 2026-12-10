import pytest

from app.contagem.marca import (
    MINIMO_NOTAS_MARCA_GTIN,
    IndiceGtinMarca,
    decidir_marca,
    marca_na_descricao,
    normalizar_texto,
)


def gtin13(corpo12: str) -> str:
    soma = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(corpo12)))
    return corpo12 + str((10 - soma % 10) % 10)


G_AURORA = gtin13("789100010001")
G_PERDIGAO = gtin13("789151500001")
G_PERDIGAO_OUTRO = gtin13("789151500002")  # mesmo prefixo 7891515..., outro código
G_SADIA = gtin13("789100020002")


def test_normalizar_texto():
    assert normalizar_texto("  Perdigão-C/20kg ") == "PERDIGAO C 20KG"


@pytest.mark.parametrize(
    "descricao,esperada",
    [
        ("LINGUICA DE CARNE SUINA - AURORA - 5KG - CHURRASCO", "Aurora"),
        ("CARRE SUINO SADIA CX C/20 KG", "Sadia"),
        ("LINGUICA PERDIGÃO 5KG", "Perdigão"),
        ("LINGUICA PERDIGAO 5KG", "Perdigão"),
        ("SALSICHA PIF PAF 3KG", "Pif Paf"),
        ("QUEIJO CEU AZUL FATIADO", "Céu Azul"),
        ("PRESUNTO BELLO 1KG", "Bello"),
        ("PRESUNTO CAMBELLO 1KG", None),
        ("FRANGO SADIAS 1KG", None),
        ("LING CALAB PD 5KG", None),  # ambíguo nunca casa aqui
        ("LING SD 5KG", None),
        ("COMBO SADIA E SEARA", None),  # conflito
        ("LINGUI A FRANGO CG CHURRASCO", None),
        # "NOBRE" também é palavra comum: depois de CORTE/CARNE/... não é a marca.
        ("CORTE NOBRE BOVINO", None),
        ("CARNES NOBRES NOBRE PECA", "Nobre"),
        ("PECA NOBRE SUINA", None),
        ("MORTADELA NOBRE", "Nobre"),
        ("NOBRE MORTADELA 3KG", "Nobre"),
        ("LINHA NOBRE FRIOS", None),
    ],
)
def test_marca_na_descricao(descricao, esperada):
    assert marca_na_descricao(descricao) == esperada


def indice_com(*itens, minimo_notas=1):
    """Índice de teste. Os testes antigos usam minimo_notas=1 (uma nota basta);
    os do mínimo de 2 notas usam o padrão do módulo."""
    ind = IndiceGtinMarca(minimo_notas=minimo_notas)
    for gtin, desc, ref in itens:
        ind.adicionar(gtin, desc, ref)
    return ind


def test_marca_escrita_vence_gtin():
    d = decidir_marca("LINGUICA AURORA 5KG", [G_PERDIGAO], indice_com((G_PERDIGAO, "LING PERDIGAO", "NF 1 item 1")))
    assert (d.marca, d.origem) == ("Aurora", "descricao")
    assert d.evidencia == "marca escrita na descrição ('AURORA')"


def test_gtin_deduz_marca():
    ind = indice_com((G_AURORA, "LINGUICA DE FRANGO AURORA 5KG", "NF 123 item 4"))
    d = decidir_marca("FRG IND LINGUICA 5 KG", [G_AURORA], ind)
    assert (d.marca, d.origem) == ("Aurora", "gtin")
    assert G_AURORA in d.evidencia and "NF 123 item 4" in d.evidencia
    assert d.evidencia == f"GTIN {G_AURORA} igual ao de 1 nota de compra que escreve a marca (ex.: NF 123 item 4)"


def test_mesmo_prefixo_nao_herda_marca():
    ind = indice_com((G_PERDIGAO, "LINGUICA PERDIGAO 5KG", "NF 9 item 1"))
    d = decidir_marca("LINGUICA TIPO CALABRESA CX.15KG", [G_PERDIGAO_OUTRO], ind)
    assert (d.marca, d.origem) == (None, "indeterminada")


def test_abreviacao_sem_gtin():
    d = decidir_marca("LING CALAB PD 5KG", [None], IndiceGtinMarca())
    assert d.origem == "indeterminada" and d.marca is None
    assert "'PD'" in d.evidencia


def test_abreviacao_confirmada_pelo_gtin():
    ind = indice_com((G_PERDIGAO, "LINGUICA PERDIGAO 5KG", "NF 9 item 1"))
    d = decidir_marca("LING CALAB PD 5KG", [G_PERDIGAO], ind)
    assert (d.marca, d.origem) == ("Perdigão", "gtin")
    assert "confirmada" in d.evidencia


def test_abreviacao_contradiz_gtin():
    ind = indice_com((G_PERDIGAO, "LINGUICA PERDIGAO 5KG", "NF 9 item 1"))
    d = decidir_marca("LING CALAB SD 5KG", [G_PERDIGAO], ind)
    assert (d.marca, d.origem) == ("Perdigão", "gtin")
    assert "'SD' contradiz o GTIN" in d.evidencia


def test_gtin_conflitante_nao_usado():
    ind = indice_com(
        (G_AURORA, "LINGUICA AURORA", "NF 1 item 1"),
        (G_AURORA, "LINGUICA SEARA", "NF 2 item 1"),
    )
    assert ind.marca_do_gtin(G_AURORA) is None
    d = decidir_marca("LINGUICA 5KG", [G_AURORA], ind)
    assert d.origem == "indeterminada"


def test_indice_ignora_gtin_invalido_e_sem_marca():
    ind = indice_com(
        ("0000000012345", "LINGUICA AURORA", "NF 1 item 1"),
        (G_SADIA, "LINGUICA SEM MARCA", "NF 1 item 2"),
    )
    assert ind.marca_do_gtin("0000000012345") is None
    assert ind.marca_do_gtin(G_SADIA) is None


def test_codigo_interno():
    d = decidir_marca("LINGUICA 5KG", ["0000000012345"], IndiceGtinMarca())
    assert d.origem == "indeterminada"
    assert "'0000000012345' não é GTIN utilizável" in d.evidencia


def test_duas_marcas_na_descricao():
    d = decidir_marca("MIX SADIA SEARA", [G_AURORA], indice_com((G_AURORA, "LING AURORA", "NF 1 item 1")))
    assert (d.marca, d.origem) == (None, "indeterminada")


def test_sem_marca_sem_gtin():
    d = decidir_marca("LINGUI A FRANGO CG CHURRASCO", [None, "SEM GTIN"], IndiceGtinMarca())
    assert (d.marca, d.origem) == (None, "indeterminada")
    assert "sem marca na descrição" in d.evidencia


# ------------------------------------------------ mínimo de notas distintas


def test_minimo_padrao_e_duas_notas():
    assert MINIMO_NOTAS_MARCA_GTIN == 2
    assert IndiceGtinMarca().minimo_notas == 2


def test_uma_nota_nao_basta():
    ind = indice_com((G_AURORA, "LINGUICA AURORA", "NF 1 item 1"), minimo_notas=MINIMO_NOTAS_MARCA_GTIN)
    assert ind.marca_do_gtin(G_AURORA) is None
    assert decidir_marca("FRG 5KG", [G_AURORA], ind).origem == "indeterminada"


def test_dois_itens_da_mesma_nota_nao_bastam():
    ind = IndiceGtinMarca()
    ind.adicionar(G_AURORA, "LINGUICA AURORA 5KG", "NF 1 item 1", chave_nota="A" * 44)
    ind.adicionar(G_AURORA, "LINGUICA AURORA 1KG", "NF 1 item 2", chave_nota="A" * 44)
    assert ind.marca_do_gtin(G_AURORA) is None


def test_duas_notas_distintas_bastam_e_a_evidencia_cita_as_notas():
    ind = IndiceGtinMarca()
    ind.adicionar(G_AURORA, "LINGUICA AURORA 5KG", "NF 1 item 1", chave_nota="A" * 44)
    ind.adicionar(G_AURORA, "LINGUICA AURORA 1KG", "NF 2 item 1", chave_nota="B" * 44)
    ind.adicionar(G_AURORA, "LINGUICA AURORA 2KG", "NF 3 item 1", chave_nota="C" * 44)
    achado = ind.marca_do_gtin(G_AURORA)
    assert (achado.marca, achado.notas) == ("Aurora", 3)
    d = decidir_marca("FRG 5KG", [G_AURORA], ind)
    assert (d.marca, d.origem) == ("Aurora", "gtin")
    assert d.evidencia == (
        f"GTIN {G_AURORA} igual ao de 3 notas de compra que escrevem a marca (ex.: NF 1 item 1; NF 2 item 1)"
    )


def test_duas_compras_com_marcas_diferentes_continuam_anulando():
    ind = IndiceGtinMarca()
    for n, desc in enumerate(["AURORA", "AURORA", "SEARA"]):
        ind.adicionar(G_AURORA, f"LINGUICA {desc}", f"NF {n} item 1", chave_nota=str(n) * 44)
    assert ind.marca_do_gtin(G_AURORA) is None


def test_gtin_14_de_caixa_conta_para_o_mesmo_produto():
    unidade = gtin13("789300001877")  # 7893000018778
    caixa = "2" + unidade[:-1] + "2"  # 27893000018772
    assert unidade == "7893000018778" and caixa == "27893000018772"
    ind = IndiceGtinMarca()
    ind.adicionar(unidade, "CARRE SADIA", "NF 1 item 1", chave_nota="A" * 44)
    ind.adicionar(caixa, "CARRE SADIA CX", "NF 2 item 1", chave_nota="B" * 44)
    assert ind.marca_do_gtin(caixa).marca == "Sadia"
    d = decidir_marca("CARRE SUI CONG IWP PVAR SD", [caixa], ind)
    assert (d.marca, d.origem) == ("Sadia", "gtin")
    assert "abreviação 'SD' confirmada pelo GTIN" in d.evidencia


@pytest.mark.parametrize(
    "descricao,esperada",
    [
        ("MORTADELA NOBRE", "Nobre"),
        ("CORTE NOBRE", None),
        ("CARNES NOBRES", None),
    ],
)
def test_casos_nobre(descricao, esperada):
    assert marca_na_descricao(descricao) == esperada
    assert decidir_marca(descricao, [None], IndiceGtinMarca()).marca == esperada


def test_evidencia_de_gtin_14_de_caixa_diz_equivalente_e_cita_o_gtin_13():
    unidade = gtin13("789300001877")
    caixa = "2" + unidade[:-1] + "2"
    ind = IndiceGtinMarca()
    ind.adicionar(unidade, "CARRE SADIA", "NF 1 item 1", chave_nota="A" * 44)
    ind.adicionar(unidade, "CARRE SADIA", "NF 2 item 1", chave_nota="B" * 44)
    d = decidir_marca("CARRE SUI CONG", [caixa], ind)
    assert d.evidencia == (
        f"GTIN {caixa} (caixa do GTIN-13 {unidade}) equivalente ao de 2 notas de compra que escrevem "
        "a marca (ex.: NF 1 item 1; NF 2 item 1)"
    )
    igual = decidir_marca("CARRE SUI CONG", [unidade], ind)
    assert igual.evidencia.startswith(f"GTIN {unidade} igual ao de 2 notas")
