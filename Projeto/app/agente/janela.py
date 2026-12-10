"""Marca da janela de espera de cada caso, no Redis."""

import redis
from uuid import uuid4

from app.core.config import settings

TTL_JANELA = 24 * 60 * 60
_redis: redis.Redis | None = None


def _get_redis() -> redis.Redis:
    global _redis
    if _redis is None:
        _redis = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    return _redis


def _chave(cliente_caso_id: int) -> str:
    return f"agente:janela:{cliente_caso_id}"


def nova_marca() -> str:
    return uuid4().hex


def gravar(cliente_caso_id: int, marca: str) -> None:
    """Torna `marca` a atual do caso."""
    _get_redis().set(_chave(cliente_caso_id), marca, ex=TTL_JANELA)


def registrar(cliente_caso_id: int) -> str:
    """Grava uma marca nova para o caso e a devolve."""
    marca = nova_marca()
    gravar(cliente_caso_id, marca)
    return marca


def marca_atual(cliente_caso_id: int) -> str | None:
    return _get_redis().get(_chave(cliente_caso_id))
