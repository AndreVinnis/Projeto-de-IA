"""Configuração do agente, lida de `settings` a cada chamada."""

from typing import Literal

from app.core.config import settings

Modo = Literal["desligado", "sombra", "ativo"]
Disparo = Literal["automatico", "manual"]


def modo() -> Modo:
    return settings.agente_modo


def disparo() -> Disparo:
    return settings.agente_disparo


def janela_segundos() -> int:
    return settings.agente_janela_segundos
