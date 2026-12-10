"""
Preenche, nas notas já importadas, os campos de auditoria da contagem que o
parser passou a extrair (tpNF, finNFe, natOp, modFrete, transporte, refNFe e,
por item, cEAN/cEANTrib/uTrib/qTrib), relendo o XML guardado em
Nota.arquivo_origem.

Só mexe nos campos novos: não recria nota nem itens (itens são casados por
numero_item) e é idempotente -- rodar de novo reescreve os mesmos valores e
não duplica referências. Notas cujo arquivo sumiu do disco (ou ficou fora do
diretório de uploads) ou cujo XML não parseia são listadas no final e ficam
sem os campos novos.

Também relê, de EventoNFe.arquivo_origem (mesma validação de caminho), os
eventos 410300 já gravados com chave_referenciadora="" e preenche a chave.
Se já existe outra linha idêntica (mesmo caso, chave, tipo, sequência, cStat e
protocolo) com a chave preenchida, o script NÃO atualiza nem apaga nada: só
reporta a linha antiga como duplicada (o mais seguro; apagar é decisão
humana, e a linha com chave vazia é ignorada pelo motor).

Preenche também eventos_nfe.chave_documento (chCTe/chMDFe do detEvento) dos
eventos de transporte/entrega (610600/610601, 610610/610611, 610614/610615,
110130/110131, 610130/610131) gravados antes da coluna existir: é a chave que
pareia o cancelamento com a vinculação do mesmo documento.

Aplica os cancelamentos retroativos: eventos 110112 (cancelamento por
substituição) já gravados como aplicados sem efeito passam a cancelar a nota
(`app.workers.tasks.aplicar_cancelamentos_retroativos`, idempotente).

Ao final, enfileira o recálculo da contagem (recalcular_contagem_caso) de cada
caso tocado, a menos que --sem-recalcular.

Uso:
    docker compose exec api python -m app.scripts.reprocessar_campos_auditoria
    docker compose exec api python -m app.scripts.reprocessar_campos_auditoria --cliente-caso-id 3
    docker compose exec api python -m app.scripts.reprocessar_campos_auditoria --sem-recalcular
"""

import argparse
import logging
from typing import Callable

from app.contagem.eventos import TIPOS_ANULACAO, TIPOS_EVIDENCIA
from app.core.database import SessionLocal
from app.models.models import EventoNFe, ItemNota, Nota, NotaReferencia
from app.parsers.evento_parser import (
    TIPO_NFE_REFERENCIADA,
    EventoParseError,
    parse_evento_xml,
)
from app.parsers.nfe_parser import NFeParseError, parse_nfe_xml

logger = logging.getLogger(__name__)

_TAMANHO_LOTE_COMMIT = 200


def _preencher_chave_dos_eventos(db, cliente_caso_id: int | None, caminho_seguro) -> dict:
    """Preenche chave_referenciadora dos 410300 gravados com "". Devolve
    {"atualizados": int, "duplicados": [(evento_id, chave, protocolo)],
    "problemas": [(evento_id, chave, motivo)], "casos": set[int]}."""
    consulta = db.query(EventoNFe.id).filter(
        EventoNFe.tipo_evento == TIPO_NFE_REFERENCIADA, EventoNFe.chave_referenciadora == ""
    )
    if cliente_caso_id is not None:
        consulta = consulta.filter(EventoNFe.cliente_caso_id == cliente_caso_id)
    resultado = {"atualizados": 0, "duplicados": [], "problemas": [], "casos": set()}
    for (evento_id,) in consulta.order_by(EventoNFe.id).all():
        evento = db.get(EventoNFe, evento_id)
        caminho = caminho_seguro(evento.arquivo_origem)
        if caminho is None:
            resultado["problemas"].append(
                (evento.id, evento.chave_acesso, "arquivo ausente ou fora do diretório de uploads")
            )
            continue
        try:
            dto = parse_evento_xml(caminho)
        except EventoParseError as erro:
            resultado["problemas"].append((evento.id, evento.chave_acesso, f"XML não parseia: {erro}"))
            continue
        if dto.chave_acesso != evento.chave_acesso or dto.tipo_evento != evento.tipo_evento:
            resultado["problemas"].append((evento.id, evento.chave_acesso, "evento do XML diferente do gravado"))
            continue
        if not dto.chave_referenciadora:
            resultado["problemas"].append(
                (evento.id, evento.chave_acesso, "chave referenciadora não encontrada no XML")
            )
            continue
        identico = (
            db.query(EventoNFe.id)
            .filter(
                EventoNFe.id != evento.id,
                EventoNFe.cliente_caso_id == evento.cliente_caso_id,
                EventoNFe.chave_acesso == evento.chave_acesso,
                EventoNFe.tipo_evento == evento.tipo_evento,
                EventoNFe.numero_sequencia == evento.numero_sequencia,
                EventoNFe.cstat == evento.cstat,
                EventoNFe.protocolo == evento.protocolo,
                EventoNFe.chave_referenciadora == dto.chave_referenciadora,
            )
            .first()
        )
        if identico is not None:
            logger.warning(
                "Evento 410300 id %s duplica o id %s (chave referenciadora %s); não atualizado",
                evento.id, identico[0], dto.chave_referenciadora,
            )
            resultado["duplicados"].append((evento.id, evento.chave_acesso, evento.protocolo))
            continue
        evento.chave_referenciadora = dto.chave_referenciadora
        resultado["atualizados"] += 1
        resultado["casos"].add(evento.cliente_caso_id)
    return resultado


def _preencher_chave_documento_dos_eventos(db, cliente_caso_id: int | None, caminho_seguro) -> dict:
    """Preenche chave_documento (chCTe/chMDFe) dos eventos de transporte/entrega
    gravados com NULL. Evento cujo XML não traz a chave continua NULL (o
    pareamento cai na contagem). Devolve {"atualizados": int, "problemas":
    [(evento_id, chave, motivo)], "casos": set[int]}."""
    consulta = db.query(EventoNFe.id).filter(
        EventoNFe.tipo_evento.in_(sorted(TIPOS_EVIDENCIA | TIPOS_ANULACAO)),
        EventoNFe.chave_documento.is_(None),
    )
    if cliente_caso_id is not None:
        consulta = consulta.filter(EventoNFe.cliente_caso_id == cliente_caso_id)
    resultado = {"atualizados": 0, "problemas": [], "casos": set()}
    for (evento_id,) in consulta.order_by(EventoNFe.id).all():
        evento = db.get(EventoNFe, evento_id)
        caminho = caminho_seguro(evento.arquivo_origem)
        if caminho is None:
            resultado["problemas"].append(
                (evento.id, evento.chave_acesso, "arquivo ausente ou fora do diretório de uploads")
            )
            continue
        try:
            dto = parse_evento_xml(caminho)
        except EventoParseError as erro:
            resultado["problemas"].append((evento.id, evento.chave_acesso, f"XML não parseia: {erro}"))
            continue
        if dto.chave_acesso != evento.chave_acesso or dto.tipo_evento != evento.tipo_evento:
            resultado["problemas"].append((evento.id, evento.chave_acesso, "evento do XML diferente do gravado"))
            continue
        if not dto.chave_documento:
            continue  # o XML não traz chCTe/chMDFe: fica NULL
        evento.chave_documento = dto.chave_documento
        resultado["atualizados"] += 1
        resultado["casos"].add(evento.cliente_caso_id)
    return resultado


def reprocessar_campos_auditoria(
    cliente_caso_id: int | None = None,
    recalcular: bool = True,
    ao_progredir: Callable[[], None] | None = None,
) -> dict:
    """
    Devolve {"processadas": int, "problemas": [(nota_id, chave, motivo), ...],
    "eventos_atualizados": int, "eventos_duplicados": [...],
    "eventos_problemas": [...], "eventos_documento_atualizados": int,
    "eventos_documento_problemas": [...], "cancelamentos_retroativos": int,
    "casos_recalculados": [caso_id, ...]}.

    `ao_progredir`, se dado, é chamado ANTES de cada commit (de lote e das
    fases de eventos e cancelamentos), como a trava de normalização confere a
    posse antes de gravar. Usado para renovar a trava do reprocessamento
    automático; se levantar, a varredura para sem gravar.
    """
    # Import tardio: routes_notas puxa o FastAPI inteiro e o módulo de upload
    # (que cria UPLOAD_DIR); o script só precisa da função de validação de
    # caminho, a mesma usada nos downloads.
    from app.api.routes_notas import _caminho_xml_seguro

    def _progredir() -> None:
        if ao_progredir is not None:
            ao_progredir()

    db = SessionLocal()
    processadas = 0
    problemas: list[tuple[int, str, str]] = []
    casos_tocados: set[int] = set()
    eventos: dict = {"atualizados": 0, "duplicados": [], "problemas": [], "casos": set()}
    documentos: dict = {"atualizados": 0, "problemas": [], "casos": set()}
    canceladas: list[tuple[int, int]] = []
    try:
        consulta = db.query(Nota.id).order_by(Nota.id)
        if cliente_caso_id is not None:
            consulta = consulta.filter(Nota.cliente_caso_id == cliente_caso_id)
        ids = [linha[0] for linha in consulta.all()]

        for nota_id in ids:
            nota = db.get(Nota, nota_id)
            caminho = _caminho_xml_seguro(nota.arquivo_origem)
            if caminho is None:
                problemas.append((nota.id, nota.chave_acesso, "arquivo ausente ou fora do diretório de uploads"))
                continue
            try:
                dto = parse_nfe_xml(caminho)
            except NFeParseError as erro:
                problemas.append((nota.id, nota.chave_acesso, f"XML não parseia: {erro}"))
                continue
            if dto.chave_acesso != nota.chave_acesso:
                problemas.append(
                    (nota.id, nota.chave_acesso, f"chave do XML diferente ({dto.chave_acesso})")
                )
                continue

            nota.tp_nf = dto.tp_nf
            nota.fin_nfe = dto.fin_nfe
            nota.natureza_operacao = dto.natureza_operacao
            nota.modalidade_frete = dto.modalidade_frete
            nota.tem_transporte = dto.tem_transporte

            ja_gravadas = {r.chave_referenciada for r in nota.referencias}
            for chave in dto.chaves_referenciadas:
                if chave not in ja_gravadas:
                    db.add(NotaReferencia(nota_id=nota.id, chave_referenciada=chave))

            itens_por_numero = {
                item.numero_item: item
                for item in db.query(ItemNota).filter(ItemNota.nota_id == nota.id).all()
                if item.numero_item is not None
            }
            for item_dto in dto.itens:
                item = itens_por_numero.get(item_dto.numero_item)
                if item is None:
                    continue
                item.cean = item_dto.cean
                item.cean_trib = item_dto.cean_trib
                item.unidade_trib = item_dto.unidade_trib
                item.quantidade_trib = item_dto.quantidade_trib

            processadas += 1
            casos_tocados.add(nota.cliente_caso_id)
            if processadas % _TAMANHO_LOTE_COMMIT == 0:
                _progredir()  # confere a trava ANTES de gravar o lote
                db.commit()
        eventos = _preencher_chave_dos_eventos(db, cliente_caso_id, _caminho_xml_seguro)
        documentos = _preencher_chave_documento_dos_eventos(db, cliente_caso_id, _caminho_xml_seguro)
        _progredir()
        db.commit()
        # Import tardio (puxa o Celery): 110112 já gravado sem efeito passa a cancelar.
        from app.workers.tasks import aplicar_cancelamentos_retroativos

        _progredir()  # aplicar_cancelamentos_retroativos faz commit
        canceladas = aplicar_cancelamentos_retroativos(db, cliente_caso_id)
    finally:
        db.close()

    casos_tocados |= eventos["casos"] | documentos["casos"] | {caso for _, caso in canceladas}
    enfileirados: list[int] = []
    if recalcular:
        # Import tardio: tasks puxa o Celery e os modelos de IA.
        from app.workers.tasks import recalcular_contagem_caso

        for caso_id in sorted(casos_tocados):
            try:
                recalcular_contagem_caso.delay(caso_id)
                enfileirados.append(caso_id)
            except Exception as exc:  # noqa: BLE001 -- broker fora do ar não desfaz o reprocessamento
                logger.warning("Falha ao enfileirar recálculo do caso %s: %r", caso_id, exc)

    return {
        "processadas": processadas,
        "problemas": problemas,
        "eventos_atualizados": eventos["atualizados"],
        "eventos_duplicados": eventos["duplicados"],
        "eventos_problemas": eventos["problemas"],
        "eventos_documento_atualizados": documentos["atualizados"],
        "eventos_documento_problemas": documentos["problemas"],
        "cancelamentos_retroativos": len(canceladas),
        "casos_recalculados": enfileirados,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cliente-caso-id", type=int, default=None, help="limita a um caso (padrão: todos)")
    parser.add_argument(
        "--sem-recalcular",
        action="store_true",
        help="não enfileira o recálculo da contagem dos casos tocados",
    )
    args = parser.parse_args()

    resultado = reprocessar_campos_auditoria(args.cliente_caso_id, recalcular=not args.sem_recalcular)
    print(f"{resultado['processadas']} nota(s) atualizada(s).")
    if resultado["problemas"]:
        print(f"{len(resultado['problemas'])} nota(s) não puderam ser relidas:")
        for nota_id, chave, motivo in resultado["problemas"]:
            print(f"  nota id {nota_id} ({chave}): {motivo}")
    print(f"{resultado['eventos_atualizados']} evento(s) 410300 com a chave referenciadora preenchida.")
    for evento_id, chave, motivo in resultado["eventos_problemas"]:
        print(f"  evento id {evento_id} ({chave}): {motivo}")
    print(f"{resultado['eventos_documento_atualizados']} evento(s) de transporte/entrega com a chave do documento preenchida.")
    for evento_id, chave, motivo in resultado["eventos_documento_problemas"]:
        print(f"  evento id {evento_id} ({chave}): {motivo}")
    print(f"{resultado['cancelamentos_retroativos']} nota(s) cancelada(s) por evento 110112 já gravado.")
    for evento_id, chave, protocolo in resultado["eventos_duplicados"]:
        print(f"  evento id {evento_id} ({chave}, protocolo {protocolo or '-'}): duplicado de linha já preenchida, não alterado")
    if resultado["casos_recalculados"]:
        print(f"Recálculo da contagem enfileirado para os casos: {resultado['casos_recalculados']}")


if __name__ == "__main__":
    main()
