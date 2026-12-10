"""
Trava GLOBAL dos reprocessamentos de dados (app/reprocessamento/registro.py).

Uma execução por vez em todo o sistema: o escopo "todos" cobre todos os
casos, então não há granularidade menor que faça sentido. Mesmo padrão de
app/core/trava_contagem.py (SET NX com o task_id dono e TTL, renovar/liberar
por compare-and-set via Lua). O TTL é renovado a cada lote de notas; se o
worker morrer, a trava expira sozinha.
"""

import logging
from typing import Optional

import redis

from app.core.config import settings

TTL_TRAVA = 1800
CHAVE = "reprocessamento:global"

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

logger = logging.getLogger(__name__)

_redis: Optional[redis.Redis] = None


def _get_redis() -> redis.Redis:
    global _redis
    if _redis is None:
        _redis = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    return _redis


def adquirir(task_id: str) -> bool:
    """True se a trava foi obtida; False se já há reprocessamento em andamento."""
    return bool(_get_redis().set(CHAVE, task_id, nx=True, ex=TTL_TRAVA))


def renovar(task_id: str) -> bool:
    """Estende o TTL. False se a trava não pertence mais a `task_id`."""
    return bool(_get_redis().eval(_SCRIPT_RENOVAR, 1, CHAVE, task_id, TTL_TRAVA))


def liberar(task_id: str) -> None:
    _get_redis().eval(_SCRIPT_LIBERAR, 1, CHAVE, task_id)


def em_andamento() -> bool:
    """True se a trava está ocupada. Redis fora do ar conta como livre
    (fail-open, igual ao resto das travas)."""
    try:
        return bool(_get_redis().exists(CHAVE))
    except Exception as exc:  # noqa: BLE001
        logger.warning("Reprocessamento: não foi possível ler a trava: %r", exc)
        return False


def livre_confirmada() -> bool:
    """True só quando o Redis responde e a trava está livre. Ao contrário de
    `em_andamento`, Redis fora do ar NÃO conta como livre: quem marca execução
    como órfã não pode concluir isso de uma leitura que falhou, já que a task
    roda sem trava (fail-open) quando o Redis cai."""
    try:
        return not _get_redis().exists(CHAVE)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Reprocessamento: não foi possível ler a trava: %r", exc)
        return False
