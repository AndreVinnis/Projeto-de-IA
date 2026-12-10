import logging

from celery import Celery
from celery.signals import worker_process_init, worker_ready

from app.core.config import settings

celery_app = Celery(
    "nfe_sistema",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="America/Sao_Paulo",
    enable_utc=True,
    # Evita que um worker prenda várias mensagens pré-buscadas que ficariam
    # travadas até o visibility_timeout se ele morrer no meio de uma delas.
    worker_prefetch_multiplier=1,
    # Redelivery mais rápido em caso de crash do worker (default do Redis é
    # 3600s) -- compatível com o tempo esperado de processar um XML/lote.
    broker_transport_options={"visibility_timeout": 1800},
)


_logger = logging.getLogger(__name__)


@worker_ready.connect
def _agendar_reprocessamentos_ao_subir(**_kwargs) -> None:
    """Ao subir, o worker enfileira os reprocessamentos do registro que ainda
    não rodaram. Nunca derruba o worker."""
    try:
        from app.workers.tasks import agendar_reprocessamentos_pendentes

        agendar_reprocessamentos_pendentes()
    except Exception:  # noqa: BLE001
        _logger.exception("Falha ao agendar reprocessamentos pendentes no boot do worker")
    finally:
        # Este handler roda no MainProcess, depois do fork do pool: a conexão
        # usada aqui voltaria ao pool do pai e filhos recriados a herdariam.
        try:
            from app.core.database import engine

            engine.dispose()
        except Exception:  # noqa: BLE001
            _logger.exception("Falha ao descartar o pool de conexões do MainProcess")


@worker_process_init.connect
def _descartar_conexoes_herdadas(**_kwargs) -> None:
    """Cada processo filho do pool recomeça sem as conexões do pai: o socket
    MySQL herdado no fork não pode ser compartilhado. `close=False` não fecha
    o socket (é do pai), só esquece."""
    from app.core.database import engine

    engine.dispose(close=False)
