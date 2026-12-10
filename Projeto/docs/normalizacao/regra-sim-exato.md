# Regra do SIM exato, portões e alarme

A regra só sugere um canônico quando as decisões humanas do próprio caso apontam para ele sem ambiguidade.
Não usa histórico de outro caso nem vocabulário por produto (D2).

## As travas (D3)

Um item pendente com descrição d, marca m e NCM n vira SIM só se passar por todas:

| Trava | Exigência | Número em `itens_por_trava` |
|---|---|---|
| 1 | NCM com 8 dígitos e diferente de `00000000`. | `1` |
| 2 | A descrição tem uma palavra de identidade: 3 letras ou mais, fora das listas de palavras vazias, genéricas e de marca. | `2` |
| 3 | Existe histórico: itens de notas não canceladas do caso, com a mesma descrição normalizada, marca e NCM, já vinculados por um humano. | não contada como trava |
| 4 | Todo esse histórico aponta para um único canônico. | `4` |
| 5 | O canônico existe no caso e tem a mesma marca. | `5` |
| 6 | Não há rejeição dessa sugestão nem confirmação depois corrigida. | `6` |

O que não vira SIM cai em TALVEZ SIM, TALVEZ NÃO ou NÃO. Na Etapa 1 essas classes só são medidas.

Mesmo com SIM, a sugestão nasce PENDENTE, e a decisão continua sendo humana.

## Portões

**P1, para abrir o deploy 2** (medido com o script, sem gastar IA):

- SIM exato em pelo menos 20% das chaves pendentes.
- Consistência histórica de pelo menos 99%: grupos com 2 ou mais itens vinculados que apontam para um único
  canônico.

Abaixo de 20%, a cobertura medida do TALVEZ SIM decide a Etapa 2 (Q4).

**P2, para abrir o deploy 3** (medido na sombra, com revisões reais):

- Acerto do SIM de pelo menos 99% em pelo menos 100 decisões distintas revisadas.
- Acerto não menor que o da IA nos mesmos itens.
- Limite inferior de Wilson (95%, unilateral) de pelo menos 97%, o que dá cerca de 90 a 100 decisões
  distintas sem erro (Q2).
- As divergências são conferidas contra a evidência original.

Acerto é o canônico da primeira revisão igual ao previsto pela regra. Rejeição com o mesmo canônico sugerido
pela regra conta como erro.

## Alarme

Vale a partir da R5b, por caso, e é calculado nos dados (D13):

- **Janela:** as 100 decisões distintas de SIM revisadas mais recentes, depois do último rearme.
- **Erro:** sugestão rejeitada, ou corrigida para outro canônico.
- **Disparo:** erros acima de 1% da janela.
- **Efeito:** a task roda como sombra, e a confirmação simples das pendentes da regra é recusada. Corrigir e
  rejeitar continuam funcionando.
- **Rearme:** pelo script `rearmar_triagem.py`, com motivo escrito e o OK do Manoel (Q3).
