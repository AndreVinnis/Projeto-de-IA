"""Programa do agente: percepção + estado -> ações. Sem I/O."""

from app.agente.acoes import Acao
from app.agente.estado import EstadoAgente
from app.agente.percepcoes import Percepcao


class AgenteNormalizacao:
    def __init__(self, estado: EstadoAgente):
        self.estado = estado

    def passo(self, percepcao: Percepcao) -> list[Acao]:
        raise NotImplementedError("Frente 1")
