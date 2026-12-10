"""
Registro do uso de tokens das chamadas ao Claude.

Serve para enxergar o gasto (entrada, saída, escrita e leitura de cache) nos
logs do worker e da API, e para avisar quando a resposta foi cortada por
max_tokens (vira erro de Pydantic e queima as tentativas do lote).
"""

import logging

logger = logging.getLogger(__name__)


def registrar_uso(chamada: str, response) -> None:
    """Loga o uso da resposta. Nunca levanta: lê tudo com getattr defensivo
    (os mocks dos testes podem não ter `usage`)."""
    try:
        usage = getattr(response, "usage", None)
        stop_reason = getattr(response, "stop_reason", None)
        logger.info(
            "Uso Anthropic [%s]: modelo=%s stop_reason=%s input_tokens=%s "
            "cache_creation_input_tokens=%s cache_read_input_tokens=%s output_tokens=%s",
            chamada,
            getattr(response, "model", None),
            stop_reason,
            getattr(usage, "input_tokens", None),
            getattr(usage, "cache_creation_input_tokens", None),
            getattr(usage, "cache_read_input_tokens", None),
            getattr(usage, "output_tokens", None),
        )
        if stop_reason == "max_tokens":
            logger.warning(
                "Resposta da IA [%s] cortada por max_tokens: o JSON pode vir incompleto.",
                chamada,
            )
    except Exception:  # pragma: no cover - log nunca pode derrubar a chamada
        logger.exception("Falha ao registrar o uso da Anthropic [%s]", chamada)
