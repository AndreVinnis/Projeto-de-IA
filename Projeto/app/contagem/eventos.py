"""
Códigos de evento de NF-e que importam para a contagem, e a regra "evento
registrado". Lógica pura (sem banco, sem IA).

Os conjuntos são nacionais (MOC/Ajuste SINIEF), não de um cliente. Os tipos
são texto de 6 dígitos, como ficam em `eventos_nfe.tipo_evento`.

- TIPOS_PASSAGEM: o posto fiscal registrou a passagem da mercadoria.
- PARES_EVIDENCIA: evidência de transporte/entrega -> evento que a anula
  (CT-e cancelado, MDF-e cancelado, comprovante de entrega cancelado).
- TIPOS_CANCELAMENTO: eventos que cancelam a nota (110111 e 110112, este o
  cancelamento por substituição).
- TIPOS_OPERACAO_NEGADA: manifestações do destinatário que negam a operação.

`evento_registrado(cstat, tp_amb)` diz se o Sefaz efetivamente registrou o
evento em produção. Só um evento registrado tem efeito sobre a nota.
"""

from dataclasses import dataclass
from typing import Iterable, Optional

# cStat do retEvento que contam como "o Sefaz efetivamente registrou o
# evento": 135 registrado e vinculado, 136 registrado não vinculado, 155
# cancelamento homologado fora de prazo. Um evento sem <retEvento> (só o
# pedido) ou com cStat de rejeição fica de fora -- é o que impede um pedido
# de cancelamento não homologado de cancelar a nota.
CSTAT_EVENTO_REGISTRADO = {"135", "136", "155"}

# Ambiente de produção do Sefaz -- evento de homologação (tpAmb=2) nunca
# pode alterar uma nota real, mesmo que a chave de acesso combine.
TP_AMB_PRODUCAO = "1"

TIPOS_PASSAGEM = {"610500", "610510", "610514", "610550", "610552", "610554", "510630"}

# evidência de transporte/entrega -> evento que a anula
PARES_EVIDENCIA: dict[str, str] = {
    "610600": "610601",  # CT-e / CT-e cancelado
    "610610": "610611",  # MDF-e / MDF-e cancelado
    "610614": "610615",  # MDF-e com CT-e / cancelado
    "110130": "110131",  # comprovante de entrega da NF-e / cancelado
    "610130": "610131",  # comprovante de entrega do CT-e / cancelado
}
TIPOS_EVIDENCIA = set(PARES_EVIDENCIA)
TIPOS_ANULACAO = set(PARES_EVIDENCIA.values())

TIPOS_CANCELAMENTO = {"110111", "110112"}

TIPOS_OPERACAO_NEGADA: dict[str, str] = {
    "210240": "operação não realizada",
    "210220": "desconhecimento da operação",
}


def evento_registrado(cstat: Optional[str], tp_amb: Optional[str]) -> bool:
    """True se o Sefaz registrou o evento (cStat 135/136/155) em produção."""
    return cstat in CSTAT_EVENTO_REGISTRADO and tp_amb == TP_AMB_PRODUCAO


@dataclass(frozen=True)
class EventoResumo:
    """O mínimo de um evento para decidir passagem, transporte e anulação."""

    tipo: str
    protocolo: str = ""
    chave_documento: str = ""
    cstat: str = ""
    tp_amb: Optional[str] = None

    @property
    def descricao(self) -> str:
        return f"evento {self.tipo}, protocolo {self.protocolo or 'sem protocolo'}"


def evidencias_nao_anuladas(eventos: Iterable[EventoResumo]) -> list[EventoResumo]:
    """Eventos de evidência de transporte/entrega (PARES_EVIDENCIA) que não
    foram anulados, entre os eventos de UMA chave de nota.

    Um evento de anulação cancela a evidência do MESMO documento (mesma
    `chave_documento`); anulação de outro documento não anula. Sem chave
    (evento antigo, ainda não reprocessado), o pareamento é por contagem
    dentro do par: anulações sem chave >= evidências que sobraram = nenhuma
    evidência. Uma anulação COM chave que não casa com nenhuma evidência com
    chave também pareia (uma a uma) com as evidências sem chave, mas nunca com
    uma evidência de outro documento que tenha chave."""
    eventos = list(eventos)
    restantes: list[EventoResumo] = []
    for tipo_evidencia, tipo_anulacao in PARES_EVIDENCIA.items():
        evidencias = [e for e in eventos if e.tipo == tipo_evidencia]
        anulacoes = [e for e in eventos if e.tipo == tipo_anulacao]
        if not evidencias:
            continue
        chaves_anuladas = {a.chave_documento for a in anulacoes if a.chave_documento}
        chaves_evidencias = {e.chave_documento for e in evidencias if e.chave_documento}
        sem_par_por_chave = [e for e in evidencias if not (e.chave_documento and e.chave_documento in chaves_anuladas)]
        com_chave = [e for e in sem_par_por_chave if e.chave_documento]
        sem_chave = [e for e in sem_par_por_chave if not e.chave_documento]
        anulacoes_orfas = sum(1 for a in anulacoes if a.chave_documento and a.chave_documento not in chaves_evidencias)
        sem_chave = sem_chave[anulacoes_orfas:]
        anulacoes_livres = sum(1 for a in anulacoes if not a.chave_documento)
        if anulacoes_livres >= len(com_chave) + len(sem_chave):
            continue
        restantes.extend(com_chave + sem_chave)
    return restantes


def evidencia_de_transporte(eventos: Iterable[EventoResumo]) -> Optional[EventoResumo]:
    """Primeiro evento que prova passagem, transporte ou entrega da chave:
    uma passagem de posto fiscal (TIPOS_PASSAGEM) ou uma evidência não
    anulada (`evidencias_nao_anuladas`). None se não houver."""
    eventos = list(eventos)
    for e in eventos:
        if e.tipo in TIPOS_PASSAGEM:
            return e
    restantes = evidencias_nao_anuladas(eventos)
    return restantes[0] if restantes else None
