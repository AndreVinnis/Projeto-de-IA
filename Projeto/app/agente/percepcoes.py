"""O que o agente percebe. Dados puros, sem I/O."""

from dataclasses import dataclass
from typing import Literal

from app.agente.aprendizagem import Mapeamento


@dataclass(frozen=True)
class UploadConcluido:
    cliente_caso_id: int
    lote_id: str


@dataclass(frozen=True)
class JanelaExpirou:
    cliente_caso_id: int
    marca: str


@dataclass(frozen=True)
class LoteTriado:
    cliente_caso_id: int
    ciclo_id: int | None
    chaves_pendentes: int
    itens_pendentes: int
    resolvidas_sim_exato: int
    resolvidas_vocabulario: int
    chaves_para_ia: int


@dataclass(frozen=True)
class RespostaIA:
    cliente_caso_id: int
    ciclo_id: int | None
    status: str
    sugestoes_ia: int
    chamadas_ia: int
    tokens_entrada: int
    tokens_saida: int
    tokens_cache_criacao: int
    tokens_cache_leitura: int


@dataclass(frozen=True)
class DecisaoSugestao:
    """Revisão humana de uma sugestão. "Corrigir" escolhendo o próprio
    canônico sugerido conta como `confirmada`."""

    cliente_caso_id: int
    sugestao_id: int
    origem: Literal["ia", "regra"]
    decisao: Literal["confirmada", "rejeitada", "corrigida"]
    canonico_sugerido_id: int
    canonico_escolhido_id: int | None
    descricao_original: str
    nome_canonico_sugerido: str
    mapeamentos: tuple[Mapeamento, ...]
    usuario_id: int


@dataclass(frozen=True)
class DecisaoRegra:
    cliente_caso_id: int
    regra_id: int
    decisao: Literal["ativar", "rejeitar", "desativar"]
    usuario_id: int
    motivo: str | None = None


Percepcao = UploadConcluido | JanelaExpirou | LoteTriado | RespostaIA | DecisaoSugestao | DecisaoRegra
