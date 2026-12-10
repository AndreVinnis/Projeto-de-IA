"""Consulta o consumo da normalização sem alterar o banco.

Uso: python -m app.scripts.medir_normalizacao consumo --cliente-caso-id 3
     [--ultimas 10] [--desde 2026-10-23]
     python -m app.scripts.medir_normalizacao estimar --cliente-caso-id 3
     [--desde 2026-10-23] [--detalhes]
     python -m app.scripts.medir_normalizacao consistencia --cliente-caso-id 3
     [--detalhes]
     python -m app.scripts.medir_normalizacao agente --cliente-caso-id 3

Os quatro subcomandos são só leitura. Estimar e consistencia calculam a marca
em memória com a regra de atribuir_marcas. Decimais saem como string no JSON.
Sem --detalhes, os novos relatórios não expõem descrições, nomes ou motivos.
No estimar, --desde restringe apenas as médias de tokens.

A saída JSON mantém os tipos de token separados. As médias são razões entre
somas, por descrição enviada (incluindo reenvios), em decimal com seis casas.
--desde restringe as médias; --ultimas restringe as execuções do caso antes
do cálculo. Logs anteriores à R2c e sem descrições enviadas ficam fora das
médias. Lacunas sem caso identificável são informadas à parte e não ocupam
o limite de execuções do caso.

descricoes_enviadas_ia soma a cada tentativa: um lote que falha três vezes
conta três vezes as mesmas descrições. Serve para medir custo, não para
contar descrições distintas (para isso, use descricoes_unicas).
--desde compara a data de criado_em, que é gravada em UTC (no Brasil, o que
roda depois das 21h locais cai no dia seguinte).
"""

import argparse
import json
import sys
from datetime import date
from decimal import Decimal, ROUND_HALF_UP

from app.agente.critico import status_dos_ciclos
from app.ai.consumo import ConsumoNormalizacao
from app.core.database import SessionLocal
from app.contagem import triagem, triagem_nucleo as nucleo
from app.models.models import (
    CicloAgente, ItemNota, LogAuditoria, Nota, RegraVocabulario, SituacaoNota,
    StatusRevisao, SugestaoNormalizacao,
)
from app.workers import tasks


CAMPOS_R2C = (
    "descricoes_enviadas_ia", "tentativas_embedding",
    "chamadas_embedding_consulta", "textos_embedding_consulta",
    "chamadas_embedding_documento", "textos_embedding_documento",
)
CAMPOS_TOKENS = (
    "tokens_entrada", "tokens_cache_criacao", "tokens_cache_leitura", "tokens_saida",
)


def medir_consumo(
    cliente_caso_id: int, ultimas: int | None = None, desde: date | None = None,
) -> dict:
    """Lê somente logs da ação, filtra o caso no JSON e encerra com rollback."""
    if cliente_caso_id <= 0 or (ultimas is not None and ultimas <= 0):
        raise ValueError("cliente_caso_id e ultimas devem ser positivos")

    execucoes = []
    lacunas = []
    somas = dict.fromkeys(CAMPOS_TOKENS, 0)
    descricoes_enviadas = 0
    comparaveis = 0
    db = SessionLocal()
    try:
        with db.no_autoflush:
            logs = (
                db.query(LogAuditoria)
                .filter(LogAuditoria.acao == "normalizacao_execucao")
                .order_by(LogAuditoria.criado_em.desc(), LogAuditoria.id.desc())
                .yield_per(500)
            )
            for log in logs:
                identificacao = {
                    "log_id": log.id,
                    "data": log.criado_em.isoformat() if log.criado_em else None,
                }
                try:
                    resumo = json.loads(log.resultado_resumo)
                except (TypeError, ValueError):
                    lacunas.append({
                        **identificacao, "cliente_caso_id": None,
                        "motivos": ["JSON inválido; caso não identificável"],
                    })
                    continue
                if (
                    not isinstance(resumo, dict)
                    or type(resumo.get("cliente_caso_id")) is not int
                ):
                    lacunas.append({
                        **identificacao, "cliente_caso_id": None,
                        "motivos": ["JSON sem cliente_caso_id válido"],
                    })
                    continue
                if resumo["cliente_caso_id"] != cliente_caso_id:
                    continue
                if ultimas is not None and len(execucoes) >= ultimas:
                    continue

                motivos = []
                status = resumo.get("status")
                if status != "ok":
                    motivos.append("status diferente de ok")
                consumo = resumo.get("consumo")
                if not isinstance(consumo, dict):
                    motivos.append("sem consumo" if consumo is None else "consumo inválido")
                    consumo = {}
                contadores = ConsumoNormalizacao().para_dict()
                for campo in contadores:
                    valor = consumo.get(campo, 0)
                    if type(valor) is not int or valor < 0:
                        motivos.append(f"contador inválido: {campo}")
                    else:
                        contadores[campo] = valor
                anterior_r2c = any(campo not in consumo for campo in CAMPOS_R2C)
                if motivos:
                    lacunas.append({
                        **identificacao, "cliente_caso_id": cliente_caso_id,
                        "motivos": motivos,
                    })

                exclusoes = motivos.copy()
                if anterior_r2c:
                    exclusoes.append("anterior à R2c")
                if log.criado_em is None:
                    exclusoes.append("sem data")
                elif desde is not None and log.criado_em.date() < desde:
                    exclusoes.append("anterior a --desde")
                if contadores["descricoes_enviadas_ia"] == 0:
                    exclusoes.append("sem descrições enviadas")
                execucoes.append({
                    **identificacao,
                    "status": status,
                    "descricoes_unicas": resumo.get("descricoes_unicas", 0),
                    "consumo": contadores,
                    "duracao_segundos": resumo.get("duracao_segundos"),
                    "anterior_r2c": anterior_r2c,
                    "exclusoes_das_medias": exclusoes,
                })
                if not exclusoes:
                    comparaveis += 1
                    descricoes_enviadas += contadores["descricoes_enviadas_ia"]
                    for campo in CAMPOS_TOKENS:
                        somas[campo] += contadores[campo]
    finally:
        try:
            db.rollback()
        finally:
            db.close()

    return {
        "cliente_caso_id": cliente_caso_id,
        "ultimas": ultimas,
        "desde": desde.isoformat() if desde else None,
        "execucoes": execucoes,
        "execucoes_comparaveis": comparaveis,
        "descricoes_enviadas_comparaveis": descricoes_enviadas,
        "medias_por_descricao_enviada": {
            campo: format(Decimal(valor) / Decimal(descricoes_enviadas), ".6f")
            if descricoes_enviadas else None
            for campo, valor in somas.items()
        },
        "lacunas": lacunas,
    }


def _razao(a, b):
    return (Decimal(a) / Decimal(b)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP) if b else None


def medir_estimativa(
    cliente_caso_id: int, desde: date | None = None, detalhes: bool = False,
) -> dict:
    """Mede as chaves atuais que seriam inteiramente resolvidas pelo SIM."""
    if cliente_caso_id <= 0:
        raise ValueError("cliente_caso_id deve ser positivo")
    db = SessionLocal()
    try:
        with db.no_autoflush:
            marcas = triagem.marcas_em_memoria(db, cliente_caso_id)
            pendentes = tasks.filtrar_pendentes(
                db.query(ItemNota.id, ItemNota.descricao_original, ItemNota.marca, ItemNota.ncm),
                cliente_caso_id,
            ).order_by(ItemNota.id).all()
            contexto = triagem.carregar_contexto(db, cliente_caso_id, marcas)
            resultados = triagem.classificar(
                (nucleo.ItemTriagem(p.id, p.descricao_original or "", marcas[p.id], p.ncm)
                 for p in pendentes),
                contexto,
            )
            vinculados = (
                db.query(ItemNota.id, ItemNota.marca)
                .join(Nota, Nota.id == ItemNota.nota_id)
                .filter(Nota.cliente_caso_id == cliente_caso_id,
                        Nota.situacao != SituacaoNota.CANCELADA,
                        ItemNota.produto_canonico_id.isnot(None)).all()
            )
    finally:
        try:
            db.rollback()
        finally:
            db.close()

    consumo = medir_consumo(cliente_caso_id, desde=desde)
    classes_por_chave = {}
    itens_por_classe = dict.fromkeys(nucleo.CLASSES, 0)
    itens_por_trava = dict.fromkeys(("1", "2", "4", "5", "6"), 0)
    for pendente in pendentes:
        resultado = resultados[pendente.id]
        chave = tasks._chave_item(pendente.descricao_original, marcas[pendente.id])
        classes_por_chave.setdefault(chave, set()).add(resultado.classe)
        itens_por_classe[resultado.classe] += 1
        if resultado.trava is not None:
            itens_por_trava[str(resultado.trava)] += 1
    u = len(classes_por_chave)
    r = sum(classes == {"SIM"} for classes in classes_por_chave.values())
    r2 = sum(classes <= {"SIM", "TALVEZ_SIM"} for classes in classes_por_chave.values())
    relatorio = {
        "cliente_caso_id": cliente_caso_id,
        "desde": desde.isoformat() if desde else None,
        "versao_nucleo": nucleo.VERSAO_NUCLEO,
        "itens_pendentes": len(pendentes),
        "chaves_pendentes": u,
        "chaves_resolvidas_sim": r,
        "p1_cobertura_chaves": _razao(r, u),
        "chaves_resolvidas_sim_ou_talvez_sim": r2,
        "cobertura_chaves_sim_ou_talvez_sim": _razao(r2, u),
        "itens_por_classe": itens_por_classe,
        "chaves_por_classe": {
            classe: sum(classe in classes for classes in classes_por_chave.values())
            for classe in nucleo.CLASSES
        },
        "itens_por_trava": itens_por_trava,
        "tamanho_lote_ia": tasks.TAMANHO_LOTE_IA,
        "chamadas_estimadas_atual": -(-u // tasks.TAMANHO_LOTE_IA),
        "chamadas_estimadas_com_sim": -(-(u - r) // tasks.TAMANHO_LOTE_IA),
        "itens_marca_gravada_diferente": sum(p.marca != marcas[p.id] for p in pendentes),
        "vinculados_marca_gravada_diferente": sum(p.marca != marcas[p.id] for p in vinculados),
        "execucoes_comparaveis": consumo["execucoes_comparaveis"],
        "tokens_medios_por_descricao_enviada": consumo["medias_por_descricao_enviada"],
    }
    if detalhes:
        relatorio["detalhes"] = [
            {
                "item_id": p.id, "descricao": p.descricao_original or "", "marca": marcas[p.id],
                "ncm": p.ncm, "classe": resultados[p.id].classe,
                "canonico_id": resultados[p.id].canonico_id, "trava": resultados[p.id].trava,
                "itens_historico": resultados[p.id].itens_historico, "motivo": resultados[p.id].motivo,
            }
            for p in pendentes
        ]
    return relatorio


def medir_consistencia(cliente_caso_id: int, detalhes: bool = False) -> dict:
    """Mede concordância do histórico humano, incluindo grupos divergentes."""
    if cliente_caso_id <= 0:
        raise ValueError("cliente_caso_id deve ser positivo")
    db = SessionLocal()
    try:
        with db.no_autoflush:
            marcas = triagem.marcas_em_memoria(db, cliente_caso_id)
            vinculados = (
                db.query(ItemNota.id, ItemNota.descricao_original, ItemNota.ncm,
                         ItemNota.produto_canonico_id)
                .join(Nota, Nota.id == ItemNota.nota_id)
                .filter(Nota.cliente_caso_id == cliente_caso_id,
                        Nota.situacao != SituacaoNota.CANCELADA,
                        ItemNota.produto_canonico_id.isnot(None))
                .order_by(ItemNota.id).all()
            )
            listas = triagem.listas_do_fiscalis()
            grupos = {}
            for item in vinculados:
                descricao, marca = item.descricao_original or "", marcas[item.id]
                if not nucleo.ncm_completo(item.ncm):
                    continue
                chave = nucleo.chave_de_triagem(descricao, marca, *listas)
                if not nucleo.palavras_de_identidade(chave, listas[0]):
                    continue
                grupo = (nucleo.normalizar(descricao), nucleo.normalizar(marca or ""), item.ncm)
                grupos.setdefault(grupo, []).append((item.id, item.produto_canonico_id))
            grupos = {k: itens for k, itens in grupos.items() if len(itens) >= 2}
            sugestoes = (
                db.query(SugestaoNormalizacao.item_nota_id, SugestaoNormalizacao.id,
                         SugestaoNormalizacao.criado_em)
                .join(ItemNota, ItemNota.id == SugestaoNormalizacao.item_nota_id)
                .join(Nota, Nota.id == ItemNota.nota_id)
                .filter(Nota.cliente_caso_id == cliente_caso_id,
                        SugestaoNormalizacao.status == StatusRevisao.CONFIRMADO)
                .order_by(SugestaoNormalizacao.item_nota_id, SugestaoNormalizacao.id).all()
            )
            origens = {}
            for item_id, sugestao_id, criado_em in sugestoes:
                origens.setdefault(item_id, criado_em.date() if criado_em else ("sugestao", sugestao_id))
    finally:
        try:
            db.rollback()
        finally:
            db.close()

    multiplas = {
        k: itens for k, itens in grupos.items()
        if len({origens.get(item_id, ("manual", item_id)) for item_id, _ in itens}) >= 2
    }
    unicos = sum(len({c for _, c in itens}) == 1 for itens in grupos.values())
    multiplas_unicos = sum(len({c for _, c in itens}) == 1 for itens in multiplas.values())
    relatorio = {
        "cliente_caso_id": cliente_caso_id,
        "versao_nucleo": nucleo.VERSAO_NUCLEO,
        "grupos": len(grupos),
        "grupos_canonico_unico": unicos,
        "itens": sum(len(itens) for itens in grupos.values()),
        "p1_consistencia": _razao(unicos, len(grupos)),
        "grupos_multiplas_origens": len(multiplas),
        "grupos_multiplas_origens_canonico_unico": multiplas_unicos,
        "itens_multiplas_origens": sum(len(itens) for itens in multiplas.values()),
        "consistencia_multiplas_origens": _razao(multiplas_unicos, len(multiplas)),
    }
    if detalhes:
        relatorio["detalhes"] = [
            {
                "descricao_norm": dn, "marca_norm": mn, "ncm": ncm,
                "canonicos": sorted({c for _, c in grupos[(dn, mn, ncm)]}),
                "itens": len(grupos[(dn, mn, ncm)]),
            }
            for dn, mn, ncm in sorted(grupos)
            if len({c for _, c in grupos[(dn, mn, ncm)]}) > 1
        ]
    return relatorio


def medir_agente(cliente_caso_id: int) -> list[dict]:
    """Emite métricas sem descrições ou nomes, uma linha para cada ciclo."""
    if cliente_caso_id <= 0:
        raise ValueError("cliente_caso_id deve ser positivo")
    db = SessionLocal()
    try:
        with db.no_autoflush:
            ciclos = (
                db.query(CicloAgente)
                .filter(CicloAgente.cliente_caso_id == cliente_caso_id)
                .order_by(CicloAgente.iniciado_em, CicloAgente.id)
                .all()
            )
            ids = [ciclo.id for ciclo in ciclos]
            revisoes_por_ciclo = {}
            regras_por_ciclo = {}
            if ids:
                revisoes = (
                    db.query(
                        SugestaoNormalizacao.ciclo_id,
                        SugestaoNormalizacao.origem,
                        SugestaoNormalizacao.produto_canonico_sugerido_id,
                        SugestaoNormalizacao.primeira_revisao_canonico_id,
                        SugestaoNormalizacao.canonico_previsto_id,
                    )
                    .join(ItemNota, ItemNota.id == SugestaoNormalizacao.item_nota_id)
                    .join(Nota, Nota.id == ItemNota.nota_id)
                    .filter(
                        Nota.cliente_caso_id == cliente_caso_id,
                        SugestaoNormalizacao.ciclo_id.in_(ids),
                        SugestaoNormalizacao.primeira_revisao_em.isnot(None),
                    )
                    .all()
                )
                for ciclo_id, origem, sugerido, revisado, previsto in revisoes:
                    metricas_ciclo = revisoes_por_ciclo.setdefault(
                        ciclo_id,
                        {
                            origem: {"revisadas": 0, "acertos": 0}
                            for origem in ("ia", "regra")
                        },
                    )
                    if origem in metricas_ciclo:
                        metricas_ciclo[origem]["revisadas"] += 1
                        metricas_ciclo[origem]["acertos"] += sugerido == revisado
                    if previsto is not None:
                        previsao = metricas_ciclo.setdefault(
                            "previsao", {"revisadas": 0, "acertos": 0, "indeterminadas": 0}
                        )
                        # Rejeitar a sugestão da IA não diz qual era o produto
                        # certo: só julga a previsão que apontava o mesmo.
                        if revisado is None and previsto != sugerido:
                            previsao["indeterminadas"] += 1
                        else:
                            previsao["revisadas"] += 1
                            previsao["acertos"] += previsto == revisado

                decisoes_regra = (
                    db.query(RegraVocabulario.status, SugestaoNormalizacao.ciclo_id)
                    .join(
                        SugestaoNormalizacao,
                        SugestaoNormalizacao.id == RegraVocabulario.sugestao_origem_id,
                    )
                    .filter(
                        RegraVocabulario.cliente_caso_id == cliente_caso_id,
                        SugestaoNormalizacao.ciclo_id.in_(ids),
                        RegraVocabulario.status.in_(("ativa", "desativada", "rejeitada")),
                    )
                    .all()
                )
                for status, ciclo_id in decisoes_regra:
                    decisoes = regras_por_ciclo.setdefault(
                        ciclo_id, {"aprovadas": 0, "rejeitadas": 0}
                    )
                    # Só se desativa o que foi ativado: a aprovação continua contando.
                    decisoes["rejeitadas" if status == "rejeitada" else "aprovadas"] += 1
            dados_ciclos = [
                {
                    "id": ciclo.id,
                    "modo": ciclo.modo,
                    "disparo": ciclo.disparo,
                    "status": status,
                    "iniciado_em": ciclo.iniciado_em,
                    "encerrado_em": ciclo.encerrado_em,
                    "chaves_pendentes": ciclo.chaves_pendentes,
                    "resolvidas_sim_exato": ciclo.resolvidas_sim_exato,
                    "resolvidas_vocabulario": ciclo.resolvidas_vocabulario,
                    "chamadas_ia": ciclo.chamadas_ia,
                    "tokens_entrada": ciclo.tokens_entrada,
                    "tokens_saida": ciclo.tokens_saida,
                    "tokens_cache_criacao": ciclo.tokens_cache_criacao,
                    "tokens_cache_leitura": ciclo.tokens_cache_leitura,
                }
                for ciclo, status in zip(ciclos, status_dos_ciclos(cliente_caso_id, ciclos))
            ]
    finally:
        try:
            db.rollback()
        finally:
            db.close()

    linhas = []
    for ciclo in dados_ciclos:
        chaves = ciclo["chaves_pendentes"]
        cobertura = (
            Decimal(ciclo["resolvidas_sim_exato"] + ciclo["resolvidas_vocabulario"])
            / Decimal(chaves)
            if chaves
            else Decimal(0)
        )
        duracao = (
            (ciclo["encerrado_em"] - ciclo["iniciado_em"]).total_seconds()
            if ciclo["encerrado_em"] is not None and ciclo["iniciado_em"] is not None
            else None
        )
        revisoes = revisoes_por_ciclo.get(
            ciclo["id"],
            {"ia": {"revisadas": 0, "acertos": 0},
             "regra": {"revisadas": 0, "acertos": 0}},
        )
        linhas.append(
            {
                "ciclo_id": ciclo["id"],
                "modo": ciclo["modo"],
                "disparo": ciclo["disparo"],
                "status": ciclo["status"],
                "cobertura": format(cobertura, ".4f"),
                "chaves_pendentes": chaves,
                "chamadas_ia": ciclo["chamadas_ia"],
                "tokens_entrada": ciclo["tokens_entrada"],
                "tokens_saida": ciclo["tokens_saida"],
                "tokens_cache_criacao": ciclo["tokens_cache_criacao"],
                "tokens_cache_leitura": ciclo["tokens_cache_leitura"],
                "duracao_segundos": duracao,
                "acerto_por_origem": {
                    origem: revisoes[origem] for origem in ("ia", "regra")
                },
                "acerto_previsao": revisoes.get(
                    "previsao", {"revisadas": 0, "acertos": 0, "indeterminadas": 0}
                ),
                "regras_aprovadas": regras_por_ciclo.get(ciclo["id"], {}).get("aprovadas", 0),
                "regras_rejeitadas": regras_por_ciclo.get(ciclo["id"], {}).get("rejeitadas", 0),
            }
        )
    return linhas


def _positivo(valor: str) -> int:
    try:
        numero = int(valor)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("informe um inteiro positivo") from exc
    if numero <= 0:
        raise argparse.ArgumentTypeError("informe um inteiro positivo")
    return numero


def _data(valor: str) -> date:
    try:
        data = date.fromisoformat(valor)
        if data.isoformat() != valor:
            raise ValueError
        return data
    except ValueError as exc:
        raise argparse.ArgumentTypeError("informe uma data válida em AAAA-MM-DD") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcomandos = parser.add_subparsers(dest="comando", required=True)
    consumo = subcomandos.add_parser("consumo", help="ler consumo por execução")
    consumo.add_argument("--cliente-caso-id", type=_positivo, required=True)
    consumo.add_argument("--ultimas", type=_positivo, help="últimas K execuções do caso")
    consumo.add_argument("--desde", type=_data, help="data mínima inclusiva para as médias, em UTC (AAAA-MM-DD)")
    estimar = subcomandos.add_parser("estimar", help="medir cobertura prospectiva do SIM")
    estimar.add_argument("--cliente-caso-id", type=_positivo, required=True)
    estimar.add_argument("--desde", type=_data, help="data mínima para as médias de tokens (AAAA-MM-DD)")
    estimar.add_argument("--detalhes", action="store_true")
    consistencia = subcomandos.add_parser("consistencia", help="medir consistência do histórico humano")
    consistencia.add_argument("--cliente-caso-id", type=_positivo, required=True)
    consistencia.add_argument("--detalhes", action="store_true")
    agente = subcomandos.add_parser("agente", help="medir ciclos do agente")
    agente.add_argument("--cliente-caso-id", type=_positivo, required=True)
    args = parser.parse_args(argv)
    if args.comando == "consumo":
        relatorio = medir_consumo(args.cliente_caso_id, args.ultimas, args.desde)
    elif args.comando == "estimar":
        relatorio = medir_estimativa(args.cliente_caso_id, args.desde, args.detalhes)
    elif args.comando == "agente":
        for ciclo in medir_agente(args.cliente_caso_id):
            print(json.dumps(ciclo, ensure_ascii=False, separators=(",", ":"), default=str))
        return 0
    else:
        relatorio = medir_consistencia(args.cliente_caso_id, args.detalhes)
    print(json.dumps(relatorio, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
