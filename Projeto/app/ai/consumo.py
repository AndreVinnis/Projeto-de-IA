"""Consumo das APIs por execução, sem coleta fora da normalização."""

from contextvars import ContextVar, Token
from dataclasses import asdict, dataclass


@dataclass
class ConsumoNormalizacao:
    tentativas_claude: int = 0
    respostas_claude: int = 0
    tokens_entrada: int = 0
    tokens_saida: int = 0
    tokens_cache_criacao: int = 0
    tokens_cache_leitura: int = 0
    chamadas_embedding: int = 0
    textos_embedding: int = 0
    caracteres_embedding: int = 0
    descricoes_enviadas_ia: int = 0
    tentativas_embedding: int = 0
    chamadas_embedding_consulta: int = 0
    textos_embedding_consulta: int = 0
    chamadas_embedding_documento: int = 0
    textos_embedding_documento: int = 0

    def para_dict(self) -> dict[str, int]:
        return asdict(self)


_consumo: ContextVar[ConsumoNormalizacao | None] = ContextVar("consumo_normalizacao", default=None)


def iniciar() -> Token:
    return _consumo.set(ConsumoNormalizacao())


def atual() -> ConsumoNormalizacao | None:
    return _consumo.get()


def encerrar(token: Token) -> None:
    """Restaura o contexto anterior, inclusive em execuções aninhadas."""
    _consumo.reset(token)
