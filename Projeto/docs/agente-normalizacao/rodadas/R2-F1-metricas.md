# R2-F1: métricas, rota e script

Atualizado em 10/12/2026. Responsável: Myllena. Depende só da [R1-F1](R1-F1-janela.md). A R2-F4 (telas com
rotas reais) depende desta.

## Passos

1. `critico.metricas(db, cliente_caso_id)`, no formato `MetricasAgente` da
   [R0](R0-contratos.md), seção 6. Só leitura.
   - `ciclos`: os 100 mais recentes do caso, em ordem cronológica.
   - `acerto`: por origem, sobre as sugestões com `primeira_revisao_em`, usando `acertou`.
   - `regras`: contagem de `regras_vocabulario` por status, com os quatro sempre presentes.
   - Ciclo `em_andamento` cujo `task_id` não é o dono da trava sai como `interrompida` na resposta, sem
     gravar nada.
2. `app/api/routes_agente_metricas.py`: `GET /api/agente/metricas?cliente_caso_id=`, com
   `usuario_atual_ativo`, registrada em `app/main.py`. Se abrir `SessionLocal()`, entra no
   `tests/conftest.py`.
3. `medir_normalizacao agente --cliente-caso-id N`, uma linha por ciclo: cobertura, chamadas, tokens (os
   quatro tipos), duração, acerto por origem (pelo `ciclo_id` da sugestão) e regras aprovadas e rejeitadas
   (pela sugestão de origem). Sem descrições nem nomes de produto na saída.

Cobertura = (`resolvidas_sim_exato` + `resolvidas_vocabulario`) / `chaves_pendentes`, e zero quando não há
chave. Em `sombra` é o que a regra teria resolvido.

## A combinar com a equipe

Em `sombra` toda sugestão tem origem `ia`, então o acerto por origem não mede a regra. A comparação do
trabalho precisa também do acerto da previsão (`canonico_previsto_id` contra
`primeira_revisao_canonico_id`). A proposta é entregar esse número no script nesta rodada. Levá-lo à tela
muda o tipo `MetricasAgente`, o que se decide com Rafael.

## Critérios de pronto

- [ ] `pytest -v` verde, com `critico.metricas` fora de `NAO_IMPLEMENTADAS`.
- [ ] Testes: caso sem ciclo, ciclo sem chave, primeira revisão rejeitada e corrigida, ciclo órfão e
      isolamento entre casos.
- [ ] Rota conferida contra os tipos de `web/src/api/tipos.ts`.
