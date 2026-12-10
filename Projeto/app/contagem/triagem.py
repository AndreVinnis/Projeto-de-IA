"""Adaptador de leitura do caso para o núcleo portátil de triagem.

Calcula marcas em memória e monta histórico, canônicos e recusas sem alterar
itens. A sessão pertence ao chamador; todas as consultas desativam autoflush.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping

from sqlalchemy import exists

from app.contagem import motor, triagem_nucleo as nucleo
from app.contagem.marca import (
    ALIASES_PALAVRA_COMUM,
    MARCAS_CONHECIDAS,
    PALAVRAS_ANTES_DE_ALIAS_COMUM,
    decidir_marca,
)
from app.contagem.nome_canonico import marca_efetiva
from app.models.models import (
    ItemNota, Nota, ProdutoCanonico, SituacaoNota, StatusRevisao, SugestaoNormalizacao,
)


def listas_do_fiscalis() -> tuple[
    tuple[tuple[str, tuple[str, ...]], ...], frozenset[str], frozenset[str]
]:
    return (
        tuple((nome, tuple(aliases)) for nome, aliases in MARCAS_CONHECIDAS.items()),
        frozenset(ALIASES_PALAVRA_COMUM),
        frozenset(PALAVRAS_ANTES_DE_ALIAS_COMUM),
    )


def marcas_em_memoria(db, cliente_caso_id: int) -> dict[int, str | None]:
    with db.no_autoflush:
        notas_itens = motor._itens_do_caso(db, cliente_caso_id)
        indice = motor._construir_indice_gtin(
            notas_itens, motor.chaves_operacao_negada(db, cliente_caso_id),
        )
        return {
            item.id: decidir_marca(
                item.descricao_original or "", [item.cean, item.cean_trib], indice,
            ).marca
            for item, _nota in notas_itens
        }


def carregar_contexto(
    db, cliente_caso_id: int, marcas_por_item: Mapping[int, str | None] | None = None,
) -> nucleo.ContextoTriagem:
    listas = listas_do_fiscalis()
    # Vínculo que veio da confirmação, sem troca, de uma sugestão de regra não
    # ensina a regra: senão ela reforçaria os próprios acertos e erros.
    confirmou_a_regra = exists().where(
        SugestaoNormalizacao.item_nota_id == ItemNota.id,
        SugestaoNormalizacao.origem == "regra",
        SugestaoNormalizacao.status == StatusRevisao.CONFIRMADO,
        SugestaoNormalizacao.produto_canonico_sugerido_id == ItemNota.produto_canonico_id,
    )
    with db.no_autoflush:
        linhas = (
            db.query(ItemNota.id, ItemNota.descricao_original, ItemNota.marca,
                     ItemNota.ncm, ItemNota.produto_canonico_id)
            .join(Nota, Nota.id == ItemNota.nota_id)
            .filter(Nota.cliente_caso_id == cliente_caso_id,
                    Nota.situacao != SituacaoNota.CANCELADA,
                    ItemNota.produto_canonico_id.isnot(None),
                    ~confirmou_a_regra)
            .order_by(ItemNota.id).all()
        )
        grupos = Counter()
        for item_id, descricao, gravada, ncm, canonico_id in linhas:
            marca = marcas_por_item[item_id] if marcas_por_item is not None else gravada
            grupos[(
                nucleo.normalizar(descricao or ""),
                nucleo.chave_de_triagem(descricao or "", marca, *listas),
                nucleo.normalizar(marca or ""), ncm or "", canonico_id,
            )] += 1
        historico = tuple(nucleo.GrupoHistorico(*k, grupos[k]) for k in sorted(grupos))
        por_canonico = defaultdict(list)
        for grupo in historico:
            por_canonico[grupo.canonico_id].append(grupo)
        linhas_canonicos = (
            db.query(ProdutoCanonico.id, ProdutoCanonico.nome_canonico, ProdutoCanonico.marca)
            .filter(ProdutoCanonico.cliente_caso_id == cliente_caso_id)
            .order_by(ProdutoCanonico.id).all()
        )
        canonicos = []
        for canonico_id, nome, marca in linhas_canonicos:
            grupos_canonico = por_canonico.get(canonico_id, ())
            itens = sum(g.itens for g in grupos_canonico)
            if itens < 1:
                continue
            canonicos.append(nucleo.CanonicoTriagem(
                canonico_id, nome, marca_efetiva(nome, marca),
                frozenset(g.ncm[:4] for g in grupos_canonico if nucleo.ncm_completo(g.ncm)),
                itens,
            ))
        linhas_recusas = (
            db.query(ItemNota.id, ItemNota.descricao_original, ItemNota.marca,
                     ItemNota.produto_canonico_id, SugestaoNormalizacao.status,
                     SugestaoNormalizacao.produto_canonico_sugerido_id)
            .select_from(SugestaoNormalizacao)
            .join(ItemNota, ItemNota.id == SugestaoNormalizacao.item_nota_id)
            .join(Nota, Nota.id == ItemNota.nota_id)
            .filter(Nota.cliente_caso_id == cliente_caso_id,
                    SugestaoNormalizacao.status.in_(
                        (StatusRevisao.REJEITADO, StatusRevisao.CONFIRMADO))).all()
        )
        recusas = set()
        for item_id, descricao, gravada, atual, status, sugerido in linhas_recusas:
            if status == StatusRevisao.REJEITADO or (
                status == StatusRevisao.CONFIRMADO and atual != sugerido
            ):
                marca = marcas_por_item[item_id] if marcas_por_item is not None else gravada
                recusas.add((nucleo.normalizar(descricao or ""), nucleo.normalizar(marca or ""), sugerido))
    return nucleo.ContextoTriagem(historico, tuple(canonicos), frozenset(recusas), *listas)


def classificar(
    itens: Iterable[nucleo.ItemTriagem], contexto: nucleo.ContextoTriagem,
) -> dict[int, nucleo.ResultadoTriagem]:
    resultados = {}
    for item in itens:
        if item.id in resultados:
            raise ValueError(f"id de item repetido: {item.id}")
        resultados[item.id] = nucleo.triar(item, contexto)
    return resultados
