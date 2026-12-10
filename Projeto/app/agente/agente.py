"""Programa do agente: percepção + estado -> ações. Sem I/O."""

from app.agente.acoes import Acao
from app.agente.acoes import Esperar, FecharLote
from app.agente.estado import EstadoAgente
from app.agente.percepcoes import JanelaExpirou, Percepcao, UploadConcluido


class AgenteNormalizacao:
    def __init__(self, estado: EstadoAgente):
        self.estado = estado

    def passo(self, percepcao: Percepcao) -> list[Acao]:
        if self.estado.modo == "desligado" or self.estado.disparo == "manual":
            return []

        if isinstance(percepcao, UploadConcluido):
            if self.estado.marca_janela is None:
                return []
            return [
                Esperar(
                    percepcao.cliente_caso_id,
                    self.estado.janela_segundos,
                    self.estado.marca_janela,
                )
            ]

        if isinstance(percepcao, JanelaExpirou):
            if percepcao.marca != self.estado.marca_janela:
                return []
            if self.estado.uploads_em_andamento:
                return []
            if self.estado.normalizacao_em_andamento:
                return [
                    Esperar(
                        percepcao.cliente_caso_id,
                        self.estado.janela_segundos,
                        percepcao.marca,
                    )
                ]
            return [FecharLote(percepcao.cliente_caso_id)]

        return []
