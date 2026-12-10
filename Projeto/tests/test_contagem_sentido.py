import pytest

from app.contagem.sentido import classificar_item


def _c(tipo, tp, fin, cfop, situacao="autorizada"):
    return classificar_item(tipo, tp, fin, cfop, situacao)


def test_cancelada_fica_fora_em_qualquer_sentido():
    for tipo in ("entrada", "saida"):
        r = _c(tipo, 1, 1, "5102", situacao="cancelada")
        assert (r.papel, r.motivo) == ("fora", "nota cancelada")


def test_entrada_compra_normal():
    r = _c("entrada", 1, 1, "5102")
    assert r.papel == "compra" and r.motivo is None and not r.derivado_do_cfop


def test_entrada_devolucao_emitida_pelo_fornecedor():
    r = _c("entrada", 0, 4, "1202")
    assert r.papel == "devolucao_ao_fornecedor"


def test_entrada_devolucao_de_cliente_do_cliente_fica_fora():
    r = _c("entrada", 1, 4, "5202")
    assert r.papel == "fora"
    assert r.motivo == "devolução de cliente do cliente: desfaz uma venda, não uma compra"


@pytest.mark.parametrize(
    "cfop, trecho",
    [
        ("5910", "bonificação (CFOP 5910), não é compra"),
        ("5152", "transferência (CFOP 5152), não é compra"),
        ("5915", "remessa (CFOP 5915), não é compra"),
        ("5107", "CFOP 5107 que não é venda"),
    ],
)
def test_entrada_tp1_cfop_que_nao_e_venda_fica_fora(cfop, trecho):
    r = _c("entrada", 1, 1, cfop)
    assert r.papel == "fora" and trecho in r.motivo


def test_entrada_tp0_sem_finalidade_de_devolucao_fica_fora():
    r = _c("entrada", 0, 1, "1102")
    assert r.papel == "fora"
    assert r.motivo == "nota de entrada emitida pelo fornecedor sem finalidade de devolução"


def test_saida_devolucao_emitida_pelo_cliente():
    assert _c("saida", 1, 4, "5202").papel == "devolucao_ao_fornecedor"


def test_saida_devolucao_de_venda_nao_conta_nas_compras():
    r = _c("saida", 0, 4, "1202")
    assert r.papel == "devolucao_de_venda"


def test_saida_venda_e_saida_que_nao_e_venda():
    assert _c("saida", 1, 1, "5102").papel == "venda"
    r = _c("saida", 1, 1, "5910")
    assert r.papel == "fora" and "bonificação" in r.motivo and "não é venda" in r.motivo


def test_derivacao_pelo_cfop_quando_campos_nulos():
    compra = _c("entrada", None, None, "5102")
    assert compra.papel == "compra" and compra.derivado_do_cfop

    devolucao = _c("entrada", None, None, "1202")
    assert devolucao.papel == "devolucao_ao_fornecedor" and devolucao.derivado_do_cfop

    cliente_do_cliente = _c("entrada", None, None, "5202")
    assert cliente_do_cliente.papel == "fora" and cliente_do_cliente.derivado_do_cfop

    venda = _c("saida", None, None, "6102")
    assert venda.papel == "venda" and venda.derivado_do_cfop


def test_derivacao_parcial_so_fin_nfe():
    r = _c("entrada", 0, None, "1202")
    assert r.papel == "devolucao_ao_fornecedor" and r.derivado_do_cfop


def test_sem_cfop_e_sem_tpnf_fica_fora():
    r = _c("entrada", None, None, None)
    assert r.papel == "fora" and "tpNF ausente" in r.motivo


def test_campos_presentes_nao_marcam_derivado():
    assert not _c("entrada", 1, 1, "5102").derivado_do_cfop
