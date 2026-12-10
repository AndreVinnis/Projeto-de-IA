import json
import logging
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import StringConstraints
from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import Session, aliased

from app.agente import ganchos as ganchos_agente
from app.ai.embeddings import gerar_embeddings, serializar_embedding
from app.contagem import filtro_nomes, motivos
from app.api.routes_contagem import SEM_CODIGO, ROTULO_SEM_CODIGO
from app.core import limite_taxa, trava_normalizacao
from app.core.auth import PAPEIS_ADMINISTRATIVOS, usuario_atual_ativo
from app.core.config import settings
from app.core.database import SessionLocal
from app.models.models import (
    AchadoReconciliacao,
    ContagemItem,
    ItemNota,
    LogAuditoria,
    Nota,
    ProdutoCanonico,
    RegraConversao,
    SituacaoNota,
    StatusRevisao,
    SugestaoNormalizacao,
    TipoNota,
    Usuario,
)
from app.workers.tasks import normalizar_produtos_pendentes, recalcular_contagem_caso

logger = logging.getLogger(__name__)

router = APIRouter()


def _disparar_recalculo(casos) -> None:
    """Enfileira o recálculo da contagem dos casos afetados por uma mudança de
    vínculo item->canônico. Chamar DEPOIS do commit. Best-effort: broker fora
    do ar não pode desfazer, nem transformar em erro, uma revisão já salva. Loga a falha e continua os demais casos."""
    for caso_id in sorted({c for c in casos if c is not None}):
        try:
            recalcular_contagem_caso.delay(caso_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Contagem: não foi possível enfileirar o recálculo do caso %s: %r", caso_id, exc)


def _casos_das_sugestoes(db: Session, sugestao_ids: list[int]) -> set[int]:
    if not sugestao_ids:
        return set()
    linhas = (
        db.query(Nota.cliente_caso_id)
        .join(ItemNota, ItemNota.nota_id == Nota.id)
        .join(SugestaoNormalizacao, SugestaoNormalizacao.item_nota_id == ItemNota.id)
        .filter(SugestaoNormalizacao.id.in_(sugestao_ids))
        .distinct()
        .all()
    )
    return {c for (c,) in linhas}


@router.post("/normalizar", dependencies=[Depends(limite_taxa.normalizacao_por_hora)])
async def disparar_normalizacao(
    cliente_caso_id: int = Body(..., embed=True),
    repetir_sem_sugestao: bool = Body(False, embed=True),
    # Tetos na borda, antes de qualquer laço: a tela já não deixa passar disso.
    nomes: list[Annotated[str, StringConstraints(max_length=filtro_nomes.TAMANHO_MAX_TERMO)]] | None = Body(
        None, embed=True, max_length=filtro_nomes.MAX_NOMES_RECEBIDOS
    ),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Dispara, de forma assíncrona, a normalização por IA de todos os itens
    pendentes (sem produto_canonico e sem sugestão já criada) de um caso.
    Itens que a IA já tentou e não conseguiu sugerir (ia_sem_sugestao_em)
    ficam de fora, a menos que `repetir_sem_sugestao` seja true: aí as
    marcações do caso são limpas e eles voltam à fila.

    `nomes` (opcional, modal da tela de Produtos): só os itens pendentes
    parecidos com algum dos nomes seguem para a IA (filtro por nome,
    app/contagem/filtro_nomes.py); os demais continuam pendentes. Ausente ou
    null = todos os pendentes, como sempre. Lista vazia, nome inválido, mais
    de MAX_TERMOS nomes ou combinação com `repetir_sem_sugestao` dão 422.

    Uma execução por caso de cada vez (app/core/trava_normalizacao.py): a
    trava é adquirida aqui, com o task_id já definido, antes de enfileirar
    -- assim um segundo disparo recebe 409 imediatamente, em vez de entrar
    na fila e só descobrir a trava no worker. O task_id em andamento sai em
    GET /normalizar/em-andamento.
    """
    termos = None
    if nomes is not None:
        if repetir_sem_sugestao:
            raise HTTPException(
                status_code=422,
                detail="A nova tentativa dos itens sem sugestão não aceita filtro por nome.",
            )
        try:
            termos = filtro_nomes.preparar_termos(nomes)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    task_id = str(uuid4())
    if not trava_normalizacao.adquirir(cliente_caso_id, task_id):
        raise HTTPException(
            status_code=409,
            detail="Já existe uma normalização em andamento para este caso.",
        )
    try:
        # 2º argumento só quando true: worker antigo (janela de deploy) não o aceita.
        args = [cliente_caso_id, True] if repetir_sem_sugestao else [cliente_caso_id]
        # kwargs só com filtro, pelo mesmo motivo: sem nomes, a chamada é a de sempre.
        if termos:
            normalizar_produtos_pendentes.apply_async(
                args=args, kwargs={"nomes": termos, "usuario_id": usuario.id}, task_id=task_id
            )
        else:
            normalizar_produtos_pendentes.apply_async(args=args, task_id=task_id)
    except Exception:
        trava_normalizacao.liberar(cliente_caso_id, task_id)
        raise
    return {"status": "processando", "task_id": task_id}


@router.get("/normalizar/sem-sugestao")
async def contar_itens_sem_sugestao(
    cliente_caso_id: int, usuario: Usuario = Depends(usuario_atual_ativo)
):
    """Quantos itens do caso a IA já tentou e não conseguiu sugerir, e que por
    isso não voltam no "Normalizar" comum. Alimenta o botão de nova tentativa."""
    db: Session = SessionLocal()
    try:
        total = (
            db.query(func.count(ItemNota.id))
            .join(Nota, Nota.id == ItemNota.nota_id)
            .filter(
                Nota.cliente_caso_id == cliente_caso_id,
                Nota.situacao != SituacaoNota.CANCELADA,
                ItemNota.produto_canonico_id.is_(None),
                ItemNota.ia_sem_sugestao_em.is_not(None),
            )
            .scalar()
        )
        return {"itens_marcados_sem_sugestao": int(total or 0)}
    finally:
        db.close()


@router.get("/normalizar/em-andamento")
async def normalizacao_em_andamento(
    cliente_caso_id: int, usuario: Usuario = Depends(usuario_atual_ativo)
):
    """task_id da normalização em andamento para o caso, ou null -- usado
    pela tela para retomar o acompanhamento depois de recarregar a página.

    Se a trava ficou presa com uma task que já terminou (a liberação no
    finally da task falhou), solta aqui e responde null -- senão a tela
    readotaria uma task finalizada até o TTL expirar."""
    from celery import states

    from app.workers.celery_app import celery_app

    task_id = trava_normalizacao.task_em_andamento(cliente_caso_id)
    if task_id is not None:
        estado = celery_app.backend.get_task_meta(task_id)["status"]
        if estado in states.READY_STATES:
            trava_normalizacao.liberar(cliente_caso_id, task_id)
            task_id = None
    return {"task_id": task_id}


@router.get("/normalizar/{task_id}/status")
async def status_normalizacao(
    task_id: str,
    cliente_caso_id: int | None = None,
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Estado da task no Celery. PROGRESS é publicado pela task a cada lote
    salvo (lotes_salvos, total_lotes, sugestoes_criadas).

    Com `cliente_caso_id`, informa também `ativa`: se a trava do caso ainda
    pertence a esta task. Uma task morta (worker reiniciado no meio) fica
    em PROGRESS/PENDING para sempre no backend, mas perde a trava -- é por
    aqui que a tela descobre que deve parar de acompanhar.
    """
    from celery import states

    from app.workers.celery_app import celery_app

    # Uma leitura só do backend: status e resultado do mesmo instante.
    meta = celery_app.backend.get_task_meta(task_id)
    estado = meta["status"]
    ativa = None
    if cliente_caso_id is not None:
        ativa = trava_normalizacao.task_em_andamento(cliente_caso_id) == task_id
    return {
        "task_id": task_id,
        "status": estado,
        "ativa": ativa,
        "progresso": meta["result"] if estado == "PROGRESS" else None,
        "resultado": meta["result"] if estado in states.READY_STATES else None,
    }


@router.get("/canonicos")
async def listar_canonicos(
    cliente_caso_id: int,
    categoria: str | None = None,
    busca: str | None = None,
    sem_categoria: bool = False,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Lista os produtos canônicos de um caso, com a contagem de itens de nota
    já vinculados a cada um (tela "Produtos Canônicos"). `categoria`/`busca`
    filtram por igualdade/ilike; `sem_categoria=true` traz só os canônicos
    sem categoria (NULL ou vazia); devolve o mesmo envelope {"itens", "total"}
    de /sugestoes e /api/notas, paginável via `limit`/`offset`.
    """
    db: Session = SessionLocal()
    try:
        # Item de nota cancelada não conta como vínculo -- é exatamente o
        # tipo de "prova" que a situação da nota existe para invalidar.
        contagem_itens = (
            db.query(
                ItemNota.produto_canonico_id.label("produto_canonico_id"),
                func.count(ItemNota.id).label("total_itens"),
            )
            .join(Nota, Nota.id == ItemNota.nota_id)
            .filter(
                Nota.situacao == SituacaoNota.AUTORIZADA,
                Nota.cliente_caso_id == cliente_caso_id,
            )
            .group_by(ItemNota.produto_canonico_id)
            .subquery()
        )

        query = (
            db.query(ProdutoCanonico, contagem_itens.c.total_itens)
            .outerjoin(
                contagem_itens, contagem_itens.c.produto_canonico_id == ProdutoCanonico.id
            )
            .filter(ProdutoCanonico.cliente_caso_id == cliente_caso_id)
        )

        if categoria is not None:
            query = query.filter(ProdutoCanonico.categoria == categoria)
        if sem_categoria:
            query = query.filter(
                or_(ProdutoCanonico.categoria.is_(None), ProdutoCanonico.categoria == "")
            )
        if busca is not None:
            query = query.filter(ProdutoCanonico.nome_canonico.ilike(f"%{busca}%"))

        total = query.count()
        resultados = (
            query.order_by(ProdutoCanonico.nome_canonico).offset(offset).limit(limit).all()
        )

        itens = [
            {
                "id": canonico.id,
                "nome_canonico": canonico.nome_canonico,
                "categoria": canonico.categoria,
                "marca": canonico.marca,
                "unidade_contagem": canonico.unidade_contagem or "KG",
                "itens_vinculados_count": total_itens or 0,
            }
            for canonico, total_itens in resultados
        ]
        return {"itens": itens, "total": total}
    finally:
        db.close()


@router.get("/descricoes")
async def listar_descricoes(
    cliente_caso_id: int,
    busca: str | None = Query(None, max_length=200),
    sem_canonico: bool = False,
    produto_canonico_id: int | None = None,
    tipo: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """Descrições originais do caso por marca e canônico, inclusive canceladas.

    Busca literal por até dez tokens em AND; caixa e acento seguem a collation.
    Sugestões e contagem não multiplicam itens no agrupamento.
    """
    if sem_canonico and produto_canonico_id is not None:
        raise HTTPException(status_code=422, detail="sem_canonico não pode ser combinado com produto_canonico_id")
    tokens = " ".join((busca or "").split()).split()
    if len(tokens) > 10:
        raise HTTPException(status_code=422, detail="A busca aceita no máximo 10 termos.")
    filtros = [Nota.cliente_caso_id == cliente_caso_id]
    if sem_canonico:
        filtros.append(ItemNota.produto_canonico_id.is_(None))
    if produto_canonico_id is not None:
        filtros.append(ItemNota.produto_canonico_id == produto_canonico_id)
    if tipo is not None:
        try:
            tipo_enum = TipoNota(tipo)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Tipo inválido: {tipo}")
        filtros.append(Nota.tipo == tipo_enum)
    filtros.extend(ItemNota.descricao_original.contains(token, autoescape=True) for token in tokens)
    chave = (ItemNota.descricao_original, ItemNota.marca, ItemNota.produto_canonico_id)
    situacoes = ("entrou", "devolucao_descontada", "saiu", "fora")
    db: Session = SessionLocal()
    try:
        pendentes = (
            db.query(SugestaoNormalizacao.item_nota_id)
            .filter(SugestaoNormalizacao.status == StatusRevisao.PENDENTE)
            .distinct()
            .subquery()
        )
        query = (
            db.query(
                *chave,
                func.count(ItemNota.id).label("itens"),
                func.count(Nota.id.distinct()).label("notas"),
                func.min(Nota.data_emissao).label("primeira_emissao"),
                func.max(Nota.data_emissao).label("ultima_emissao"),
                func.sum(case((pendentes.c.item_nota_id.is_not(None), 1), else_=0)).label("sugestoes_pendentes"),
                *(func.sum(case((ContagemItem.situacao == situacao, 1), else_=0)).label(situacao) for situacao in situacoes),
                func.sum(case((ContagemItem.item_nota_id.is_(None), 1), else_=0)).label("sem_calculo"),
            )
            .join(Nota, Nota.id == ItemNota.nota_id)
            .outerjoin(pendentes, pendentes.c.item_nota_id == ItemNota.id)
            .outerjoin(ContagemItem, ContagemItem.item_nota_id == ItemNota.id)
            .filter(*filtros)
            .group_by(*chave)
        )
        total = db.query(func.count()).select_from(query.subquery()).scalar()
        pagina = query.order_by(*chave).offset(offset).limit(limit).all()
        if not pagina:
            return {"itens": [], "total": int(total)}
        ids = {linha.produto_canonico_id for linha in pagina if linha.produto_canonico_id is not None}
        nomes = dict(
            db.query(ProdutoCanonico.id, ProdutoCanonico.nome_canonico)
            .filter(ProdutoCanonico.cliente_caso_id == cliente_caso_id, ProdutoCanonico.id.in_(ids))
            .all()
        )
        motivos_fora = (
            db.query(*chave, ContagemItem.motivo_codigo, func.count(ItemNota.id).label("itens"))
            .join(Nota, Nota.id == ItemNota.nota_id)
            .join(ContagemItem, ContagemItem.item_nota_id == ItemNota.id)
            .filter(
                *filtros,
                ContagemItem.situacao == "fora",
                ItemNota.descricao_original.in_({linha.descricao_original for linha in pagina}),
            )
            .group_by(*chave, ContagemItem.motivo_codigo)
            .all()
        )
        mais_frequentes = {}
        for linha in sorted(motivos_fora, key=lambda r: (-r.itens, r.motivo_codigo is None, r.motivo_codigo or "")):
            grupo = (linha.descricao_original, linha.marca, linha.produto_canonico_id)
            codigo = linha.motivo_codigo
            mais_frequentes.setdefault(grupo, {
                "codigo": codigo if codigo is not None else SEM_CODIGO,
                "rotulo": ROTULO_SEM_CODIGO if codigo is None else motivos.ROTULOS.get(codigo, codigo),
                "itens": int(linha.itens),
            })
        itens = []
        for linha in pagina:
            grupo = (linha.descricao_original, linha.marca, linha.produto_canonico_id)
            itens.append({
                "descricao_original": linha.descricao_original,
                "marca": linha.marca,
                "produto_canonico_id": linha.produto_canonico_id,
                "nome_canonico": nomes.get(linha.produto_canonico_id),
                "itens": int(linha.itens),
                "notas": int(linha.notas),
                "primeira_emissao": linha.primeira_emissao,
                "ultima_emissao": linha.ultima_emissao,
                "sugestoes_pendentes": int(linha.sugestoes_pendentes),
                "contagem": {situacao: int(getattr(linha, situacao)) for situacao in (*situacoes, "sem_calculo")},
                "motivo_fora_mais_frequente": mais_frequentes.get(grupo),
            })
        return {"itens": itens, "total": int(total)}
    finally:
        db.close()


@router.get("/canonicos/categorias")
async def listar_categorias_canonicos(
    cliente_caso_id: int,
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Categorias distintas (não nulas e não vazias, em ordem alfabética) dos
    produtos canônicos de um caso -- alimenta o filtro de categoria da tela.
    """
    db: Session = SessionLocal()
    try:
        linhas = (
            db.query(ProdutoCanonico.categoria)
            .filter(
                ProdutoCanonico.cliente_caso_id == cliente_caso_id,
                ProdutoCanonico.categoria.is_not(None),
                ProdutoCanonico.categoria != "",
            )
            .distinct()
            .order_by(ProdutoCanonico.categoria)
            .all()
        )
        return {"categorias": [categoria for (categoria,) in linhas]}
    finally:
        db.close()


@router.get("/canonicos/{produto_canonico_id}/itens")
async def listar_itens_vinculados(
    produto_canonico_id: int,
    tipo: str | None = None,
    fornecedor: str | None = None,
    data_inicio: date | None = None,
    data_fim: date | None = None,
    busca: str | None = None,
    limit: int = 50,
    offset: int = 0,
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Lista os itens de nota (entrada ou saída) já vinculados a um produto
    canônico -- tela "Itens Vinculados ao Produto Canônico". Puramente
    determinístico (join ItemNota + Nota por produto_canonico_id), sem IA
    envolvida, no mesmo espírito do motor de reconciliação descrito na
    documentação do projeto.
    """
    db: Session = SessionLocal()
    try:
        canonico = db.get(ProdutoCanonico, produto_canonico_id)
        if canonico is None:
            raise HTTPException(status_code=404, detail="produto canônico não encontrado")

        query = (
            db.query(ItemNota, Nota)
            .join(Nota, Nota.id == ItemNota.nota_id)
            .filter(ItemNota.produto_canonico_id == produto_canonico_id)
        )

        if tipo is not None:
            try:
                tipo_enum = TipoNota(tipo)
            except ValueError:
                raise HTTPException(status_code=400, detail=f"Tipo inválido: {tipo}")
            query = query.filter(Nota.tipo == tipo_enum)
        if fornecedor is not None:
            query = query.filter(Nota.emitente_nome == fornecedor)
        if data_inicio is not None:
            query = query.filter(Nota.data_emissao >= data_inicio)
        if data_fim is not None:
            query = query.filter(Nota.data_emissao <= data_fim)
        if busca is not None:
            query = query.filter(ItemNota.descricao_original.ilike(f"%{busca}%"))

        total = query.count()
        resultados = (
            query.order_by(Nota.data_emissao, Nota.numero).offset(offset).limit(limit).all()
        )

        itens = [
            {
                "id": item.id,
                "nota_id": nota.id,
                "nota_numero": nota.numero,
                "tipo": nota.tipo.value,
                "fornecedor": nota.emitente_nome,
                "data_emissao": nota.data_emissao,
                "situacao_nota": nota.situacao.value if nota.situacao is not None else None,
                "descricao_original": item.descricao_original,
                # Decimal serializado como string, não float: é dinheiro/quantidade
                # (mesma convenção de app/api/routes_notas.py).
                "quantidade": str(item.quantidade) if item.quantidade is not None else None,
                "unidade": item.unidade,
                "valor_unitario": str(item.valor_unitario) if item.valor_unitario is not None else None,
                "valor_total": str(item.valor_total) if item.valor_total is not None else None,
            }
            for item, nota in resultados
        ]
        return {
            "produto_canonico": {
                "id": canonico.id,
                "nome_canonico": canonico.nome_canonico,
                "categoria": canonico.categoria,
            },
            "itens": itens,
            "total": total,
        }
    finally:
        db.close()


@router.patch("/itens/{item_nota_id}")
async def reatribuir_item(
    item_nota_id: int,
    produto_canonico_id: int = Body(..., embed=True),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Reatribui manualmente um item de nota já vinculado a outro produto
    canônico -- ação de edição na tela "Itens Vinculados ao Produto
    Canônico", para corrigir um vínculo depois que ele já foi confirmado
    (diferente de POST /sugestoes/{id}/corrigir, que parte de uma sugestão
    de normalização e mantém o vínculo dela com a sugestão da IA).
    Puramente determinístico, sem IA.
    """
    db: Session = SessionLocal()
    try:
        item = db.get(ItemNota, item_nota_id, with_for_update=True, populate_existing=True)
        if item is None:
            raise HTTPException(status_code=404, detail="item não encontrado")

        nota = db.get(Nota, item.nota_id)
        canonico_novo = db.get(ProdutoCanonico, produto_canonico_id)
        if canonico_novo is None or canonico_novo.cliente_caso_id != nota.cliente_caso_id:
            raise HTTPException(
                status_code=400,
                detail="produto_canonico_id inválido para o caso deste item",
            )

        produto_canonico_id_antigo = item.produto_canonico_id
        item.produto_canonico_id = produto_canonico_id
        item.ia_sem_sugestao_em = None
        item.ia_sem_sugestao_motivo = None

        db.add(
            LogAuditoria(
                usuario_id=usuario.id,
                acao="reatribuicao_item_produto_canonico",
                resultado_resumo=(
                    f"Item {item_nota_id} ('{item.descricao_original}') reatribuído: "
                    f"produto canônico {produto_canonico_id_antigo} -> {produto_canonico_id}"
                ),
            )
        )
        caso_id = nota.cliente_caso_id
        db.commit()
        _disparar_recalculo([caso_id])
        return {"id": item.id, "produto_canonico_id": item.produto_canonico_id}
    finally:
        db.close()


@router.post("/canonicos")
async def criar_canonico(
    cliente_caso_id: int = Body(..., embed=True),
    nome_canonico: str = Body(..., embed=True),
    categoria: str | None = Body(None, embed=True),
    marca: str | None = Body(None, embed=True, max_length=80),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Cria manualmente um produto canônico (fora do fluxo de sugestão da IA) --
    usado, por exemplo, quando o revisor escolhe "+ Criar novo" ao corrigir
    uma sugestão. Checa duplicidade antes de inserir para devolver 400 em vez
    de deixar estourar a UniqueConstraint uq_produto_canonico_caso_nome.
    """
    db: Session = SessionLocal()
    try:
        existente = (
            db.query(ProdutoCanonico)
            .filter(
                ProdutoCanonico.cliente_caso_id == cliente_caso_id,
                ProdutoCanonico.nome_canonico == nome_canonico,
            )
            .first()
        )
        if existente is not None:
            raise HTTPException(
                status_code=400,
                detail=f"já existe um produto canônico '{nome_canonico}' para o caso {cliente_caso_id}",
            )

        canonico = ProdutoCanonico(
            cliente_caso_id=cliente_caso_id,
            nome_canonico=nome_canonico,
            categoria=categoria,
            marca=(marca.strip() or None) if marca is not None else None,
        )
        canonico.embedding = serializar_embedding(gerar_embeddings([nome_canonico])[0])
        canonico.embedding_modelo = settings.gemini_embedding_model
        db.add(canonico)
        db.flush()  # popula canonico.id antes do log e do retorno, sem commitar ainda

        db.add(
            LogAuditoria(
                usuario_id=usuario.id,
                acao="criacao_produto_canonico",
                resultado_resumo=(
                    f"Produto canônico {canonico.id} criado: nome '{nome_canonico}', "
                    f"categoria '{categoria}', marca '{canonico.marca}', caso {cliente_caso_id}"
                ),
            )
        )
        db.commit()
        return {
            "id": canonico.id,
            "nome_canonico": canonico.nome_canonico,
            "categoria": canonico.categoria,
            "marca": canonico.marca,
            "unidade_contagem": canonico.unidade_contagem or "KG",
        }
    finally:
        db.close()


@router.patch("/canonicos/{produto_canonico_id}")
async def editar_canonico(
    produto_canonico_id: int,
    nome_canonico: str | None = Body(None, embed=True),
    categoria: str | None = Body(None, embed=True),
    marca: str | None = Body(None, embed=True, max_length=80),
    unidade_contagem: Literal["KG", "PCT", "UN", "CX"] | None = Body(None, embed=True),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Edita nome, categoria, marca e/ou unidade de contagem de um produto
    canônico existente, com log de auditoria. `categoria=""` (ou `marca=""`)
    limpa o campo (vira NULL) -- diferente de omitido/None, que significa
    "não mexer nesse campo". `unidade_contagem` (KG, PCT, UN ou CX) só o
    administrador altera (403 para os demais, mesmo que o valor seja o atual):
    muda a conta do produto, então dispara o recálculo da contagem do caso.
    409 enquanto houver regra ativa de produto desse canônico em outra unidade
    que não a nova (as regras precisam ser desativadas ou alteradas antes).
    """
    if nome_canonico is None and categoria is None and marca is None and unidade_contagem is None:
        raise HTTPException(
            status_code=400, detail="informe nome_canonico, categoria, marca e/ou unidade_contagem"
        )
    if unidade_contagem is not None and usuario.role not in PAPEIS_ADMINISTRATIVOS:
        raise HTTPException(
            status_code=403, detail="Só administradores alteram a unidade de contagem do produto."
        )

    db: Session = SessionLocal()
    try:
        consulta = db.query(ProdutoCanonico).filter(ProdutoCanonico.id == produto_canonico_id)
        if unidade_contagem is not None:
            # trava a linha: criar regra de produto também a trava, então a
            # checagem abaixo e o commit não correm contra uma regra nova
            consulta = consulta.with_for_update().populate_existing()
        canonico = consulta.first()
        if canonico is None:
            raise HTTPException(status_code=404, detail="produto canônico não encontrado")
        if unidade_contagem is not None and unidade_contagem != (canonico.unidade_contagem or "KG"):
            em_outra_unidade = (
                db.query(RegraConversao.id)
                .filter(
                    RegraConversao.produto_canonico_id == produto_canonico_id,
                    RegraConversao.escopo == "produto_unidade",
                    RegraConversao.ativa.is_(True),
                    RegraConversao.unidade_alvo != unidade_contagem,
                )
                .count()
            )
            if em_outra_unidade:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"Há {em_outra_unidade} regra(s) ativa(s) de conversão deste produto em outra "
                        "unidade que não a nova: desative ou altere as regras primeiro."
                    ),
                )

        nome_antigo = canonico.nome_canonico
        categoria_antiga = canonico.categoria
        mudancas = []

        if nome_canonico is not None and nome_canonico != nome_antigo:
            conflito = (
                db.query(ProdutoCanonico)
                .filter(
                    ProdutoCanonico.cliente_caso_id == canonico.cliente_caso_id,
                    ProdutoCanonico.nome_canonico == nome_canonico,
                    ProdutoCanonico.id != produto_canonico_id,
                )
                .first()
            )
            if conflito is not None:
                raise HTTPException(
                    status_code=400,
                    detail=f"já existe um produto canônico '{nome_canonico}' para este caso",
                )
            mudancas.append(f"nome '{nome_antigo}'->'{nome_canonico}'")
            canonico.nome_canonico = nome_canonico

        if categoria is not None:
            categoria_nova = None if categoria == "" else categoria
            if categoria_nova != categoria_antiga:
                mudancas.append(f"categoria '{categoria_antiga}'->'{categoria_nova}'")
                canonico.categoria = categoria_nova

        if marca is not None:
            marca_nova = marca.strip() or None
            if marca_nova != canonico.marca:
                mudancas.append(f"marca '{canonico.marca}'->'{marca_nova}'")
                canonico.marca = marca_nova

        unidade_mudou = False
        if mudancas:
            db.add(
                LogAuditoria(
                    usuario_id=usuario.id,
                    acao="edicao_produto_canonico",
                    resultado_resumo=(
                        f"Produto canônico {produto_canonico_id} editado: " + ", ".join(mudancas)
                    ),
                )
            )
        if unidade_contagem is not None:
            unidade_antiga = canonico.unidade_contagem or "KG"
            if unidade_contagem != unidade_antiga:
                unidade_mudou = True
                canonico.unidade_contagem = unidade_contagem
                db.add(
                    LogAuditoria(
                        usuario_id=usuario.id,
                        acao="unidade_contagem_alterada",
                        resultado_resumo=json.dumps(
                            {
                                "produto_canonico_id": produto_canonico_id,
                                "cliente_caso_id": canonico.cliente_caso_id,
                                "unidade_antiga": unidade_antiga,
                                "unidade_nova": unidade_contagem,
                                "usuario_id": usuario.id,
                            },
                            ensure_ascii=False,
                        ),
                    )
                )

        caso_id = canonico.cliente_caso_id
        db.commit()
        if unidade_mudou:
            _disparar_recalculo([caso_id])
        return {
            "id": canonico.id,
            "nome_canonico": canonico.nome_canonico,
            "categoria": canonico.categoria,
            "marca": canonico.marca,
            "unidade_contagem": canonico.unidade_contagem or "KG",
        }
    finally:
        db.close()


@router.post("/canonicos/{produto_canonico_id}/transferir")
async def transferir_canonico(
    produto_canonico_id: int,
    destino_id: int = Body(..., embed=True),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Absorve um produto canônico (ORIGEM, no path) em outro do mesmo caso
    (DESTINO, no corpo): todo item de nota, sugestão de normalização e achado
    de reconciliação que apontava para a origem passa a apontar para o
    destino, e a origem é excluída ao final. Puramente determinístico, sem IA.

    A sugestão da IA é REPONTADA, não apagada -- inclusive as já revisadas:
    apagar o rastro de "a IA sugeriu X para este item" destruiria prova, e a
    decisão do revisor continua válida (o produto sugerido é que passou a se
    chamar outra coisa).

    A ordem aqui é load-bearing: os três UPDATEs vêm SEMPRE antes do delete da
    origem. Nenhuma FK para produtos_canonicos tem ON DELETE CASCADE, e
    `db.delete(origem)` com a relationship ProdutoCanonico.itens (sem cascade)
    ainda populada anularia itens_nota.produto_canonico_id em vez de movê-lo
    -- invertida a ordem, a operação perderia o vínculo dos itens em silêncio.
    """
    db: Session = SessionLocal()
    try:
        origem = db.get(ProdutoCanonico, produto_canonico_id)
        if origem is None:
            raise HTTPException(status_code=404, detail="produto canônico não encontrado")

        if destino_id == produto_canonico_id:
            raise HTTPException(
                status_code=400, detail="origem e destino são o mesmo produto canônico"
            )

        destino = db.get(ProdutoCanonico, destino_id)
        if destino is None or destino.cliente_caso_id != origem.cliente_caso_id:
            raise HTTPException(
                status_code=400, detail="destino_id inválido para o caso deste produto"
            )

        # Capturados antes do commit: SessionLocal usa expire_on_commit=True
        # (default) e `origem` deixa de existir depois do delete.
        nome_origem = origem.nome_canonico
        nome_destino = destino.nome_canonico
        caso_id = origem.cliente_caso_id

        itens_movidos = (
            db.query(ItemNota)
            .filter(ItemNota.produto_canonico_id == produto_canonico_id)
            .update({"produto_canonico_id": destino_id}, synchronize_session=False)
        )
        sugestoes_repontadas = (
            db.query(SugestaoNormalizacao)
            .filter(SugestaoNormalizacao.produto_canonico_sugerido_id == produto_canonico_id)
            .update({"produto_canonico_sugerido_id": destino_id}, synchronize_session=False)
        )
        # Previsão e primeira revisão do agente também são FK para o canônico,
        # e o acerto é medido comparando-as com o sugerido.
        for coluna in (
            SugestaoNormalizacao.canonico_previsto_id,
            SugestaoNormalizacao.primeira_revisao_canonico_id,
        ):
            # Lê antes: um UPDATE sem linha casando travaria, no MySQL, o
            # intervalo do índice onde o worker insere as sugestões novas.
            ids = [i for (i,) in db.query(SugestaoNormalizacao.id).filter(coluna == produto_canonico_id)]
            if ids:
                db.query(SugestaoNormalizacao).filter(SugestaoNormalizacao.id.in_(ids)).update(
                    {coluna: destino_id}, synchronize_session=False
                )
        # NOT NULL e sem ON DELETE CASCADE: repontar é a única saída que não
        # apaga achado nem deixa a FK barrar o delete. cliente_caso_id não
        # muda -- origem e destino são do mesmo caso, garantido acima.
        achados_repontados = (
            db.query(AchadoReconciliacao)
            .filter(AchadoReconciliacao.produto_canonico_id == produto_canonico_id)
            .update({"produto_canonico_id": destino_id}, synchronize_session=False)
        )

        db.add(
            LogAuditoria(
                usuario_id=usuario.id,
                acao="transferencia_produto_canonico",
                resultado_resumo=(
                    f"Produto canônico {produto_canonico_id} ('{nome_origem}') transferido para "
                    f"{destino_id} ('{nome_destino}') e excluído: {itens_movidos} item(ns), "
                    f"{sugestoes_repontadas} sugestão(ões), "
                    f"{achados_repontados} achado(s) de reconciliação."
                ),
            )
        )

        db.delete(origem)
        db.commit()
        _disparar_recalculo([caso_id])

        return {
            "destino_id": destino_id,
            "nome_canonico": nome_destino,
            "itens_movidos": itens_movidos,
            "sugestoes_repontadas": sugestoes_repontadas,
            "achados_repontados": achados_repontados,
        }
    finally:
        db.close()


@router.get("/sugestoes")
async def listar_sugestoes(
    cliente_caso_id: int,
    status: str = "pendente",
    categoria: str | None = None,
    fornecedor: str | None = None,
    busca: str | None = Query(None, max_length=200),
    limit: int = 50,
    offset: int = 0,
    origem: str | None = None,
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Lista sugestões de normalização (join com o item, a nota e o canônico
    sugerido) de um caso, para revisão humana. `status="todos"` remove o
    filtro por status; qualquer outro valor precisa bater com StatusRevisao.
    Categoria vale sobre o canônico SUGERIDO; busca exige todos os termos
    na descrição original ou no nome do canônico sugerido. O canônico
    atualmente vinculado ao item (pode diferir após uma correção) vai em
    `produto_canonico_vinculado_id`/`nome_canonico_vinculado`, e
    `item_ja_vinculado` marca a sugestão pendente cujo item já aponta para
    outro canônico (a confirmação simples dela é recusada em _revisar).
    """
    termos = (busca or "").split()
    if len(termos) > 10:
        raise HTTPException(status_code=422, detail="A busca aceita no máximo 10 termos.")
    db: Session = SessionLocal()
    try:
        canonico_vinculado = aliased(ProdutoCanonico)
        query = (
            db.query(SugestaoNormalizacao, ItemNota, Nota, ProdutoCanonico, canonico_vinculado)
            .join(ItemNota, ItemNota.id == SugestaoNormalizacao.item_nota_id)
            .join(Nota, Nota.id == ItemNota.nota_id)
            .join(
                ProdutoCanonico,
                ProdutoCanonico.id == SugestaoNormalizacao.produto_canonico_sugerido_id,
            )
            .outerjoin(canonico_vinculado, canonico_vinculado.id == ItemNota.produto_canonico_id)
            .filter(Nota.cliente_caso_id == cliente_caso_id)
        )

        if status != "todos":
            try:
                status_enum = StatusRevisao(status)
            except ValueError:
                raise HTTPException(status_code=400, detail=f"Status inválido: {status}")
            query = query.filter(SugestaoNormalizacao.status == status_enum)

        if origem is not None:
            if origem not in ("ia", "regra"):
                raise HTTPException(status_code=400, detail=f"Origem inválida: {origem}")
            query = query.filter(SugestaoNormalizacao.origem == origem)

        if categoria is not None:
            query = query.filter(ProdutoCanonico.categoria == categoria)
        if fornecedor is not None:
            query = query.filter(Nota.emitente_nome == fornecedor)
        if termos:
            query = query.filter(
                or_(
                    and_(*(
                        ItemNota.descricao_original.contains(termo, autoescape=True)
                        for termo in termos
                    )),
                    and_(*(
                        ProdutoCanonico.nome_canonico.contains(termo, autoescape=True)
                        for termo in termos
                    )),
                )
            )

        total = query.count()
        resultados = (
            query.order_by(SugestaoNormalizacao.criado_em.desc(), SugestaoNormalizacao.id.desc())
            .offset(offset)
            .limit(limit)
            .all()
        )

        itens = [
            {
                "id": sugestao.id,
                "item_nota_id": item.id,
                "descricao_original": item.descricao_original,
                "produto_canonico_sugerido_id": sugestao.produto_canonico_sugerido_id,
                "nome_canonico": canonico.nome_canonico,
                "categoria": canonico.categoria,
                "produto_canonico_vinculado_id": item.produto_canonico_id,
                "item_ja_vinculado": (
                    sugestao.status == StatusRevisao.PENDENTE
                    and item.produto_canonico_id is not None
                    and item.produto_canonico_id != sugestao.produto_canonico_sugerido_id
                ),
                "nome_canonico_vinculado": (
                    vinculado.nome_canonico if vinculado is not None else None
                ),
                "fornecedor": nota.emitente_nome,
                "situacao_nota": nota.situacao.value if nota.situacao is not None else None,
                "confianca": float(sugestao.confianca),
                "status": sugestao.status.value,
                "origem": sugestao.origem,
                "motivo_triagem": sugestao.motivo_triagem,
                "criado_em": sugestao.criado_em,
            }
            for sugestao, item, nota, canonico, vinculado in resultados
        ]
        return {"itens": itens, "total": total}
    finally:
        db.close()


def _revisar(
    db: Session,
    sugestao_id: int,
    usuario_id: int,
    confirmado: bool,
    produto_canonico_override_id: int | None = None,
) -> dict:
    """
    Fluxo compartilhado por confirmar/rejeitar, unitário ou em lote: marca o
    status da sugestão, grava quem/quando revisou, propaga
    produto_canonico_id ao item quando confirmado, e registra o LogAuditoria
    correspondente. Não commita -- quem chama decide o momento (uma sugestão
    por vez ou um lote inteiro em uma única transação).

    `produto_canonico_override_id`: usado só pelo fluxo de "corrigir"
    (escolher outro canônico que não o sugerido pela IA). Quando presente,
    vale para sugestão em qualquer status (PENDENTE, REJEITADO ou
    CONFIRMADO: uma sugestão rejeitada não volta para a fila da IA, então
    precisa poder ser corrigida) e NÃO altera produto_canonico_sugerido_id
    -- só o produto_canonico_id do item, para preservar o que a IA sugeriu
    originalmente.

    Sem `produto_canonico_override_id` (confirmar/rejeitar simples), só age
    sobre sugestão PENDENTE: nas demais devolve erro sem alterar nada. Assim
    um confirmar em lote não sobrescreve uma correção humana com o canônico
    da IA, e um rejeitar não deixa o item vinculado com sugestão rejeitada.
    Pela mesma razão, a confirmação simples de sugestão pendente cujo item já
    está vinculado a outro canônico (PATCH ou correção concorrente) é
    recusada sem alterar nada.

    Trava o item e depois a sugestão (SELECT ... FOR UPDATE), sempre nessa
    ordem, e relê os dois do banco antes de qualquer decisão.
    """
    sugestao = db.get(SugestaoNormalizacao, sugestao_id)
    if sugestao is None:
        return {"status": "erro", "motivo": "sugestão não encontrada"}

    # Ordem única de trava: item, depois sugestão. Renova também os objetos
    # já carregados pela correção ou por outra revisão neste lote.
    item = db.get(ItemNota, sugestao.item_nota_id, with_for_update=True, populate_existing=True)
    sugestao = db.get(
        SugestaoNormalizacao, sugestao_id, with_for_update=True, populate_existing=True
    )
    if item is None or sugestao is None:  # excluídos (exclusão do caso) entre as leituras
        return {"status": "erro", "motivo": "sugestão não encontrada"}

    if produto_canonico_override_id is None and sugestao.status != StatusRevisao.PENDENTE:
        return {"status": "erro", "motivo": "sugestão não está pendente"}

    if (
        confirmado
        and produto_canonico_override_id is None
        and item.produto_canonico_id is not None
        and item.produto_canonico_id != sugestao.produto_canonico_sugerido_id
    ):
        return {
            "status": "erro",
            "sugestao_id": sugestao_id,
            "motivo": "o item já está vinculado a outro produto canônico; use Escolher produto para trocar",
        }

    status_anterior = sugestao.status
    sugestao.status = StatusRevisao.CONFIRMADO if confirmado else StatusRevisao.REJEITADO
    sugestao.revisado_por_usuario_id = usuario_id
    sugestao.revisado_em = datetime.utcnow()

    canonico_anterior = item.produto_canonico_id

    if confirmado:
        produto_id = (
            produto_canonico_override_id
            if produto_canonico_override_id is not None
            else sugestao.produto_canonico_sugerido_id
        )
        item.produto_canonico_id = produto_id
        item.ia_sem_sugestao_em = None
        item.ia_sem_sugestao_motivo = None
        if produto_canonico_override_id is not None:
            acao = "correcao_sugestao_normalizacao"
            resumo = (
                f"Sugestão {sugestao_id} ({status_anterior.value}) corrigida: "
                f"IA sugeriu produto canônico {sugestao.produto_canonico_sugerido_id}, "
                f"item estava em {canonico_anterior}, usuário escolheu {produto_id}"
            )
        else:
            acao = "confirmacao_sugestao_normalizacao"
            resumo = (
                f"Sugestão {sugestao_id} confirmada: item '{item.descricao_original}' "
                f"-> produto canônico {item.produto_canonico_id}"
            )
    else:
        acao = "rejeicao_sugestao_normalizacao"
        resumo = f"Sugestão {sugestao_id} rejeitada"

    db.add(LogAuditoria(usuario_id=usuario_id, acao=acao, resultado_resumo=resumo))
    if status_anterior == StatusRevisao.PENDENTE:
        ganchos_agente.ao_primeira_revisao(sugestao, item.produto_canonico_id if confirmado else None)

    return {"status": "ok", "sugestao_id": sugestao_id}


def _avisar_agente(resultados: list[dict], usuario_id: int) -> None:
    """Chamar DEPOIS do commit, só com as revisões que valeram."""
    ids = [r["sugestao_id"] for r in resultados if r["status"] == "ok"]
    if ids:
        ganchos_agente.ao_revisar(ids, usuario_id)


def _ordenar_sugestoes_lote(db: Session, ids: list[int]) -> list[int]:
    ids_unicos = list(dict.fromkeys(ids))
    linhas = (
        db.query(SugestaoNormalizacao.id, SugestaoNormalizacao.item_nota_id)
        .filter(SugestaoNormalizacao.id.in_(ids_unicos))
        .order_by(SugestaoNormalizacao.item_nota_id, SugestaoNormalizacao.id)
        .all()
    )
    existentes = [sugestao_id for sugestao_id, _ in linhas]
    ids_existentes = set(existentes)
    return existentes + [sugestao_id for sugestao_id in ids_unicos if sugestao_id not in ids_existentes]


@router.post("/sugestoes/lote/confirmar")
async def confirmar_sugestoes_lote(
    ids: list[int] = Body(..., embed=True),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    if len(ids) > 200:
        raise HTTPException(status_code=422, detail="No máximo 200 sugestões por lote.")
    db: Session = SessionLocal()
    try:
        resultados = []
        for sugestao_id in _ordenar_sugestoes_lote(db, ids):
            resultados.append(_revisar(db, sugestao_id, usuario.id, confirmado=True))
            db.flush()
        casos = _casos_das_sugestoes(db, ids)
        db.commit()
        _disparar_recalculo(casos)
        _avisar_agente(resultados, usuario.id)
        return {"resultados": resultados}
    finally:
        db.close()


@router.post("/sugestoes/lote/rejeitar")
async def rejeitar_sugestoes_lote(
    ids: list[int] = Body(..., embed=True),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    if len(ids) > 200:
        raise HTTPException(status_code=422, detail="No máximo 200 sugestões por lote.")
    db: Session = SessionLocal()
    try:
        resultados = []
        for sugestao_id in _ordenar_sugestoes_lote(db, ids):
            resultados.append(_revisar(db, sugestao_id, usuario.id, confirmado=False))
            db.flush()
        casos = _casos_das_sugestoes(db, ids)
        db.commit()
        _disparar_recalculo(casos)
        _avisar_agente(resultados, usuario.id)
        return {"resultados": resultados}
    finally:
        db.close()


@router.post("/sugestoes/{sugestao_id}/confirmar")
async def confirmar_sugestao(
    sugestao_id: int,
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    db: Session = SessionLocal()
    try:
        resultado = _revisar(db, sugestao_id, usuario.id, confirmado=True)
        casos = _casos_das_sugestoes(db, [sugestao_id])
        db.commit()
        _disparar_recalculo(casos)
        _avisar_agente([resultado], usuario.id)
        return resultado
    finally:
        db.close()


@router.post("/sugestoes/{sugestao_id}/rejeitar")
async def rejeitar_sugestao(
    sugestao_id: int,
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    db: Session = SessionLocal()
    try:
        resultado = _revisar(db, sugestao_id, usuario.id, confirmado=False)
        casos = _casos_das_sugestoes(db, [sugestao_id])
        db.commit()
        _disparar_recalculo(casos)
        _avisar_agente([resultado], usuario.id)
        return resultado
    finally:
        db.close()


@router.post("/sugestoes/{sugestao_id}/corrigir")
async def corrigir_sugestao(
    sugestao_id: int,
    produto_canonico_id: int = Body(..., embed=True),
    usuario: Usuario = Depends(usuario_atual_ativo),
):
    """
    Escolhe, para uma sugestão, um produto canônico diferente do sugerido
    pela IA (existente ou recém-criado via POST /canonicos). Vale para
    sugestão pendente, rejeitada ou já confirmada. O
    produto_canonico_sugerido_id da sugestão não muda -- só o
    produto_canonico_id do item passa a apontar para a escolha do usuário.
    """
    db: Session = SessionLocal()
    try:
        sugestao = db.get(SugestaoNormalizacao, sugestao_id)
        if sugestao is None:
            return {"status": "erro", "motivo": "sugestão não encontrada"}

        item = db.get(ItemNota, sugestao.item_nota_id)
        nota = db.get(Nota, item.nota_id)

        canonico_escolhido = db.get(ProdutoCanonico, produto_canonico_id)
        if canonico_escolhido is None or canonico_escolhido.cliente_caso_id != nota.cliente_caso_id:
            raise HTTPException(
                status_code=400,
                detail="produto_canonico_id inválido para o caso deste item",
            )

        resultado = _revisar(
            db,
            sugestao_id,
            usuario.id,
            confirmado=True,
            produto_canonico_override_id=produto_canonico_id,
        )
        db.commit()
        _disparar_recalculo([nota.cliente_caso_id])
        _avisar_agente([resultado], usuario.id)
        return resultado
    finally:
        db.close()
