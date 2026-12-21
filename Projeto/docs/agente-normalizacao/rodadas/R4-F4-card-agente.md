# R4-F4: card "Agente" no topo da tela de Produtos

Atualizado em 20/12/2026. Só React. Usa `GET /api/agente/metricas` (R2-F1), sem mudar o tipo `MetricasAgente`.

## O que o card mostra

- Modo (`desligado`, `sombra`, `ativo`) e disparo (`manual`, `automatico`).
- **Último ciclo**: data, status (`ok`, `vazio`, `falha_lote`, `interrompida`...), chaves pendentes e chamadas à IA.
- **Cobertura por regra** do último ciclo: `(resolvidas_sim_exato + resolvidas_vocabulario) / chaves_pendentes`,
  zero quando não há chave, com a divisão entre histórico (SIM exato) e vocabulário.
- **Acerto na primeira revisão por origem** (regra × IA), a partir de `acerto`.
- **Vocabulário**: regras por status, a partir de `regras`.
- **Curvas por ciclo** (SVG, sem biblioteca): chamadas à IA e cobertura. Barras vazadas marcam ciclos em sombra.
- Em modo sombra, o título passa a "Cobertura prevista por regra" e um aviso diz que a regra só previu: todos os
  itens ainda vão à IA e as chamadas não caem por causa dela.
- Agente desligado e sem ciclos: uma frase explicando que a normalização funciona como antes.

## Fora desta rodada

- Acerto da previsão em sombra (`canonico_previsto_id` × primeira revisão). Não está em `MetricasAgente`, então
  sai pelo script `medir_normalizacao agente` e entra no relatório. Levar à tela exige mudar o tipo e a rota,
  decisão da equipe.

## Atualização

A consulta é invalidada ao fim da normalização, a cada revisão de sugestão e a cada ação na aba Vocabulário.

## Critérios de pronto

- [x] `npx tsc --noEmit` e `npm run build` verdes.
- [ ] Conferido no navegador na R6-F4, nos modos ativo e sombra.
- [ ] Um commit: `Feat: card do agente com cobertura, acerto e curvas por ciclo (R4-F4)`.
