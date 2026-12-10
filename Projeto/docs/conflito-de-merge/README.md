# Conflitos de merge

Esta pasta guarda um registro de cada merge que precisou de resolução de conflito. Serve para quem vier depois
entender por que o código ficou como ficou, já que a mensagem do commit de merge não comporta essa explicação.
Vale também para os conflitos que o Git não acusa: trechos que mesclam sem erro, mas mudam o comportamento.

## Quando registrar

Sempre que um merge (ou rebase) parar em conflito, ou quando a resolução exigir decidir entre duas soluções
diferentes para o mesmo problema. Merge que entra limpo e sem mudança de comportamento não precisa de registro.

## Padrão dos arquivos

**Nome:** `conflito-merge-AAAA-MM-DD.md`, com a data em que o merge foi feito. Se houver mais de um no mesmo
dia, acrescentar um sufixo curto com a branch ou o assunto (ex.: `conflito-merge-2026-10-31-consulta.md`).

**Seções**, nesta ordem:

1. **Título e contexto:** branch de destino, commit de partida, o que entrou (PRs ou branches) e a data.
2. **Por que o merge foi necessário:** de onde cada lado partiu e o que divergiu. Se houve escolha entre merge
   e rebase, o motivo.
3. **Conflitos que o Git acusou:** por arquivo, uma tabela com as colunas "Ponto", "Antes, na branch",
   "Antes, no `main`" (ou o outro lado) e "Depois do merge".
4. **Problemas que o Git não acusou:** trechos mesclados sem conflito que ficariam errados, e o que foi feito.
5. **Decisões aprovadas durante o merge:** escolhas entre soluções diferentes, com o antes de cada lado, o
   depois e a justificativa.
6. **O que mudou para o deploy:** migrations, variáveis de ambiente, scripts ou passos novos.
7. **Verificação:** suíte de testes, checagem de tipos, build e o que ficou sem rodar (e por quê).

Se alguma funcionalidade de um dos lados foi removida, dizer isso explicitamente. Se nenhuma foi, dizer também.

## Registros

| Data | Arquivo | Resumo |
|---|---|---|
| 31/10/2026 | [`conflito-merge-2026-10-31.md`](conflito-merge-2026-10-31.md) | `origin/main` (PR #58 e #59) em `feat/normalizacao-regex`: cache do catálogo, filtro dos itens sem sugestão e migration `e4b8d2f6a1c3` no deploy. |
