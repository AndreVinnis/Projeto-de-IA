# Etapas do roadmap

São três deploys separados por dois portões, depois a R7 no notas-sefaz. A Etapa 2 ainda não foi planejada.
Os critérios dos portões estão em [`regra-sim-exato.md`](regra-sim-exato.md).

## Deploy 1: medir (pronto, no `main` pelo PR #62, ainda fora do `prod`)

| Rodada | Commit | O que entrega |
|---|---|---|
| R1 | `bbc5ffc` | Busca por palavras em qualquer ordem na aba Sugestões da IA. |
| R2 | `ca29ce4` | Log de auditoria por execução da normalização, com chamadas e tokens. |
| R2b | `d8e8692` | Cache do prompt fixo e resposta da IA sem eco da descrição (economia de tokens). |
| R2c | `68ee95d` | Medição refinada e o script `medir_normalizacao consumo`, por caso. |
| R2e | `746bb5d` | Rótulo e resumo legível da normalização na tela de auditoria. |
| Docs | `2a48c8b` | Ajuda do script: a soma é por tentativa e a data é em UTC. |
| Fix | `c9e6434` | Execução interrompida por `BaseException` registra o status no log. |
| R2d | `a84f2e9` | A revisão de sugestões trava o item, e a releitura do worker renova o snapshot (testado em MySQL local, 9 cenários). |
| R3a-1 | `6bce82a` | Golden da normalização de texto e da chave de nome, para provar que a refatoração seguinte não muda nada. |
| R3a-2 | `2f3739f` | Núcleo comum `triagem_nucleo.py`, refatoração pura com o golden intacto. |
| R3b | `7861111` | Regra do SIM exato no núcleo v2, adaptador `app/contagem/triagem.py` e os subcomandos `estimar` e `consistencia`. |

São 11 commits sem migration própria. Em 31/10/2026 a branch recebeu o merge de `origin/main` (PR #58 e #59),
que traz a migration `e4b8d2f6a1c3`, então o deploy para `prod` deixa de ser sem migration. Depois do merge, a
suíte deu 3777 testes verdes, e o `tsc` e o build do React passaram.

No merge, os itens que a IA já marcou como sem sugestão (`ia_sem_sugestao_em`) passaram a sair de
`filtrar_pendentes`. Isso vale para o worker e também para o `estimar`, que mede o P1 só sobre as chaves que
iriam de fato à IA. O catálogo segue o cache do PR #59 (prefixo estável cacheado). A R2b cacheava só system e
tools.

Próximo passo: [subir e validar](deploy-e-validacao.md).

## Deploy 2: observar em sombra (depende do P1)

| Rodada | Risco | O que entrega |
|---|---|---|
| R4 | alto, **com migration** | Oito colunas em `sugestoes_normalizacao`: a origem (IA ou regra), a previsão da triagem e o resultado da primeira revisão humana, congelados e nunca reescritos. O downgrade recusa se já houver sugestão da regra. |
| R5a | crítico | Variável `NORMALIZACAO_TRIAGEM` (`desligada`, `sombra` ou `sim`, padrão `desligada`). Em sombra, o worker classifica cada pendente e grava a observação, mas tudo continua indo à IA. Falha da triagem não interrompe a IA. |

Neste deploy o Manoel revisa as sugestões normalmente. Cada revisão vira evidência para o P2.

## Deploy 3: ligar (depende do P2)

| Rodada | Risco | O que entrega |
|---|---|---|
| R5b | crítico | No modo `sim`, o item em SIM exato vira sugestão PENDENTE da regra, sem IA. A confirmação simples revalida as travas, e entra o [alarme](regra-sim-exato.md#alarme). |
| R6 | normal | Tela de Sugestões com selo "Regra" ou "IA", o motivo da regra, o filtro por origem e o aviso de item já vinculado. |

## R7: notas-sefaz

Copia o núcleo na versão vigente (hoje a "2") e o golden para o notas-sefaz. Não pode mudar total nem lista
de itens do robô. Será refeita a cada versão nova do núcleo.

## Etapa 2 (não planejada)

TALVEZ SIM ativo, segunda passada e aprovação agrupada por descrição, esta com prioridade (Q6). Só entra com
os dados da Etapa 1 e com a R2d em produção. O parecer sobre o vocabulário que o robô aprenderia está em
`planos/normalizacao-regex/PARECER-VOCABULARIO.md`.
