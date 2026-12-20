# R2-F4: erro da API com dados junto (prévia do conflito)

Atualizado em 20/12/2026. Só React. Prepara a aba Vocabulário (R3-F4).

## Problema

`POST /api/agente/vocabulario/{id}/ativar` com conflito responde 409 com
`detail = {"mensagem": ..., "previa": {...}}`. As demais recusas vêm como texto. Em `web/src/api/cliente.ts`,
`formatarDetalheErro` mostraria o objeto como JSON cru, e `ErroApi` descartava a prévia.

## Mudança

1. `formatarDetalheErro`: objeto com `mensagem` em texto devolve a `mensagem`. Texto e lista de erros do
   Pydantic continuam como antes, e nenhuma outra rota devolve esse formato.
2. `ErroApi` ganha `detalhe` (o `detail` cru, opcional). O construtor aceita um terceiro argumento, então os
   usos existentes (`new ErroApi(401, "...")`) não mudam. `requisitar` e `entregarDownload` o preenchem.

## Critérios de pronto

- [x] `npx tsc --noEmit` e `npm run build` verdes.
- [ ] Conferido no navegador na R6-F4 (ativar regra com conflito mostra a mensagem e a prévia).
- [ ] Um commit: `Feat: erro da API preserva o detail estruturado (R2-F4)`.
