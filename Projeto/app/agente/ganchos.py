"""
Único módulo do agente que o código existente importa.

Em `AGENTE_MODO=desligado` todo gancho é neutro. Fora dele, uma falha aqui é
logada e engolida (o agente não pode derrubar o upload, a normalização nem a
revisão), com exceção do congelamento da primeira revisão, que faz parte da
transação da revisão. Não importar app.workers.tasks no topo (ele importa este
módulo).
"""

import json
import logging
from collections.abc import Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import datetime
from functools import wraps

from sqlalchemy.orm import Session

from app.agente import config
from app.agente import atuadores as atuadores_agente
from app.agente.agente import AgenteNormalizacao
from app.agente.estado import carregar_estado
from app.agente.percepcoes import JanelaExpirou, UploadConcluido
from app.agente import janela
from app.core.database import SessionLocal
from app.models.models import CicloAgente, SugestaoNormalizacao

logger = logging.getLogger(__name__)

# Contadores que a triagem devolve e o ciclo grava com o mesmo nome.
CONTADORES_TRIAGEM = ("resolvidas_sim_exato", "resolvidas_vocabulario", "sugestoes_regra", "enviadas_ia")


@dataclass(frozen=True)
class ResultadoGanchoTriagem:
    itens_por_chave: dict[str, list[int]]  # o que segue para a IA
    # colunas extras da sugestão, por item (previsão em sombra, ciclo_id)
    campos_por_item: dict[int, dict[str, object]] = field(default_factory=dict)
    contadores: dict[str, int] = field(default_factory=dict)  # CONTADORES_TRIAGEM


def _gancho(neutro: Callable[..., object]):
    """`neutro` recebe os mesmos argumentos do gancho e devolve o valor usado
    em `desligado` ou quando o gancho falha."""

    def decorar(funcao):
        @wraps(funcao)
        def envolvida(*args, **kwargs):
            if config.modo() == "desligado":
                return neutro(*args, **kwargs)
            try:
                return funcao(*args, **kwargs)
            except Exception:  # noqa: BLE001
                logger.exception("Agente: falha no gancho %s", funcao.__name__)
                return neutro(*args, **kwargs)

        return envolvida

    return decorar


def _nada(*args, **kwargs) -> None:
    return None


def _sem_campos(*args, **kwargs) -> dict:
    return {}


def _sem_triagem(db, cliente_caso_id, ciclo_id, itens_por_chave, *args, **kwargs) -> ResultadoGanchoTriagem:
    """Tudo vai à IA. Com ciclo, cada item ainda leva o `ciclo_id`, para o
    ciclo não perder as sugestões da IA."""
    campos = {}
    if ciclo_id is not None:
        campos = {i: {"ciclo_id": ciclo_id} for ids in itens_por_chave.values() for i in ids}
    return ResultadoGanchoTriagem(itens_por_chave=itens_por_chave, campos_por_item=campos)


# Colunas da SugestaoNormalizacao que um gancho pode preencher na sugestão da
# IA, com o tamanho das de texto curto.
_TAMANHOS_CAMPOS = {"classe_triagem": 12, "motivo_triagem": 500}
_CAMPOS_JSON = ("regras_aplicadas", "mapeamentos_ia")
_CAMPOS_PERMITIDOS = (*_TAMANHOS_CAMPOS, *_CAMPOS_JSON, "canonico_previsto_id", "ciclo_id")


def campos_validos(campos: dict, canonicos: Collection[int]) -> dict:
    """
    Filtra o que os ganchos devolveram antes de entrar no INSERT do lote, que já
    pagou a chamada à IA: um campo extra não pode derrubá-lo. Coluna fora da
    lista sai, texto é cortado, lista vira JSON e a previsão de um canônico que
    não existe mais (transferido durante a execução) é descartada.
    """
    validos = {}
    for nome, valor in campos.items():
        if nome not in _CAMPOS_PERMITIDOS:
            logger.warning("Agente: campo %r ignorado na sugestão", nome)
            continue
        if nome == "canonico_previsto_id" and valor not in canonicos:
            continue
        if nome in _TAMANHOS_CAMPOS and valor is not None:
            valor = str(valor)[: _TAMANHOS_CAMPOS[nome]]
        if nome in _CAMPOS_JSON and valor is not None and not isinstance(valor, str):
            valor = json.dumps(valor, ensure_ascii=False, default=str)
        validos[nome] = valor
    return validos


@_gancho(_nada)
def ao_concluir_upload(cliente_caso_id: int, lote_id: str) -> None:
    """Abre ou renova a janela automática após o último arquivo do lote."""
    if config.disparo() == "manual":
        return None
    marca = janela.nova_marca()
    with SessionLocal() as db:
        estado = replace(carregar_estado(db, cliente_caso_id), marca_janela=marca)
        acoes = AgenteNormalizacao(estado).passo(UploadConcluido(cliente_caso_id, lote_id))
        atuadores_agente.executar(db, acoes)
    # A marca só vale depois do agendamento: se algo falhar antes, a janela
    # anterior continua de pé e ainda fecha o lote.
    janela.gravar(cliente_caso_id, marca)


@_gancho(_nada)
def ao_expirar_janela(cliente_caso_id: int, marca: str) -> None:
    """Revalida a marca e executa as ações da janela na sessão do worker."""
    with SessionLocal() as db:
        estado = carregar_estado(db, cliente_caso_id)
        acoes = AgenteNormalizacao(estado).passo(JanelaExpirou(cliente_caso_id, marca))
        atuadores_agente.executar(db, acoes)


@_gancho(_nada)
def iniciar_ciclo(cliente_caso_id: int, task_id: str | None, disparo: str) -> int | None:
    with SessionLocal() as db:
        ciclo = CicloAgente(
            cliente_caso_id=cliente_caso_id,
            modo=config.modo(),
            disparo=disparo,
            task_id=task_id,
        )
        db.add(ciclo)
        db.commit()
        return ciclo.id


@_gancho(_nada)
def encerrar_ciclo(ciclo_id: int | None, resultado: dict) -> None:
    if ciclo_id is None:
        return
    consumo = resultado.get("consumo") or {}
    status = resultado["status"]
    # Com filtro por nome, o ciclo conta só os itens aprovados (as chaves
    # também são só as aprovadas).
    itens = resultado.get("itens_aprovados_filtro", resultado.get("itens_pendentes", 0))
    if status == "ok" and not itens:
        status = "vazio"
    with SessionLocal() as db:
        ciclo = db.get(CicloAgente, ciclo_id)
        if ciclo is None:  # caso excluído durante a execução
            return
        ciclo.encerrado_em = datetime.utcnow()
        ciclo.status = status
        ciclo.itens_pendentes = itens
        for campo in ("chaves_pendentes", *CONTADORES_TRIAGEM):
            setattr(ciclo, campo, resultado.get(campo, 0))
        ciclo.sugestoes_ia = resultado.get("sugestoes_criadas", 0)
        ciclo.chamadas_ia = consumo.get("tentativas_claude", 0)
        for campo in ("tokens_entrada", "tokens_saida", "tokens_cache_criacao", "tokens_cache_leitura"):
            setattr(ciclo, campo, consumo.get(campo, 0))
        db.commit()


def triar_pendentes(
    db: Session,
    cliente_caso_id: int,
    ciclo_id: int | None,
    itens_por_chave: dict[str, list[int]],
    dados_por_chave: dict[str, dict],
    verificar_trava: Callable[[], None],
) -> ResultadoGanchoTriagem:
    """
    Recebe a sessão do worker sem escrita pendente. Quem grava commita aqui,
    chamando `verificar_trava()` antes do commit (levanta quando a trava do caso
    foi perdida, e essa exceção chega ao worker). Qualquer outra falha faz
    rollback e manda tudo para a IA.

    `dados_por_chave` traz os dados só do PRIMEIRO item de cada chave, e a chave
    não inclui o NCM: a triagem é por item, então relê cada item pelo `db`.
    """
    argumentos = (db, cliente_caso_id, ciclo_id, itens_por_chave)
    if config.modo() == "desligado":
        return _sem_triagem(*argumentos)

    trava_perdida: list[Exception] = []

    def _verificar() -> None:
        try:
            verificar_trava()
        except Exception as exc:
            trava_perdida.append(exc)
            raise

    try:
        return _triar(*argumentos, dados_por_chave, _verificar)
    except Exception:  # noqa: BLE001
        # Sem o rollback, um flush que falhou deixa a sessão do worker inútil.
        db.rollback()
        if trava_perdida:
            raise trava_perdida[0]
        logger.exception("Agente: falha na triagem do caso %s", cliente_caso_id)
        return _sem_triagem(*argumentos)


def _triar(db, cliente_caso_id, ciclo_id, itens_por_chave, dados_por_chave, verificar_trava) -> ResultadoGanchoTriagem:
    """Frente 2 implementa aqui."""
    return _sem_triagem(db, cliente_caso_id, ciclo_id, itens_por_chave)


@_gancho(_sem_campos)
def campos_da_resposta(sugestao_ia: object) -> dict:
    """Frente 3: colunas extras da SugestaoNormalizacao vindas da resposta."""
    return {}


def ao_primeira_revisao(sugestao: SugestaoNormalizacao, canonico_id: int | None) -> None:
    """Frente 1. Roda dentro da transação da revisão, então NÃO é fail-open.
    Só é chamado quando a sugestão estava PENDENTE (correção posterior não é
    primeira revisão). `canonico_id` é None na rejeição."""
    if config.modo() == "desligado":
        return None
    from app.agente.critico import congelar_primeira_revisao

    congelar_primeira_revisao(sugestao, canonico_id, datetime.utcnow())


@_gancho(_nada)
def ao_revisar(sugestao_ids: list[int], usuario_id: int) -> None:
    """Frente 3. Chamado depois do commit, só com as revisões que valeram."""
