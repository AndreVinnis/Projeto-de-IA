# Escopo do agente de normalização

Atualizado em 10/12/2026. Este repositório é um clone do Fiscalis, usado no trabalho da disciplina de
Inteligência Artificial (UEPB, Ciência da Computação). O documento base é o "ProjetoIA.pdf" da equipe, que
descreve o agente (PEAS, arquitetura com aprendizagem, ciclo de funcionamento). Aqui está como ele entra
no código deste sistema.

## 1. O que o agente faz

Para cada lote de NF-e que chega a um caso, o agente decide item a item a forma mais barata e segura de
sugerir o produto canônico: por regra determinística ou pela IA (Claude). Quando o advogado aprova uma
sugestão da IA, o agente extrai dela regras de vocabulário (por exemplo `T1 → TIPO 1`), que passam por uma
prévia e pela aprovação de um administrador. Com o vocabulário crescendo, cada lote chama menos a IA.

O agente é **autônomo nas decisões operacionais** (fechar o lote, regra ou IA, propor regra) e
**supervisionado nas decisões que viram argumento jurídico** (o vínculo item → canônico e a ativação de
uma regra são sempre humanos).

## 2. Decisões fechadas

| # | Decisão |
|---|---|
| D1 | O nome canônico segue a regra do sistema: produto + marca, sem tamanho, conservação nem embalagem. O exemplo do PDF com "2L" no nome não vale aqui. Regras de unidade (2000ML = 2L) não entram no vocabulário. |
| D2 | O que vai para a IA continua igual ao código: descrição, marca, NCM, unidade e emitente. |
| D3 | O disparo é automático: 60 s depois do fim do processamento do último upload do caso. O botão "Normalizar produtos pendentes" continua existindo (e é o único caminho do filtro por nome). |
| D4 | O agente é um pacote de código (`app/agente/`), não um agente externo. O Claude é parte do ambiente, consultado pelo agente. O agente é reconstruído a cada evento a partir do estado salvo no banco e no Redis. |
| D5 | "Resolvido por regra" é: (a) o SIM exato do núcleo de triagem, ou (b) depois de aplicar ao menos uma regra ativa do vocabulário, a descrição reescrita é classificada como SIM ou TALVEZ_SIM pelo núcleo (um único canônico, mesma marca, NCM compatível pelos 4 primeiros dígitos). A segunda passada não acontece quando a primeira parou num conflito humano (travas 4, 5 ou 6), e uma recusa gravada para a descrição original também vale para a reescrita. Todo o resto vai para a IA. |
| D6 | O histórico do SIM não conta o item cujo vínculo veio da confirmação sem troca de uma sugestão de origem `regra` (evita o agente reforçar os próprios acertos e erros). Sugestão de regra corrigida pelo humano conta. Isso resolve o auto-reforço da pendência "SIM com histórico de um item só" (opção 2). Um único vínculo humano continua bastando para o SIM. |
| D7 | O vocabulário só tem substituição de termo: sequência de palavras → sequência de palavras, já normalizadas. Não mexe em marca (continua em `app/contagem/marca.py`) nem em unidade. |
| D8 | As regras valem só para o caso em que foram criadas. Não há escopo global. |
| D9 | Aprovação em duas etapas: a sugestão aprovada gera regras **propostas**; cada regra passa por uma prévia contra os itens já vinculados e só um **administrador** ativa ou rejeita (com motivo). Regra nunca é apagada, só desativada; alterar = desativar + criar com `substitui_regra_id`. |
| D10 | Três modos (`AGENTE_MODO`): `desligado`, `sombra` (o agente decide e registra, mas tudo vai à IA) e `ativo`. Em `desligado` o comportamento é o de hoje: sem ciclo, sem triagem, sem o campo `mapeamentos` na chamada à IA e sem regras candidatas. O modo vale para o ambiente inteiro, não por caso. No clone, os portões P1 e P2 do roadmap original não bloqueiam; o modo sombra serve para comparar "só IA" × "agente" no trabalho. |
| D11 | Telas só no React (`Projeto/web/`). O Streamlit continua congelado. |
| D12 | `app/contagem/triagem_nucleo.py` **não é editado** (é sincronizado com o notas-sefaz e tem teste de hash). Tudo o que é novo fica no adaptador e em `app/agente/`. |

## 3. Arquitetura

Cada componente do agente com aprendizagem vira um módulo:

```
app/agente/
  config.py        # AGENTE_MODO, AGENTE_DISPARO, AGENTE_JANELA_SEGUNDOS (lidos de settings)
  percepcoes.py    # dataclasses: UploadConcluido, JanelaExpirou, LoteTriado, RespostaIA, DecisaoSugestao, DecisaoRegra
  acoes.py         # dataclasses: Esperar, FecharLote, SugerirPorRegra, EnviarIA, ProporRegra, AtivarRegra, RejeitarRegra, DesativarRegra, Registrar
  estado.py        # EstadoAgente: vocabulário ativo, janela do caso, ciclo atual, pares já propostos/rejeitados
  janela.py        # marca da janela de espera no Redis
  vocabulario.py   # aplicar_vocabulario(descricao, regras) -> (descricao_reescrita, ids_usados); puro, sem I/O
  desempenho.py    # elemento de desempenho: triagem regra × IA (usa app/contagem/triagem.py + vocabulario.py)
  gerador.py       # gerador de problemas: o que não foi coberto vai para a IA (reaproveita o fluxo atual)
  aprendizagem.py  # mapeamentos da IA -> regras candidatas; prévia; promover/descartar
  critico.py       # congela a primeira revisão, calcula acerto por origem e as métricas do ciclo
  agente.py        # AgenteNormalizacao.passo(percepcao) -> list[Acao]; decide, não executa
  atuadores.py     # executa as ações (grava, chama a task, registra); único lugar com escrita
  ganchos.py       # as funções que o código existente chama; neutras em desligado
```

`agente.passo()` não faz I/O: recebe percepção e estado, devolve ações. Isso permite testar a política do
agente sem banco nem API (mesmo princípio do `triagem_nucleo.py`). Os atuadores fazem as escritas.

`app/workers/tasks.py` e as rotas existentes só conhecem o agente por `ganchos.py`. A R0 liga as chamadas, e
depois dela cada frente trabalha dentro de `app/agente/`, sem disputar o mesmo trecho do worker.

### Percepções e onde são captadas

| Percepção | Ponto de captura no código |
|---|---|
| `UploadConcluido` | `_disparar_varredura_se_lote_terminou` em `app/workers/tasks.py` (último XML de um envio terminou). Pode disparar mais de uma vez para o mesmo envio |
| `JanelaExpirou` | task nova `agente_janela_expirou(cliente_caso_id, marca)`, agendada com `countdown=AGENTE_JANELA_SEGUNDOS` |
| `LoteTriado` / `RespostaIA` | `_normalizar_produtos_pendentes` e `_processar_lote_normalizacao` em `tasks.py` |
| `DecisaoSugestao` | rotas de confirmar, rejeitar e corrigir (unitárias e em lote) de `app/api/routes_produtos.py`, depois do commit |
| `DecisaoRegra` | rotas novas do vocabulário (seção 6) |

`_revisar` não faz commit (quem faz é a rota, às vezes de 200 sugestões de uma vez). Dentro dele entra só o
congelamento da primeira revisão, na mesma transação. A geração de regras candidatas roda depois do commit,
em best-effort, como o `_disparar_recalculo`: uma falha da aprendizagem nunca desfaz a revisão.

### Janela de espera (decisão 1 do PDF)

- No `UploadConcluido`, grava no Redis `agente:janela:{cliente_caso_id}` uma marca nova (um identificador) e
  agenda `agente_janela_expirou` com essa marca e o countdown.
- A task só segue se a marca recebida ainda for a atual. Se não for, sai sem fazer nada (um upload mais novo
  já agendou outra). Comparar a marca, e não o horário, evita perder o disparo quando o Celery executa a task
  um instante antes da hora.
- Se o caso ainda tem arquivo `PENDENTE` ou `PROCESSANDO` em outro envio criado nas últimas 24 h, sai sem
  fechar. O fim daquele envio abre uma janela nova. O limite de 24 h evita que um arquivo preso por queda do
  worker trave o caso para sempre.
- Fechar o lote = adquirir a trava `app/core/trava_normalizacao.py` com um task_id novo e enfileirar
  `normalizar_produtos_pendentes` com ele, como a rota do botão faz (assim a tela acompanha o progresso). Se a
  trava estiver com outra execução, reagenda para depois da janela em vez de disputar.
- Sem itens pendentes, registra o ciclo como vazio e não chama nada.
- Com `AGENTE_DISPARO=manual` ou `AGENTE_MODO=desligado`, nada disso acontece.

### Triagem (decisão 2 do PDF)

A triagem roda sobre os pendentes já deduplicados (e já filtrados por nome, quando o botão usa o filtro),
antes dos lotes da IA. A decisão é **por item**, porque a chave de deduplicação do worker (descrição + marca)
não inclui o NCM, e dois itens da mesma chave podem ter resultados diferentes.

1. Primeira passada: `triagem.classificar` com a descrição original. SIM → sugestão de origem `regra`,
   confiança 0,99, motivo do núcleo.
2. Segunda passada, só se não deu SIM, não parou nas travas 4, 5 ou 6 e `aplicar_vocabulario` usou ao menos
   uma regra ativa: classifica a descrição reescrita. SIM ou TALVEZ_SIM → sugestão de origem `regra`,
   confiança 0,95, motivo "Vocabulário: T1 → TIPO 1 (regra #12); mesmo nome de produto já validado".
3. O resto segue para a IA pelo fluxo atual (lotes de 50, cache, trava, tentativas). O item resolvido sai da
   chave, e a chave só some quando todos os itens dela foram resolvidos.

O núcleo só reconhece canônico com ao menos um item vinculado em nota não cancelada. No primeiro lote de um
caso novo, portanto, nada é resolvido por regra.

Em `sombra`, os passos 1 e 2 só calculam a previsão e todos os itens vão à IA. A previsão é gravada junto da
sugestão que a IA criar (colunas da seção 5). Item em que a IA não gera sugestão não guarda previsão e fica
só nos contadores do ciclo. Em `ativo`, os itens resolvidos não vão à IA. As sugestões de regra são gravadas
em commit próprio, com a trava conferida e a pendência relida antes. Uma falha na triagem faz rollback e
nunca interrompe a IA: o item cai no passo 3 (fail-open para a IA, nunca para o vínculo).

Quando a regra resolve tudo, não há lote para a IA. O worker não pode então chamar `gerar_embeddings` com
lista vazia, e a tela precisa aceitar `total_lotes = 0`.

O carregamento do histórico em `triagem.carregar_contexto` passa a excluir os itens descritos em D6. O
vocabulário aplica a substituição de palavras inteiras, a sequência mais longa primeiro, numa única passada
(sem encadear regras, para não entrar em ciclo). A comparação é feita sobre as palavras normalizadas, mas o
resultado **preserva o restante do texto original**. Devolver a descrição toda normalizada mudaria a chave do
núcleo (`1,5KG` viraria `1 5KG`, e sobraria o `1`). Uma expansão que termina em número seguida de unidade
(`T1 KG` → `TIPO 1 KG`) faz o núcleo ler `1 KG` como embalagem, e esse caso precisa de teste.

### Aprendizagem (decisões 3 e 4 do PDF)

- O schema da tool em `app/ai/normalizador_produtos.py` ganha o campo opcional `mapeamentos`:
  `[{"de": "T1", "para": "TIPO 1"}]`, com instrução no system prompt de listar só abreviações ou grafias
  que expandiu para **escolher ou montar** o nome canônico (a maior parte dos itens casa com canônico que já
  existe). O campo é guardado na sugestão (`mapeamentos_ia`). Um mapeamento mal formado é descartado sozinho,
  sem reprovar a resposta, porque a validação que falha repete a chamada paga do lote inteiro. O campo aumenta
  os tokens de saída, e `_MAX_TOKENS` precisa ser revisto na mesma rodada.
- Quando um humano **confirma** uma sugestão de origem `ia` com mapeamentos, `aprendizagem.py` gera regras
  candidatas, descartando: `de` igual a `para`; `de` que não aparece como palavras inteiras na descrição
  normalizada; `para` que não aparece no nome canônico; `de` só com dígitos ou unidade; `de` que é termo de
  marca; par que já existe no caso como ativa, proposta ou rejeitada (rejeitada não volta a ser proposta).
  A confirmação em lote repete o mesmo par em vários itens, então a deduplicação vale também dentro do lote,
  com a linha do caso travada durante a escrita.
- **Prévia** (obrigatória antes de ativar): aplica o vocabulário ativo + a candidata aos itens do caso e
  informa quantos itens a regra toca, quantos itens já vinculados por humano passariam a cair num canônico
  diferente do vinculado (conflito) e quantos itens ainda sem vínculo (com ou sem sugestão pendente) ela
  resolveria. A ativação recalcula a prévia na hora e é recusada se houver conflito.
- Ativar, rejeitar (motivo obrigatório) e desativar são rotas de administrador (`requer_administrador`) e
  geram `LogAuditoria` (`regra_vocabulario_ativada|rejeitada|desativada`). Desativar uma regra não apaga as
  sugestões pendentes que ela gerou.

### Crítico e métricas

- Na primeira revisão de cada sugestão, o crítico congela o resultado (colunas `primeira_revisao_*`), que
  nunca é reescrito. Acerto = canônico da primeira revisão igual ao sugerido. Rejeição é erro. A troca de
  vínculo pela edição do item (`PATCH /itens/{id}`) não é revisão e não conta.
- A transferência de canônico, que já reaponta `produto_canonico_sugerido_id`, reaponta também
  `canonico_previsto_id` e `primeira_revisao_canonico_id`. Sem isso o delete do canônico de origem falha na
  chave estrangeira e o acerto passa a ser calculado errado.
- Fora do modo `desligado`, cada execução da normalização (automática ou pelo botão) grava um `CicloAgente`
  (seção 5) com os contadores, e o `LogAuditoria` `normalizacao_execucao` ganha os mesmos números.
- Medidas do PEAS: cobertura por regra (% de chaves resolvidas sem IA), chamadas à IA e tokens por ciclo,
  tempo do ciclo, acurácia por origem (regra × IA), taxa de aprovação das regras propostas e agrupamentos
  incorretos (sugestões de regra rejeitadas ou corrigidas). Acurácia e regras propostas de um ciclo são
  calculadas depois, pela ligação `ciclo_id` da sugestão, porque a revisão humana acontece quando o ciclo já
  terminou.

## 4. Fluxo

```mermaid
flowchart TD
    U[Upload processado] --> J{Novo upload<br/>em 60 s?}
    J -- sim --> U
    J -- não --> T[Fecha o lote: pendentes do caso]
    T --> S1{SIM exato?}
    S1 -- sim --> R[Sugestão PENDENTE<br/>origem regra]
    S1 -- não --> V{Vocabulário reescreve<br/>e casa 1 canônico?}
    V -- sim --> R
    V -- não --> IA[Lotes para o Claude]
    IA --> SI[Sugestão PENDENTE<br/>origem ia + mapeamentos]
    R --> H[Revisão do advogado]
    SI --> H
    H -- confirma sugestão da IA --> C[Regras candidatas]
    C --> P[Prévia contra itens vinculados]
    P --> A{Administrador}
    A -- ativa --> VOC[(Vocabulário do caso)]
    A -- rejeita com motivo --> X[Registrada, não volta]
    VOC -.próximo lote.-> V
```

## 5. Modelo de dados

Uma única migration (rodada R0), seguindo a política do CLAUDE.md (colunas novas nulas ou com
`server_default`). Tipos, índices e downgrade estão em [`rodadas/R0-contratos.md`](rodadas/R0-contratos.md).

**Tabela nova `regras_vocabulario`**: `id`, `cliente_caso_id` (FK), `termo_origem` e `termo_destino` (já
normalizados), `status` (`proposta`/`ativa`/`rejeitada`/`desativada`), `sugestao_origem_id` (FK, nula),
`previa` (JSON do último resultado), `motivo_rejeicao`, `substitui_regra_id`, `criado_por_usuario_id` (nulo =
proposta pelo agente), `revisado_por_usuario_id`, `revisado_em`, `vezes_usada` (default 0), `criado_em`. No
máximo uma regra ativa por (`cliente_caso_id`, `termo_origem`), garantida pelo código (MySQL não tem índice
parcial).

**Colunas novas em `sugestoes_normalizacao`**: `origem` (`ia`/`regra`, `server_default 'ia'`),
`classe_triagem`, `motivo_triagem`, `canonico_previsto_id` (previsão em sombra), `regras_aplicadas` (JSON de
ids), `mapeamentos_ia` (JSON), `primeira_revisao_status`, `primeira_revisao_canonico_id`,
`primeira_revisao_em`, `ciclo_id`.

**Tabela nova `ciclos_agente`**: `id`, `cliente_caso_id`, `modo`, `disparo` (`automatico`/`manual`),
`iniciado_em`, `encerrado_em`, `status`, `chaves_pendentes`, `itens_pendentes`, `resolvidas_sim_exato`,
`resolvidas_vocabulario`, `sugestoes_regra`, `enviadas_ia`, `sugestoes_ia`, `chamadas_ia`, `tokens_entrada`,
`tokens_saida`, `tokens_cache_criacao`, `tokens_cache_leitura`, `task_id`. Os tokens de cache são colunas
próprias porque `input_tokens` da Anthropic não os inclui, e sem eles o custo por ciclo sairia subestimado.
Em `sombra`, `resolvidas_*` é o que a regra teria resolvido.

As tabelas e chaves estrangeiras novas obrigam a atualizar, na própria R0, a exclusão de caso
(`routes_casos.excluir_caso`) e a transferência de canônico (`routes_produtos.transferir_canonico`).

Configuração em `app/core/config.py`: `AGENTE_MODO` (padrão `desligado`), `AGENTE_DISPARO` (padrão
`manual`), `AGENTE_JANELA_SEGUNDOS` (padrão 60). No `.env` do clone: `ativo`, `automatico`, `60`.

## 6. API e telas

Rotas novas em `app/api/routes_agente.py` (`/api/agente`; leitura com `usuario_atual_ativo`, escrita com
`requer_administrador`):

- `GET /vocabulario?cliente_caso_id=&status=`
- `POST /vocabulario/{id}/previa` (administrador, porque grava o resultado)
- `POST /vocabulario/{id}/ativar`, `/rejeitar` (motivo obrigatório), `/desativar`
- `POST /vocabulario` (regra criada à mão pelo administrador: nasce `proposta` e segue o mesmo caminho de
  prévia e ativação)
- `GET /metricas?cliente_caso_id=` (modo, disparo, série por ciclo e totais), em arquivo próprio,
  `app/api/routes_agente_metricas.py`, com o mesmo prefixo, para as frentes 1 e 3 não editarem o mesmo arquivo

`GET /api/produtos/sugestoes` passa a devolver `origem`, `motivo_triagem` e aceitar o filtro `origem`.

React (`Projeto/web/src/paginas/Produtos/`):

- Aba Sugestões: selo "Regra"/"IA", o motivo da regra (só nas de origem `regra`) e o filtro por origem.
- Aba nova "Vocabulário": regras propostas e ativas, a sugestão de origem, a prévia e os botões
  ativar/rejeitar/desativar (só administrador; os demais veem só leitura).
- Card "Agente" no topo da tela: modo, último ciclo, cobertura por regra e a curva de chamadas à IA por ciclo.

## 7. Avaliação para o trabalho

- Dados: um caso real anonimizado ou uma amostra de XMLs autorizada, dividida em três ou mais conjuntos de
  upload por período, para simular lotes em dias diferentes. A anonimização troca CNPJ, razão social e nomes
  também dentro da **chave de acesso** (os 44 dígitos carregam o CNPJ do emitente), das notas referenciadas,
  dos eventos e das informações complementares.
- Roteiro: lote 1 → revisão e aprovação de regras → lote 2 → … medindo cada ciclo. A linha de base "só IA"
  roda os mesmos lotes em modo `sombra` num **segundo ambiente, com banco próprio**. No mesmo banco isso não é
  possível: `notas.chave_acesso` é única no sistema inteiro (o segundo caso receberia "já importada") e
  `AGENTE_MODO` é do ambiente. As revisões humanas dos dois ambientes precisam seguir o mesmo critério.
- Script: `python -m app.scripts.medir_normalizacao agente --cliente-caso-id N` imprime a tabela por ciclo
  (cobertura, chamadas, tokens, tempo, acurácia por origem, regras aprovadas/rejeitadas), sem descrições na
  saída padrão.
- Entregável: relatório em `docs/agente-normalizacao/avaliacao.md` com as curvas e a análise.

## 8. Fora do escopo

Streamlit; escopo global de regras; regras de unidade ou de marca no vocabulário; edição do
`triagem_nucleo.py` e a R7 (notas-sefaz); o alarme por caso do roadmap original; autorização por caso;
deploy em produção. Nada deste clone vai para o repositório do produto.
