# Merge de `origin/main` na normalização por regra

Feito em 31/10/2026 na branch `feat/normalizacao-regex`, a partir do HEAD `47190c2`. O merge trouxe o PR #58
(logo nova) e o PR #59 (`feat/reducao-custo-ia`). Esta página registra o que conflitou, o que foi decidido e
como o código ficou.

## Por que o merge foi necessário

A branch nasceu de `origin/prod` (PR #57, `57a8f00`). Enquanto ela andava, o `main` recebeu o PR #59, que mexe
nos mesmos pontos da normalização: cache do prompt, eco da descrição, releitura dos pendentes e retorno da
task. O plano do deploy 1 era abrir o PR para `main`, e o PR não teria como entrar sem resolver isso.

Foi escolhido merge em vez de rebase. O rebase reaplicaria os 11 commits um a um, e cinco deles (`ca29ce4`,
`d8e8692`, `68ee95d`, `c9e6434`, `a84f2e9`) tocam os arquivos em conflito. Seriam umas cinco paradas,
resolvendo estados intermediários que ninguém testaria, e a branch já publicada exigiria `push --force`. O
merge resolve tudo uma vez, no estado final, sem reescrever o histórico.

## Conflitos que o Git acusou

Foram 3 arquivos e 7 trechos.

### `app/ai/normalizador_produtos.py`

| Ponto | Antes, na branch | Antes, no `main` | Depois do merge |
|---|---|---|---|
| Imports | `from app.ai.consumo import atual` | `from app.ai.uso_anthropic import registrar_uso` | Os dois. |
| Mensagem do usuário | Texto simples montado na própria função (`user_message`). | Lista de blocos de `_montar_blocos_usuario`, com o catálogo estável cacheado. | A do `main`. Os contadores de consumo da branch continuam antes da chamada. |
| `cache_control` no system | Feito pela R2b. | Feito pelo PR #59. | Um só, com o comentário do `main`. |

### `app/workers/tasks.py`

| Ponto | Antes, na branch | Antes, no `main` | Depois do merge |
|---|---|---|---|
| Releitura no início do lote | `filtrar_pendentes` com rollback para renovar o snapshot, contando `itens_ja_resolvidos`. | Relia só "já tem sugestão" e somava à parte os itens com `ia_sem_sugestao_em`. | A da branch. O filtro das marcas foi para dentro de `filtrar_pendentes`, e a soma à parte saiu. |
| Assinatura de `_normalizar_produtos_pendentes` | Sem `repetir_sem_sugestao`, com `_registrar_consumo_normalizacao` antes da função. | Com `repetir_sem_sugestao`. | As duas coisas, mais a medição de `inicio_execucao`. |
| Consulta inicial e retorno vazio | `filtrar_pendentes(...)` ordenado por id e `resultado = {...}`, para o log ver o retorno. | Consulta inline com `ia_sem_sugestao_em IS NULL` e `itens_marcados_sem_sugestao: 0`. | `filtrar_pendentes` ordenado por id, atribuindo `resultado` com `itens_marcados_sem_sugestao: 0`. |

### `tests/test_normalizacao_por_caso.py`

O `main` comparava o dicionário exato do retorno vazio. A branch comparava campo a campo e conferia `consumo` e
`duracao_segundos`. Ficou a forma da branch, incluindo também `itens_marcados_sem_sugestao`.

## Problemas que o Git não acusou

Estes trechos mesclaram sem conflito, mas ficariam errados se nada fosse feito.

**Itens já recusados pela IA voltariam ao Claude.** O `main` filtrava `ia_sem_sugestao_em IS NULL` numa consulta
que a branch tinha trocado por `filtrar_pendentes`. Sem levar o filtro para dentro da função, os itens marcados
seriam reenviados a cada "Normalizar", pagando de novo pelo que já tinha sido decidido. Agora o filtro está em
`filtrar_pendentes`, com um comentário explicando que só `repetir_sem_sugestao` traz esses itens de volta (ele
limpa a marca antes).

**Tokens pagos sumiriam do log.** O PR #59 lança erro quando a resposta vem cortada por `max_tokens`. No texto
mesclado, os contadores de tokens da branch ficavam depois desse `raise`, e uma resposta cortada, que foi paga,
não entraria no log. Os contadores passaram para antes do `raise`.

**Campo novo fora do log de auditoria.** `_registrar_consumo_normalizacao` só grava os campos de uma lista
fixa. `itens_marcados_sem_sugestao`, que veio do `main`, foi acrescentado a ela.

## Decisões aprovadas durante o merge

### Cache do catálogo de canônicos

A suíte deu 1 falha depois do merge (`test_normalizador_cache.py`), e ela vinha de uma decisão oposta entre as
duas branches.

- **Antes, na branch (R2b):** só system e tools eram cacheados. O catálogo ia em texto simples, porque muda
  entre lotes, e marcá-lo pagaria 1,25x na gravação sem leitura depois. O teste exigia a mensagem como string.
- **Antes, no `main` (PR #59):** cacheia só a parte estável do catálogo, isto é, os canônicos carregados no
  início da execução, em ordem de id. Os criados durante a execução vão num bloco sem cache. Com o pré-filtro por
  embedding nada do catálogo é cacheado (`quantos_estaveis=0`).
- **Depois:** ficou a do `main`, que já atende à preocupação da R2b e ainda lê o catálogo do cache a partir do
  2º lote nos casos com até 150 canônicos. O teste passou a exigir que system e tools sejam idênticos entre lotes
  e que o bloco final, com os itens, nunca tenha `cache_control`.

### Itens marcados também saem do `estimar`

Como `filtrar_pendentes` é usado pelo worker e pelo `medir_normalizacao estimar`, o filtro das marcas vale
para os dois. O denominador do P1 passa a contar só as chaves que de fato iriam à IA. Se for preciso medir
incluindo os itens marcados, a mudança é de uma linha no script.

## O que mudou para o deploy

O deploy 1 deixou de ser sem migration. As rodadas R1 a R3b continuam sem migration própria, mas o `main` →
`prod` leva junto a `e4b8d2f6a1c3` (`ia_sem_sugestao_em` e `ia_sem_sugestao_motivo` em `itens_nota`), vinda do
PR #59. O `alembic upgrade head` do deploy cuida dela. Os arquivos `normalizacao/deploy-e-validacao.md`,
`normalizacao/etapas.md` e `normalizacao/README.md` foram corrigidos.

## Verificação

| O quê | Resultado |
|---|---|
| `pytest` | 3777 testes verdes (eram 3741 na branch antes do merge). |
| `npx tsc --noEmit` em `web/` | Sem erros. |
| `npm run build` em `web/` | Concluído. |
| Job `migrations` do CI | Não rodado localmente, porque precisa de MySQL. Roda no push da branch. |

Nenhuma funcionalidade das duas branches foi removida.
