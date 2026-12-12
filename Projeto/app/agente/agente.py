"""Programa do agente: percepção + estado -> ações. Sem I/O."""

from app.agente.acoes import (
    Acao, AtivarRegra, DesativarRegra, Esperar, FecharLote, ProporRegra,
    RejeitarRegra,
)
from app.agente.aprendizagem import filtrar_candidatas
from app.agente.estado import EstadoAgente
from app.agente.percepcoes import DecisaoRegra, DecisaoSugestao, JanelaExpirou, Percepcao, UploadConcluido
from app.contagem.marca import MARCAS_CONHECIDAS

_TERMOS_DE_MARCA = tuple(
    termo for nome, aliases in MARCAS_CONHECIDAS.items() for termo in (nome, *aliases)
)


class AgenteNormalizacao:
    def __init__(self, estado: EstadoAgente):
        self.estado = estado

    def passo(self, percepcao: Percepcao) -> list[Acao]:
        if self.estado.modo == "desligado" and not isinstance(percepcao, DecisaoRegra):
            return []

        if isinstance(percepcao, UploadConcluido):
            if self.estado.disparo == "manual":
                return []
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
            if self.estado.disparo == "manual":
                return []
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
            return [FecharLote(percepcao.cliente_caso_id, percepcao.marca)]

        if isinstance(percepcao, DecisaoSugestao):
            if percepcao.origem != "ia" or percepcao.decisao != "confirmada":
                return []
            candidatas = filtrar_candidatas(
                percepcao.mapeamentos,
                percepcao.descricao_original,
                percepcao.nome_canonico_sugerido,
                self.estado.pares_conhecidos,
                _TERMOS_DE_MARCA,
            )
            return [
                ProporRegra(
                    percepcao.cliente_caso_id,
                    candidata.termo_origem,
                    candidata.termo_destino,
                    percepcao.sugestao_id,
                )
                for candidata in candidatas
            ]

        if isinstance(percepcao, DecisaoRegra):
            if percepcao.decisao == "ativar":
                return [AtivarRegra(percepcao.regra_id, percepcao.usuario_id)]
            if percepcao.decisao == "rejeitar":
                return [RejeitarRegra(percepcao.regra_id, percepcao.usuario_id, percepcao.motivo or "")]
            if percepcao.decisao == "desativar":
                return [DesativarRegra(percepcao.regra_id, percepcao.usuario_id)]

        return []
