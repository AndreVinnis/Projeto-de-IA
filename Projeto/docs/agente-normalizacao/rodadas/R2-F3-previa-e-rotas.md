# R2-F3: regras candidatas, prévia e rotas do vocabulário

Atualizado em 11/12/2026. Responsável: Wellington. Depende da [R1-F3](R1-F3-mapeamentos.md), da Frente 1
(`passo` e atuadores) e da Frente 2 (`aplicar_vocabulario` e `desempenho.avaliar`). Sem migration e sem
editar `tasks.py`, `routes_produtos.py` ou `triagem_nucleo.py`. Os ganchos das rotas de revisão já existem.

`agente.py`, `atuadores.py` e `ganchos.py` têm código das outras frentes. Avisar a Myllena e o André antes.

## Passos

### 1. Política (`agente.py`)

**Atenção:** hoje `passo` devolve `[]` logo no começo quando `disparo == "manual"` (o padrão). Esse corte
precisa valer só para `UploadConcluido` e `JanelaExpirou`, senão a aprendizagem nunca roda.

| Percepção | Condição | Ações |
|---|---|---|
| `DecisaoSugestao` | modo diferente de `desligado`, origem `ia`, decisão `confirmada` | um `ProporRegra` por candidata de `filtrar_candidatas` |
| `DecisaoRegra` | qualquer modo (é um clique do administrador) | `AtivarRegra`, `RejeitarRegra` ou `DesativarRegra` |

Os termos de marca vêm de `app.contagem.marca.MARCAS_CONHECIDAS` (nomes e aliases normalizados). É dado fixo,
então `passo` continua sem I/O e o `EstadoAgente` não muda.

### 2. Gancho `ao_revisar` (`ganchos.py`)

1. Busca numa consulta só as sugestões dos ids com origem `ia`, status confirmado e `mapeamentos_ia`
   preenchido, com item, nota e canônico sugerido. Se não houver, sai (a confirmação em lote tem até 200).
2. A decisão é `confirmada` quando o item ficou no canônico sugerido, e `corrigida` quando ficou em outro.
3. Por caso: `carregar_estado`, um `passo` por sugestão, acrescentando a `pares_conhecidos` o que já foi
   proposto no próprio lote.
4. **`db.rollback()` antes de escrever**, depois `atuadores.executar` e `commit`. No MySQL, sem o rollback a
   checagem de repetido lê o retrato antigo, de antes da trava.

A revisão já foi commitada. Falha aqui só é logada (o decorador `_gancho` já faz isso).

### 3. Atuadores (`atuadores.py`)

Os quatro ramos novos travam primeiro a linha do caso (`with_for_update`), depois a regra, e conferem o estado
atual antes de escrever. Não fazem commit. Recusa vira uma exceção própria (`RegraRecusada`, com a mensagem e
os dados), que a rota traduz em 409.

| Ação | Confere | Escreve |
|---|---|---|
| `ProporRegra` | par ausente em `proposta`, `ativa` e `rejeitada` (se existir, ignora sem erro) | regra `proposta`, `criado_por_usuario_id` nulo, `sugestao_origem_id`, `flush` |
| `AtivarRegra` | status `proposta`, prévia recalculada sem conflito, nenhuma outra ativa com o mesmo `termo_origem` (salvo a de `substitui_regra_id`) | `ativa`, `previa`, revisor, data, desativa a substituída, log |
| `RejeitarRegra` | status `proposta` | `rejeitada`, motivo, revisor, data, log |
| `DesativarRegra` | status `ativa` | `desativada`, revisor, data, log |

Logs: `LogAuditoria` com `regra_vocabulario_ativada`, `regra_vocabulario_rejeitada` ou
`regra_vocabulario_desativada`. A substituída também ganha o log de desativação. Desativar não apaga sugestão
pendente. A criação manual e a gravação da prévia também ficam em funções de `atuadores.py`.

### 4. Prévia (`aprendizagem.calcular_previa`, pura)

Regras em teste = ativas sem o mesmo `termo_origem` da candidata, mais a candidata com `id = -1`. Item
**tocado** é aquele em que `aplicar_vocabulario` usou o id `-1`.

- **Item vinculado (conflito):** classificar a descrição reescrita **direto com `nucleo.triar`**. É conflito
  quando dá `SIM` ou `TALVEZ_SIM` num canônico diferente do vinculado.
  **Não usar `desempenho.avaliar` aqui:** o vínculo do próprio item entra no histórico e faz o `avaliar`
  desistir da reescrita, então o conflito nunca apareceria.
- **Item sem vínculo (resolvido):** conta quando `desempenho.avaliar` resolve com a candidata e não resolvia
  só com as ativas.
- `itens_tocados` conta vinculados e não vinculados. Memorizar o resultado por (descrição, marca, NCM).

A carga fica num módulo novo, `app/agente/previa.py`: itens do caso em nota não cancelada (com ou sem sugestão
pendente), marca de `ItemNota.marca`, contexto de `triagem.carregar_contexto` e vocabulário de
`carregar_vocabulario_ativo`. Na resposta e no JSON gravado, `itens_em_conflito` leva no máximo 200 ids
(`conflitos` guarda o total).

### 5. Rotas (`app/api/routes_agente.py`, prefixo `/api/agente` em `main.py`)

Funções `def` síncronas com `SessionLocal()`. Acrescentar `app.api.routes_agente.SessionLocal` ao
`tests/conftest.py`. O formato das respostas é o de `RegraVocabulario` e `ListaRegrasVocabulario` em
`web/src/api/tipos.ts`, que a Frente 4 já usa.

| Rota | Quem | Detalhes |
|---|---|---|
| `GET /vocabulario?cliente_caso_id=&status=&limit=&offset=` | usuário ativo | status inválido dá 400. `descricao_origem` e `nome_canonico_origem` vêm da sugestão de origem |
| `POST /vocabulario` | administrador | corpo `cliente_caso_id`, `termo_origem`, `termo_destino`, `substitui_regra_id` opcional. Normaliza. `motivo_de_recusa` dá 422, par já `proposta` ou `ativa` dá 409. Nasce `proposta` |
| `POST /vocabulario/{id}/previa` | administrador | só `proposta`. Grava e devolve a prévia |
| `POST /vocabulario/{id}/ativar` | administrador | com conflito, 409 com a prévia no corpo |
| `POST /vocabulario/{id}/rejeitar` | administrador | `motivo` obrigatório, 1 a 500 caracteres |
| `POST /vocabulario/{id}/desativar` | administrador | |

Ativar, rejeitar e desativar passam pelo agente: `DecisaoRegra` → `passo` → `atuadores.executar` → `commit`.
Fazer `rollback` depois da leitura que descobre o caso e antes da trava (mesmo motivo do passo 2).

Escolha deste plano, a confirmar com a equipe: o administrador pode recriar à mão um par já rejeitado. O que o
escopo proíbe é o agente propor de novo.

## Testes (`tests/test_agente_f3_rotas.py`)

- Política sem banco: tabela percepção → ações, incluindo `disparo=manual` e `desligado`.
- Confirmar sugestão da IA pela rota cria a proposta. Confirmar em lote o mesmo par cria uma só. Rejeitar,
  corrigir para outro canônico, origem `regra` e `desligado` não criam. Par rejeitado não volta.
- Falha na aprendizagem não desfaz a confirmação.
- **Conflito:** "ARROZ TIPO 1" vinculado ao canônico X e "ARROZ T1" vinculado a Y. A regra `T1 → TIPO 1` tem
  1 conflito e a ativação dá 409.
- Prévia com item pendente que passa a ser resolvido.
- Rotas: 403 para usuário comum, 409 por status errado e por segunda ativa na mesma origem, substituição,
  motivo vazio, logs gravados e `vocabulario_ativo` refletindo a mudança.
- Ciclo completo: confirmar, ativar, normalizar outro item e ver a sugestão de origem `regra` sem chamada à IA.

## Critérios de pronto

- [ ] `pytest -v` verde e `NAO_IMPLEMENTADAS` vazio em `test_agente_contratos.py` (remover o teste se a lista
      vazia deixar o pytest com um `skip` sem sentido).
- [ ] No Docker com MySQL e `AGENTE_MODO=ativo`: confirmar uma sugestão da IA, fazer a prévia, ativar e
      conferir o lote seguinte. As travas de linha não são testadas pelo SQLite.
- [ ] `README.md` desta pasta e a seção do agente no `CLAUDE.md` atualizados.
- [ ] Um commit: `Feat: regras candidatas, prévia e rotas do vocabulário do agente (R2-F3)`.
- [ ] Avisar o Rafael de que as rotas estão prontas para a tela.
