# R5-F4: dados de teste e roteiro de avaliação

Atualizado em 20/12/2026. Sem migration e sem mudança no código do agente.

## Dados (tarefa 2)

Não havia XMLs reais autorizados, e o `lote_teste_1000` do repositório tem só 12 descrições, todas completas, o
que não ensina vocabulário a ninguém. Por isso o conjunto da avaliação é **sintético**, gerado por
`tests/gerar_lote_avaliacao.py` (semente fixa, reproduzível):

- 146 notas em 3 lotes (`tests/fixtures/avaliacao_agente/lote_1..3`, uma por período: ago, set e out/2026),
  40 produtos de frios, carnes e laticínios com marcas que o sistema reconhece (`app/contagem/marca.py`).
- CNPJs, razões sociais e chaves de acesso são inventados (chaves únicas de 44 dígitos, `2608`, `2609`, `2610`
  no AAMM). Não existe dado real, então não há o que anonimizar.
- O desenho força a aprendizagem: no lote 1 um fornecedor escreve o nome completo e outro escreve abreviado
  (a IA expande, e as primeiras regras nascem). No lote 2 um terceiro fornecedor escreve tudo abreviado
  (o vocabulário do lote 1 pode cobrir), mais produtos novos e repetições. No lote 3, estilos parciais de
  abreviação, produtos novos e repetições.
- `verdade.json` é o gabarito (descrição → produto esperado, e as abreviações corretas).
- `python tests/gerar_lote_avaliacao.py --verificar` imprime, sem banco nem IA, o **teto** de cobertura por
  vocabulário (todas as regras corretas ativas). Não é medida do agente.

Limitação para o relatório: dado sintético mostra o mecanismo funcionando, não a cobertura que um caso real teria.

## Roteiro (tarefa 3)

`python -m app.scripts.avaliar_agente` (cliente HTTP, biblioteca padrão) roda contra qualquer ambiente:
`caso`, `enviar --lote N`, `normalizar`, `revisar`, `regras`. A revisão é automática, pelo gabarito, e igual nos
dois ambientes. Depois de cada rodada, `medir_normalizacao agente --cliente-caso-id N` no container.

1. Ambiente do agente (`AGENTE_MODO=ativo`, `AGENTE_DISPARO=manual`): lote 1 → normalizar → revisar → regras →
   lote 2 → normalizar → revisar → regras → lote 3 → normalizar → revisar → regras.
2. Linha de base "só IA" (`AGENTE_MODO=sombra`, banco próprio): os mesmos passos, mesmos XMLs, mesmo revisor.
   Em sombra a previsão da regra é gravada, mas todos os itens vão à IA.

## Critérios de pronto

- [x] Gerador determinístico, 146 notas lidas sem erro pelo parser, chaves únicas, marcas reconhecidas.
- [ ] Execução real nos dois ambientes (R6-F4 e R7-F4). Depende do Docker, das chaves de API e de um administrador.
- [ ] Um commit: `Tooling: gerador e lotes sintéticos para a avaliação do agente (R5-F4)` e outro para o roteiro.

## Dados da apresentação (20/12/2026)

Além do conjunto da avaliação, a demonstração nasce com histórico pronto, para a apresentação abrir com o
agente "já treinado":

- A migration `c8a3e5f1d7b4` e o `garantir_demonstracao` (a cada início da `api`) chamam
  `app/scripts/semear_demonstracao.py`: 16 canônicos, 100 notas com itens já vinculados (dados de
  `app/scripts/dados_demonstracao.py`, chaves `352611...`) e as regras de vocabulário ativas (todas as abreviações
  do histórico, menos `ITAL`). Idempotente; usa SQL direto para não depender do modelo de amanhã.
- `Projeto/notas_apresentacao/` traz 20 XMLs para enviar ao vivo (`tests/gerar_notas_apresentacao.py`): 24 itens
  resolvidos por regra (8 por SIM exato, 16 pelo vocabulário) e 16 que vão à IA. `esperado.json` e `LEIAME.md` na pasta.
  `python tests/gerar_notas_apresentacao.py --verificar` confere o desfecho de cada item contra o elemento de desempenho.
- Quem já aplicou a revisão `c8a3e5f1d7b4` antes desta mudança não a reexecuta, mas o `garantir_demonstracao`
  completa o histórico no próximo início da `api`.
- O histórico muda a linha de base da avaliação do agente (mesmo caso): rodar a avaliação formal em banco limpo.
