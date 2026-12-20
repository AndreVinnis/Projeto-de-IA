# R1-F4: selo e filtro de origem na aba Sugestões

Atualizado em 20/12/2026. Responsável: Rafael (implementada com o André). Só React, sem migration e sem
mudança de backend. Depende da R0 e da R2-F3.

## Passos

1. `listarSugestoes` (`web/src/api/produtos.ts`) aceita `origem` (`"ia" | "regra"`) e o envia à API. A rota
   `GET /api/produtos/sugestoes` já filtra por `origem` (`routes_produtos.py`).
2. Aba Sugestões (`Produtos.tsx`):
   - selo "Regra" ou "IA" ao lado do nome sugerido, e a coluna passa a se chamar "Sugestão";
   - `motivo_triagem` abaixo do nome, **só** nas sugestões de origem `regra` (em `ia` o campo guarda a
     previsão do modo sombra, que não é um motivo de sugestão);
   - filtro por origem ("Todas as origens", "Regra", "IA"), que zera a página e a seleção.
3. Fim da normalização: o resultado ganha `sugestoes_regra`. Quando a regra resolve tudo, `total_lotes` é 0 e
   `sugestoes_criadas` também. Sem tratamento, o aviso diria "nenhum item pendente encontrado". O aviso passa
   a dizer quantas sugestões vieram de regra, sem chamada à IA.
4. Confirmado: `total_lotes = 0` já é aceito pela tela (o rótulo "lote X de Y" só aparece com
   `total_lotes > 0`) e pelo worker (`test_agente_f2_worker.py`).

## Critérios de pronto

- [x] `npx tsc --noEmit` e `npm run build` verdes.
- [ ] Conferido no navegador na R6-F4 (selo, motivo e filtro com sugestões reais de origem `regra`).
- [ ] Um commit: `Feat: selo, motivo e filtro de origem na aba Sugestões do agente (R1-F4)`.
