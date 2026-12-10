# Agente de normalização (trabalho da disciplina de IA)

Atualizado em 10/12/2026. Este repositório é um clone do Fiscalis, usado para implementar o agente com
aprendizagem descrito no trabalho da disciplina de Inteligência Artificial (UEPB). O agente decide, item a
item, entre regra determinística e IA para sugerir o produto canônico, e aprende vocabulário com as sugestões
da IA aprovadas pelo advogado.

**Onde estamos:** escopo e divisão do trabalho fechados, plano da R0 escrito em
[`rodadas/R0-contratos.md`](rodadas/R0-contratos.md). Próximo passo: a equipe revisar o plano e executar a R0.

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
