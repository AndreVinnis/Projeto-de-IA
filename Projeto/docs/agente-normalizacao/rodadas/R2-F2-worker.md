# R2-F2: triagem ligada à normalização

Atualizado em 10/12/2026. Responsável: André. Depende da [R1-F2](R1-F2-triagem.md). Não mexe em `tasks.py`
nem no schema.

## Passos

1. `ganchos._triar`: lê cada item (a chave de deduplicação não inclui o NCM), monta o contexto do caso e o
   vocabulário ativo (`estado.carregar_vocabulario_ativo`) e chama `desempenho.avaliar`.
2. Em `ativo`, grava as sugestões da regra em commit próprio: rollback para renovar o snapshot, releitura da
   pendência, `atuadores.executar`, conferência da trava e commit. Só o que foi gravado sai do envio à IA.
3. `atuadores`: ramo `SugerirPorRegra` (sugestão PENDENTE de origem `regra` e `vezes_usada` das regras). É
   arquivo da Frente 1, avisar a Myllena. `agente.py` não muda.
4. Em `sombra`, nada é gravado pela regra. A sugestão da IA leva `canonico_previsto_id` e `regras_aplicadas`.

## Pontos de atenção do contrato

- Numa chave mista, o gancho **troca `dados_por_chave[chave]`** pelos dados do primeiro item que vai à IA. O
  worker usa o mesmo dicionário nos lotes. Sem isso a IA receberia o NCM do item que a regra resolveu.
- Em `triar_pendentes`, só `_TravaPerdida` para a execução. Um erro do Redis na conferência vira falha da
  triagem e tudo segue para a IA.
- Sugestão de regra rejeitada tira o item da fila da IA, como a da IA. Considerar na comparação com a sombra.

## Para a Frente 4

Quando a regra resolve tudo, a tela de Produtos diz que não há item pendente. A mensagem precisa somar
`sugestoes_regra` (já previsto na R0).

## Contadores do ciclo

- `resolvidas_sim_exato` e `resolvidas_vocabulario` contam chaves com todos os itens resolvidos. Se algum item
  da chave precisou do vocabulário, ela conta em `resolvidas_vocabulario`.
- `sugestoes_regra` conta itens gravados e fica em zero em `sombra`, assim como `vezes_usada`.

## Critérios de pronto

- [x] `pytest -v` verde.
- [x] Testes: `ativo` sem chamada à IA, chave mista por NCM, `sombra` com previsão, `desligado` sem triagem,
      falha na gravação, trava perdida, item vinculado durante a triagem e reexecução.
- [ ] Teste de ponta a ponta no Docker com MySQL (integração).
