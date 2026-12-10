"""Códigos estáveis de motivo (app/contagem/motivos.py) e eventos nacionais
(app/contagem/eventos.py)."""

import re
from pathlib import Path

import pytest

from app.contagem import motivos
from app.contagem.eventos import (
    PARES_EVIDENCIA,
    TIPOS_CANCELAMENTO,
    TIPOS_OPERACAO_NEGADA,
    TIPOS_PASSAGEM,
    EventoResumo,
    evento_registrado,
    evidencia_de_transporte,
    evidencias_nao_anuladas,
)
from app.contagem.sentido import classificar_item

PASTA = Path(__file__).resolve().parent.parent / "app" / "contagem"


def test_todo_codigo_declarado_tem_rotulo_e_vice_versa():
    assert motivos.todos_os_codigos() == set(motivos.ROTULOS)
    assert all(rotulo.strip() for rotulo in motivos.ROTULOS.values())


def test_codigos_sao_estaveis_e_cabem_na_coluna():
    for codigo in motivos.ROTULOS:
        assert re.fullmatch(r"[a-z_]+", codigo) and len(codigo) <= 40


def test_codigos_do_plano_existem():
    esperados = {
        "nota_cancelada", "operacao_negada", "unidade_sem_conversao", "campos_trib_ausentes", "utrib_suspeita", "cfop_nao_venda",
        "cfop_sem_categoria", "bonificacao", "transferencia", "remessa", "devolucao_de_cliente",
        "devolucao_sem_refnfe", "devolucao_sem_compra", "devolucao_sem_item", "devolucao_canonico_diferente",
    }
    assert esperados <= set(motivos.ROTULOS)


def test_nenhum_codigo_literal_fora_de_motivos_py():
    """Os módulos usam as constantes de motivos.py: um código escrito à mão
    num `codigo=` ou `_fora(...)` escaparia da cobertura de ROTULOS."""
    for arquivo in PASTA.glob("*.py"):
        if arquivo.name == "motivos.py":
            continue
        texto = arquivo.read_text(encoding="utf-8")
        assert not re.search(r"codigo\s*=\s*[\"']", texto), arquivo.name


@pytest.mark.parametrize(
    "tipo, tp_nf, fin_nfe, cfop, situacao, codigo",
    [
        ("entrada", 1, 1, "5102", "cancelada", "nota_cancelada"),
        ("entrada", 1, 1, "5910", "autorizada", "bonificacao"),
        ("entrada", 1, 1, "5152", "autorizada", "transferencia"),
        ("entrada", 1, 1, "5949", "autorizada", "remessa"),
        ("entrada", 1, 1, "5107", "autorizada", "cfop_sem_categoria"),
        ("entrada", 1, 1, "5202", "autorizada", "cfop_nao_venda"),
        ("entrada", 1, 4, "5202", "autorizada", "devolucao_de_cliente"),
        ("entrada", 0, 1, "1102", "autorizada", "entrada_do_fornecedor_sem_devolucao"),
        ("saida", 0, 1, "1102", "autorizada", "entrada_propria_sem_devolucao"),
        ("saida", 0, 4, "1202", "autorizada", "devolucao_de_cliente"),
        ("saida", 1, 1, "5107", "autorizada", "cfop_sem_categoria"),
        ("saida", 1, 1, "5910", "autorizada", "bonificacao"),
        ("saida", 1, 1, "XXXX", "autorizada", "cfop_sem_categoria"),
        ("saida", 3, 1, "5102", "autorizada", "tpnf_inesperado"),
        ("entrada", None, None, None, "autorizada", "tpnf_ausente"),
        ("estranho", 1, 1, "5102", "autorizada", "tipo_nota_desconhecido"),
    ],
)
def test_sentido_devolve_o_codigo_do_motivo(tipo, tp_nf, fin_nfe, cfop, situacao, codigo):
    c = classificar_item(tipo, tp_nf, fin_nfe, cfop, situacao)
    assert c.codigo == codigo
    assert c.codigo in motivos.ROTULOS


def test_item_que_entra_na_conta_nao_tem_codigo():
    assert classificar_item("entrada", 1, 1, "5102").codigo is None
    assert classificar_item("saida", 1, 1, "5102").codigo is None


# ---------------------------------------------------------------- eventos


def test_conjuntos_nacionais_de_eventos():
    assert TIPOS_PASSAGEM == {"610500", "610510", "610514", "610550", "610552", "610554", "510630"}
    assert PARES_EVIDENCIA == {
        "610600": "610601", "610610": "610611", "610614": "610615", "110130": "110131", "610130": "610131",
    }
    assert TIPOS_CANCELAMENTO == {"110111", "110112"}
    assert TIPOS_OPERACAO_NEGADA == {"210240": "operação não realizada", "210220": "desconhecimento da operação"}


def test_cstat_e_tp_amb_ainda_importaveis_do_worker():
    from app.workers.tasks import CSTAT_EVENTO_REGISTRADO, TP_AMB_PRODUCAO

    assert CSTAT_EVENTO_REGISTRADO == {"135", "136", "155"} and TP_AMB_PRODUCAO == "1"


@pytest.mark.parametrize(
    "cstat, tp_amb, esperado",
    [("135", "1", True), ("136", "1", True), ("155", "1", True), ("135", "2", False), ("573", "1", False),
     ("", "1", False), (None, "1", False), ("135", None, False)],
)
def test_evento_registrado(cstat, tp_amb, esperado):
    assert evento_registrado(cstat, tp_amb) is esperado


def _e(tipo, doc=""):
    return EventoResumo(tipo, protocolo=tipo, chave_documento=doc)


def test_evidencia_sem_anulacao_fica():
    assert evidencias_nao_anuladas([_e("610600", "A")]) == [_e("610600", "A")]


def test_anulacao_do_mesmo_documento_remove_so_aquele():
    restantes = evidencias_nao_anuladas([_e("610600", "A"), _e("610600", "B"), _e("610601", "A")])
    assert restantes == [_e("610600", "B")]


def test_cada_par_anula_so_o_seu_tipo():
    # 610611 (cancela MDF-e) não anula um CT-e 610600
    assert evidencias_nao_anuladas([_e("610600", "A"), _e("610611", "A")]) == [_e("610600", "A")]
    assert evidencias_nao_anuladas([_e("110130", "A"), _e("110131", "A")]) == []


def test_sem_chave_cancelamentos_maiores_ou_iguais_zeram():
    assert evidencias_nao_anuladas([_e("610610"), _e("610611")]) == []
    assert evidencias_nao_anuladas([_e("610610"), _e("610610"), _e("610611")]) != []
    assert evidencias_nao_anuladas([_e("610610"), _e("610611"), _e("610611")]) == []


def test_evidencia_de_transporte_prefere_passagem():
    assert evidencia_de_transporte([_e("610600", "A"), _e("510630")]).tipo == "510630"
    assert evidencia_de_transporte([_e("410300")]) is None
    assert evidencia_de_transporte([]) is None


def test_anulacao_com_chave_sem_evidencia_correspondente_anula_evidencia_sem_chave():
    assert evidencias_nao_anuladas([_e("610600"), _e("610601", "K")]) == []
    assert evidencia_de_transporte([_e("610600"), _e("610601", "K")]) is None


def test_anulacao_com_chave_de_outro_documento_nao_anula_evidencia_com_chave():
    assert evidencias_nao_anuladas([_e("610600", "A"), _e("610601", "K")]) == [_e("610600", "A")]
