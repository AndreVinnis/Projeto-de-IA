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
| D5 | "Resolvido por regra" é: (a) o SIM exato do núcleo de triagem, ou (b) depois de aplicar ao menos uma regra ativa do vocabulário, a descrição reescrita cai na chave de um único canônico do caso, com a mesma marca e o NCM compatível (classe SIM ou TALVEZ_SIM do núcleo na segunda passada). Todo o resto vai para a IA. |
| D6 | O histórico do SIM não conta itens confirmados a partir de sugestão de origem `regra` (evita o agente reforçar os próprios acertos e erros). Resolve a pendência "SIM com histórico de um item só" (opção 2). |
| D7 | O vocabulário só tem substituição de termo: sequência de palavras → sequência de palavras, já normalizadas. Não mexe em marca (continua em `app/contagem/marca.py`) nem em unidade. |
| D8 | As regras valem só para o caso em que foram criadas. Não há escopo global. |
| D9 | Aprovação em duas etapas: a sugestão aprovada gera regras **propostas**; cada regra passa por uma prévia contra os itens já vinculados e só um **administrador** ativa ou rejeita (com motivo). Regra nunca é apagada, só desativada; alterar = desativar + criar com `substitui_regra_id`. |
| D10 | Três modos (`AGENTE_MODO`): `desligado` (comportamento de hoje), `sombra` (o agente decide e registra, mas tudo vai à IA) e `ativo`. No clone, os portões P1 e P2 do roadmap original não bloqueiam; o modo sombra serve para comparar "só IA" × "agente" no trabalho. |
| D11 | Telas só no React (`Projeto/web/`). O Streamlit continua congelado. |
| D12 | `app/contagem/triagem_nucleo.py` **não é editado** (é sincronizado com o notas-sefaz e tem teste de hash). Tudo o que é novo fica no adaptador e em `app/agente/`. |

## 3. Arquitetura

Cada componente do agente com aprendizagem vira um módulo:

```
app/agente/
  config.py        # AGENTE_MODO, AGENTE_DISPARO, AGENTE_JANELA_SEGUNDOS (lidos de settings)
  percepcoes.py    # dataclasses: UploadConcluido, JanelaExpirou, LoteTriado, RespostaIA, DecisaoSugestao, DecisaoRegra
  acoes.py         # dataclasses: Esperar, FecharLote, SugerirPorRegra, EnviarIA, ProporRegra, AtivarRegra, RejeitarRegra, Registrar
  estado.py        # EstadoAgente: vocabulário ativo, janela do caso, ciclo atual, regras propostas/rejeitadas
  vocabulario.py   # aplicar_vocabulario(descricao, regras) -> (descricao_reescrita, ids_usados); puro, sem I/O
  desempenho.py    # elemento de desempenho: triagem regra × IA (usa app/contagem/triagem.py + vocabulario.py)
  gerador.py       # gerador de problemas: o que não foi coberto vai para a IA (reaproveita o fluxo atual)
  aprendizagem.py  # mapeamentos da IA -> regras candidatas; prévia; promover/descartar
  critico.py       # congela a primeira revisão, calcula acerto por origem e as métricas do ciclo
  agente.py        # AgenteNormalizacao.passo(percepcao) -> list[Acao]; decide, não executa
  atuadores.py     # executa as ações (grava, chama a task, registra); único lugar com escrita
```

`agente.passo()` não faz I/O: recebe percepção e estado, devolve ações. Isso permite testar a política do
agente sem banco nem API (mesmo princípio do `triagem_nucleo.py`). Os atuadores fazem as escritas.

### Percepções e onde são captadas

| Percepção | Ponto de captura no código |
|---|---|
| `UploadConcluido` | `_disparar_varredura_se_lote_terminou` em `app/workers/tasks.py` (último XML do envio terminou) |
| `JanelaExpirou` | task nova `agente_janela_expirou(cliente_caso_id)`, agendada com `countdown=AGENTE_JANELA_SEGUNDOS` |
| `LoteTriado` / `RespostaIA` | `_normalizar_produtos_pendentes` e `_processar_lote_normalizacao` em `tasks.py` |
| `DecisaoSugestao` | `_revisar` em `app/api/routes_produtos.py` (confirmar, rejeitar, corrigir) |
| `DecisaoRegra` | rotas novas do vocabulário (seção 6) |

### Janela de espera (decisão 1 do PDF)

- No `UploadConcluido`, grava no Redis `agente:janela:{cliente_caso_id}` = horário do fim do processamento
  e agenda `agente_janela_expirou` com o countdown.
- A task só fecha o lote se `agora - ultimo_fim >= AGENTE_JANELA_SEGUNDOS`; se não, sai sem fazer nada (outra
  já foi agendada pelo upload mais novo).
- Fechar o lote = disparar `normalizar_produtos_pendentes` para o caso. Se a trava
  `app/core/trava_normalizacao.py` estiver com outra execução (por exemplo, o botão), reagenda para depois
  da janela em vez de disputar.
- Sem itens pendentes, registra o ciclo como vazio e não chama nada.
- Com `AGENTE_DISPARO=manual` ou `AGENTE_MODO=desligado`, nada disso acontece.

### Triagem (decisão 2 do PDF)

Para cada chave deduplicada (descrição normalizada + marca) pendente, antes dos lotes da IA:

1. Primeira passada: `triagem.classificar` com a descrição original. SIM → sugestão de origem `regra`,
   confiança 0,99, motivo do núcleo.
2. Segunda passada, só se não deu SIM e se `aplicar_vocabulario` usou ao menos uma regra ativa: classifica a
   descrição reescrita. SIM ou TALVEZ_SIM com um único canônico → sugestão de origem `regra`, confiança
   0,95, motivo "Vocabulário: T1 → TIPO 1 (regra #12); mesmo nome de produto já validado".
3. O resto segue para a IA pelo fluxo atual (lotes de 50, cache, trava, tentativas).

Em `sombra`, os passos 1 e 2 só gravam a previsão (colunas da seção 5) e todos os itens vão à IA. Em `ativo`,
os itens resolvidos não vão à IA. Uma falha na triagem nunca interrompe a IA: o item cai no passo 3
(fail-open para a IA, nunca para o vínculo).

O carregamento do histórico em `triagem.carregar_contexto` passa a excluir os itens cujo vínculo veio da
confirmação de uma sugestão de origem `regra` (D6). O vocabulário aplica a substituição de palavras inteiras,
a sequência mais longa primeiro, numa única passada (sem encadear regras, para não entrar em ciclo).

### Aprendizagem (decisões 3 e 4 do PDF)

- O schema da tool em `app/ai/normalizador_produtos.py` ganha o campo opcional `mapeamentos`:
  `[{"de": "T1", "para": "TIPO 1"}]`, com instrução no system prompt de listar só abreviações ou grafias
  que expandiu ao montar o nome canônico. O campo é guardado na sugestão (`mapeamentos_ia`).
- Quando um humano **confirma** uma sugestão de origem `ia` com mapeamentos, `aprendizagem.py` gera regras
  candidatas, descartando: `de` igual a `para`; `de` que não aparece como palavras inteiras na descrição
  normalizada; `para` que não aparece no nome canônico; `de` só com dígitos ou unidade; `de` que é termo de
  marca; par que já existe no caso como ativa, proposta ou rejeitada (rejeitada não volta a ser proposta).
- **Prévia** (obrigatória antes de ativar): aplica o vocabulário ativo + a candidata a todos os itens do caso
  já vinculados por humano e informa quantos itens a regra toca, quantos passariam a cair num canônico
  diferente do vinculado (conflito) e quantos pendentes ela resolveria. Com conflito, a ativação é recusada.
- Ativar, rejeitar (motivo obrigatório) e desativar são rotas de administrador (`requer_administrador`) e
  geram `LogAuditoria` (`regra_vocabulario_ativada|rejeitada|desativada`).

### Crítico e métricas

- Na primeira revisão de cada sugestão, o crítico congela o resultado (colunas `primeira_revisao_*`), que
  nunca é reescrito. Acerto = canônico da primeira revisão igual ao sugerido.
- Cada execução da normalização (automática ou pelo botão) grava um `CicloAgente` (seção 5) com os
  contadores, e o `LogAuditoria` `normalizacao_execucao` ganha os mesmos números.
- Medidas do PEAS: cobertura por regra (% de chaves resolvidas sem IA), chamadas à IA e tokens por ciclo,
  tempo do ciclo, acurácia por origem (regra × IA), taxa de aprovação das regras propostas e agrupamentos
  incorretos (sugestões de regra rejeitadas ou corrigidas).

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
`server_default`).

**Tabela nova `regras_vocabulario`**: `id`, `cliente_caso_id` (FK), `termo_origem` e `termo_destino` (já
normalizados), `status` (`proposta`/`ativa`/`rejeitada`/`desativada`), `sugestao_origem_id` (FK, nula),
`previa` (JSON do último resultado), `motivo_rejeicao`, `substitui_regra_id`, `revisado_por_usuario_id`,
`revisado_em`, `vezes_usada` (default 0), `criado_em`. No máximo uma regra ativa por
(`cliente_caso_id`, `termo_origem`), garantida pelo código (MySQL não tem índice parcial).

**Colunas novas em `sugestoes_normalizacao`**: `origem` (`ia`/`regra`, `server_default 'ia'`),
`classe_triagem`, `motivo_triagem`, `canonico_previsto_id` (previsão em sombra), `regras_aplicadas` (JSON de
ids), `mapeamentos_ia` (JSON), `primeira_revisao_status`, `primeira_revisao_canonico_id`,
`primeira_revisao_em`.

**Tabela nova `ciclos_agente`**: `id`, `cliente_caso_id`, `modo`, `disparo` (`automatico`/`manual`),
`iniciado_em`, `encerrado_em`, `status`, `chaves_pendentes`, `itens_pendentes`, `resolvidas_sim_exato`,
`resolvidas_vocabulario`, `enviadas_ia`, `sugestoes_ia`, `tokens_entrada`, `tokens_saida`,
`regras_propostas`, `task_id`.

Configuração em `app/core/config.py`: `AGENTE_MODO` (padrão `desligado`), `AGENTE_DISPARO` (padrão
`manual`), `AGENTE_JANELA_SEGUNDOS` (padrão 60). No `.env` do clone: `ativo`, `automatico`, `60`.

## 6. API e telas

Rotas novas em `app/api/routes_agente.py` (`/api/agente`; leitura com `usuario_atual_ativo`, escrita com
`requer_administrador`):

- `GET /vocabulario?cliente_caso_id=&status=`
- `POST /vocabulario/{id}/previa`
- `POST /vocabulario/{id}/ativar`, `/rejeitar` (motivo obrigatório), `/desativar`
- `POST /vocabulario` (regra criada à mão pelo administrador, também com prévia obrigatória)
- `GET /metricas?cliente_caso_id=` (série por ciclo e totais)

`GET /api/produtos/sugestoes` passa a devolver `origem`, `motivo_triagem` e aceitar o filtro `origem`.

React (`Projeto/web/src/paginas/Produtos/`):

- Aba Sugestões: selo "Regra"/"IA", o motivo da regra e o filtro por origem.
- Aba nova "Vocabulário": regras propostas e ativas, a sugestão de origem, a prévia e os botões
  ativar/rejeitar/desativar (só administrador; os demais veem só leitura).
- Card "Agente" no topo da tela: modo, último ciclo, cobertura por regra e a curva de chamadas à IA por ciclo.

## 7. Avaliação para o trabalho

- Dados: um caso real anonimizado (CNPJ, razão social e nomes trocados) ou uma amostra de XMLs autorizada,
  dividida em três ou mais conjuntos de upload por período, para simular lotes em dias diferentes.
- Roteiro: lote 1 → revisão e aprovação de regras → lote 2 → … medindo cada ciclo. Em paralelo, os mesmos
  lotes no modo `sombra` dão a linha de base "só IA".
- Script: `python -m app.scripts.medir_normalizacao agente --caso N` imprime a tabela por ciclo (cobertura,
  chamadas, tokens, tempo, acurácia por origem, regras aprovadas/rejeitadas), sem descrições na saída padrão.
- Entregável: relatório em `docs/agente-normalizacao/avaliacao.md` com as curvas e a análise.

## 8. Fora do escopo

Streamlit; escopo global de regras; regras de unidade ou de marca no vocabulário; edição do
`triagem_nucleo.py` e a R7 (notas-sefaz); o alarme por caso do roadmap original; autorização por caso;
deploy em produção. Nada deste clone vai para o repositório do produto.
