# R3-F4: aba Vocabulário

Atualizado em 20/12/2026. Só React. Usa as rotas da R2-F3 (`/api/agente/vocabulario`) e o erro estruturado da
[R2-F4](R2-F4-erro-com-previa.md).

## O que a aba faz

- Lista as regras do caso por status (propostas, ativas, rejeitadas, desativadas ou todas), 20 por página, com a
  regra (`termo_origem → termo_destino`), o motivo da rejeição, a descrição e o canônico da sugestão de origem
  ("Criada à mão" quando não há), a prévia (itens tocados, conflitos, pendentes resolvidos) e o número de usos.
- Administrador (o backend barra os demais com 403):
  - **Gerar prévia**: só para `proposta`. O botão **Ativar** fica desabilitado até existir uma prévia (o backend
    recalcula na hora, então a prévia da tela pode estar velha, mas a decisão não).
  - **Ativar com conflito**: a API devolve 409 com `{mensagem, previa}`. A tela abre o modal "Ativação
    recusada" com a mensagem, os números e os ids dos itens em conflito (até 20 listados).
  - **Rejeitar**: modal com motivo obrigatório de 1 a 500 caracteres (conta caracteres, valida depois do `trim`).
  - **Desativar**: só para `ativa`, com confirmação, porque a regra desativada não volta (cria-se outra).
  - **Nova regra** (criação manual) e **Substituir** (a partir de uma regra `ativa`): a substituição fixa o
    `termo_origem` da regra trocada, o que evita o 422 de `substitui_regra_id` com origem diferente. A regra nasce
    `proposta` e a lista muda para esse filtro.
- Usuário comum: só leitura, com aviso.
- Qualquer escrita invalida `["vocabulario", caso]` e `["agente-metricas", caso]` (o card da R4-F4).

## Fora desta rodada

- Reativar regra desativada ou rejeitada (o escopo proíbe: rejeitada não volta, desativada se recria).
- Link da prévia para os itens em conflito (a API devolve só ids).

## Critérios de pronto

- [x] `npx tsc --noEmit` e `npm run build` verdes.
- [ ] Conferido no navegador na R6-F4 (prévia, ativar, ativar com conflito, rejeitar, desativar, substituir).
- [ ] Um commit: `Feat: aba Vocabulário do agente (R3-F4)`.
