"""
Trava por caso contra recálculos concorrentes da contagem
(app/workers/tasks.py::recalcular_contagem_caso).

Mesmo padrão de app/core/trava_normalizacao.py (chave no Redis com o task_id
dono e TTL, renovar/liberar por compare-and-set via Lua), com uma diferença:
quem não consegue a trava não espera nem falha, apenas marca o caso como
"sujo". O dono, ao terminar, consome a marca e recalcula de novo -- assim uma
confirmação de sugestão que chega durante um recálculo nunca fica de fora do
resultado final.
"""

import json
import logging
from datetime import datetime
from typing import Optional

import redis

from app.core.config import settings

# Um recálculo é uma passada em memória sobre os itens do caso, e a trava só é
# renovada ENTRE rodadas (a função do motor é uma chamada única, sem ponto
# para renovar no meio): o TTL precisa cobrir a rodada mais longa. 30 minutos
# cobrem casos com centenas de milhares de itens; se o worker morrer, a trava
# expira sozinha e o próximo disparo assume. Se ela expirar no meio do cálculo,
# a task confere antes de gravar (tasks._situacao_da_trava).
TTL_TRAVA = 1800
# A marca "sujo" só precisa sobreviver até o dono terminar.
TTL_SUJO = 3600

_SCRIPT_RENOVAR = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('expire', KEYS[1], ARGV[2])
end
return 0
"""

_SCRIPT_LIBERAR = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""

TTL_FALHA = 7 * 24 * 3600  # a tela mostra a última falha por até 7 dias

logger = logging.getLogger(__name__)

_redis: Optional[redis.Redis] = None


def _get_redis() -> redis.Redis:
    global _redis
    if _redis is None:
        _redis = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    return _redis


def _chave(cliente_caso_id: int) -> str:
    return f"contagem:caso:{cliente_caso_id}"


def _chave_sujo(cliente_caso_id: int) -> str:
    return f"contagem:sujo:{cliente_caso_id}"


def adquirir(cliente_caso_id: int, task_id: str) -> bool:
    """True se a trava foi obtida; False se já há recálculo em andamento."""
    return bool(_get_redis().set(_chave(cliente_caso_id), task_id, nx=True, ex=TTL_TRAVA))


def renovar(cliente_caso_id: int, task_id: str) -> bool:
    """Estende o TTL. False se a trava não pertence mais a `task_id`."""
    return bool(_get_redis().eval(_SCRIPT_RENOVAR, 1, _chave(cliente_caso_id), task_id, TTL_TRAVA))


def liberar(cliente_caso_id: int, task_id: str) -> None:
    _get_redis().eval(_SCRIPT_LIBERAR, 1, _chave(cliente_caso_id), task_id)


def marcar_sujo(cliente_caso_id: int) -> None:
    """Registra que chegou mudança enquanto outra execução calculava."""
    _get_redis().set(_chave_sujo(cliente_caso_id), "1", ex=TTL_SUJO)


def consumir_sujo(cliente_caso_id: int) -> bool:
    """Apaga a marca e diz se ela existia (DEL é atômico: só um consumidor
    vê True)."""
    return bool(_get_redis().delete(_chave_sujo(cliente_caso_id)))


def recalculo_pendente(cliente_caso_id: int) -> bool:
    """True se há recálculo em andamento (trava tomada) ou pendente (marca
    "sujo": mudança que chegou durante um cálculo). Fail-open: Redis fora do ar
    dá False, é só um aviso."""
    try:
        r = _get_redis()
        return bool(r.exists(_chave(cliente_caso_id)) or r.exists(_chave_sujo(cliente_caso_id)))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Contagem: não foi possível ler a trava do caso %s: %r", cliente_caso_id, exc)
        return False


def _chave_falha(cliente_caso_id: int) -> str:
    return f"contagem:falha:{cliente_caso_id}"


def registrar_falha(cliente_caso_id: int, texto: str) -> None:
    """Guarda a última falha do recálculo (texto + horário UTC) para a tela
    ler em GET /api/contagem/resumo. Fail-open: Redis fora do ar não pode
    mascarar a exceção original nem derrubar a task."""
    try:
        valor = json.dumps({"texto": texto[:500], "em": datetime.utcnow().isoformat()}, ensure_ascii=False)
        _get_redis().set(_chave_falha(cliente_caso_id), valor, ex=TTL_FALHA)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Contagem: não foi possível registrar a falha do caso %s: %r", cliente_caso_id, exc)


def limpar_falha(cliente_caso_id: int) -> None:
    """Apaga a falha registrada (chamada no próximo sucesso). Fail-open."""
    try:
        _get_redis().delete(_chave_falha(cliente_caso_id))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Contagem: não foi possível limpar a falha do caso %s: %r", cliente_caso_id, exc)


def ultima_falha(cliente_caso_id: int) -> Optional[dict]:
    """{"texto": str, "em": iso} da última falha ainda não superada por um
    sucesso, ou None (inclusive se o Redis estiver fora do ar)."""
    try:
        bruto = _get_redis().get(_chave_falha(cliente_caso_id))
        return json.loads(bruto) if bruto else None
    except Exception as exc:  # noqa: BLE001
        logger.warning("Contagem: não foi possível ler a falha do caso %s: %r", cliente_caso_id, exc)
        return None
