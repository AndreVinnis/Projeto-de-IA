# Agente de normalização (trabalho da disciplina de IA)

Atualizado em 10/12/2026. Este repositório é um clone do Fiscalis, usado para implementar o agente com
aprendizagem descrito no trabalho da disciplina de Inteligência Artificial (UEPB). O agente decide, item a
item, entre regra determinística e IA para sugerir o produto canônico, e aprende vocabulário com as sugestões
da IA aprovadas pelo advogado.

**Onde estamos:** R0, as rodadas da Frente 1, as duas rodadas da Frente 2 e
R1/R2 da Frente 3 estão implementadas. O agente coleta mapeamentos da IA,
propõe regras após confirmação humana e oferece prévia e revisão administrativa
do vocabulário. A rota de métricas é
`GET /api/agente/metricas?cliente_caso_id=...`, e o relatório por ciclo está no subcomando
`python -m app.scripts.medir_normalizacao agente --cliente-caso-id N`.

As rotas do vocabulário usam o prefixo `/api/agente`:

- `GET /vocabulario`: lista regras por caso e status.
- `POST /vocabulario`: cria uma proposta manual.
- `POST /vocabulario/{id}/previa`: calcula e grava a prévia da proposta.
- `POST /vocabulario/{id}/ativar`, `/rejeitar` e `/desativar`: revisa a regra; ativar
  recalcula a prévia e retorna conflito quando a regra contradiz um vínculo existente.

O fluxo automático e as travas de linha devem ser validados manualmente no Compose
do clone com MySQL antes de uso operacional.

## Nesta pasta

| Arquivo | Para que serve |
|---|---|
| [`escopo.md`](escopo.md) | Decisões fechadas, arquitetura do agente, modelo de dados, API, telas e avaliação. |
| [`divisao-do-trabalho.md`](divisao-do-trabalho.md) | As quatro frentes, a ordem (R0 antes de tudo) e as convenções da equipe. |
| [`rodadas/`](rodadas/) | O plano de cada rodada, um arquivo por rodada. |

## Relação com a normalização por regra

O agente parte do que já existe em [`../normalizacao/`](../normalizacao/README.md): o núcleo de triagem
(`app/contagem/triagem_nucleo.py`, que não é editado), o SIM exato e o roadmap de deploys. Ele faz, neste
clone, o papel das rodadas R4 a R6 e da "Etapa 2" (vocabulário), sem os portões P1 e P2 como bloqueio.
