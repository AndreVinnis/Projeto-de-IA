# Divisão do trabalho

Quatro frentes, uma por pessoa da equipe, e a R0 antes delas. O escopo técnico está em
[`escopo.md`](escopo.md).

| Frente | Responsável | Componentes do agente | Entrega |
|---|---|---|---|
| R0. Contratos | André | Migration, tipos, ganchos e registro do ciclo | A base que as quatro frentes compartilham |
| 1. Programa do agente, disparo e crítico | Myllena | Estado, `agente.passo()`, atuadores, janela de 60 s, primeira revisão, métricas | O agente decide e age sozinho a cada evento, e é medido |
| 2. Elemento de desempenho | André | Vocabulário aplicado, triagem regra × IA, sugestões de origem `regra`, modo sombra | Itens cobertos não vão à IA |
| 3. Aprendizagem | Wellington | Mapeamentos da IA, regras candidatas, prévia, rotas do vocabulário | O vocabulário cresce com aprovação humana |
| 4. Interface e avaliação | Rafael | Telas React, dados de teste, roteiro e relatório de avaliação | A equipe vê e mede o agente |

A integração de ponta a ponta fica com o André.

## Ordem

```mermaid
flowchart LR
    R0["R0 · contratos<br/>(todos revisam)"] --> F1[Frente 1]
    R0 --> F2[Frente 2]
    R0 --> F3[Frente 3]
    R0 --> F4[Frente 4]
    F1 --> INT["Integração<br/>ponta a ponta"]
    F2 --> INT
    F3 --> INT
    F4 --> INT
    INT --> AV[Avaliação e relatório]
```

**R0, contratos (antes de tudo, com o André, revisada por todos).** Fixa o que as frentes compartilham,
para trabalharem em paralelo sem conflito:

- a **única migration** do agente (tabelas e colunas da seção 5 do escopo) e os modelos SQLAlchemy;
- as configurações `AGENTE_MODO`, `AGENTE_DISPARO` e `AGENTE_JANELA_SEGUNDOS`;
- o pacote `app/agente/` com os tipos de percepção, ação e estado e as assinaturas das funções de cada
  componente (corpo com `NotImplementedError`), mais os testes de contrato;
- os tipos TypeScript das respostas novas da API, para a Frente 4 começar com dados simulados;
- os ganchos que o worker e as rotas chamam (`app/agente/ganchos.py`), a exclusão de caso e a transferência
  de canônico ajustadas às tabelas novas e `origem` na lista de sugestões;
- o registro do `CicloAgente` no início e no fim de cada execução (automática ou pelo botão), que as frentes
  1 e 2 usam desde o começo.

O plano está em [`rodadas/R0-contratos.md`](rodadas/R0-contratos.md).

Depois da R0, nenhuma frente cria migration sozinha: se precisar de coluna nova, combina com a equipe e
entra uma migration de cada vez, na ordem da cadeia.

## O que cada frente faz

### Frente 1 (Myllena): programa do agente, disparo e crítico

- `estado.py`, `agente.py` (a política: percepção → ações) e `atuadores.py`.
- Janela de 60 s: chave no Redis, task `agente_janela_expirou`, gancho em
  `_disparar_varredura_se_lote_terminou`, reagendamento quando a trava da normalização está ocupada.
- `critico.py`: congelamento da primeira revisão e cálculo das métricas.
- `routes_agente_metricas.py` (`GET /api/agente/metricas`) e o subcomando `medir_normalizacao agente`.
- Testes da política sem banco (tabela de percepção → ações esperadas) e da janela com o Redis simulado.

### Frente 2 (André): elemento de desempenho

- `vocabulario.py` (função pura `aplicar_vocabulario`, com testes de casos de borda).
- `desempenho.py`: as duas passadas da triagem, chamando `app/contagem/triagem.py` (sem editar o núcleo).
- Exclusão do histórico dos vínculos vindos de sugestão de origem `regra` (D6), em `triagem.carregar_contexto`.
- Criação das sugestões de origem `regra` em `ativo` e das previsões em `sombra`, dentro de
  `_normalizar_produtos_pendentes`, antes dos lotes da IA, com fail-open para a IA.
- Integração de ponta a ponta das quatro frentes.

### Frente 3 (Wellington): aprendizagem

- Campo `mapeamentos` no schema da tool e no system prompt do normalizador; gravação em `mapeamentos_ia`.
- `aprendizagem.py`: regras candidatas ao confirmar sugestão da IA (gancho nas rotas de revisão, depois do
  commit), filtros de descarte e prévia.
- `routes_agente.py`: vocabulário (listar, prévia, ativar, rejeitar, desativar, criar).
- Em `agente.py` e `atuadores.py`, arquivos da Frente 1, acrescenta os ramos de `DecisaoSugestao` e
  `DecisaoRegra`, combinando antes com a Myllena.

### Frente 4 (Rafael): interface e avaliação

- React: selo e filtro de origem na aba Sugestões, aba Vocabulário e card do agente na tela de Produtos.
- Dados de teste: caso anonimizado ou amostra autorizada, dividida em conjuntos de upload por período.
- Roteiro de avaliação (lotes sucessivos e linha de base em sombra) e o relatório `avaliacao.md`.
- Liga o trabalho ao PDF: tabela PEAS → código e capturas de tela para a apresentação.

## Convenções

- Branch base `feat/agente-normalizacao`; cada frente trabalha em `feat/agente-f1-...`, `feat/agente-f2-...`
  etc. e integra na base por merge local ou PR **no repositório da equipe**, nunca no do produto.
- Rodadas pequenas, cada uma com plano curto em [`rodadas/`](rodadas/), testes no pytest e um commit.
- Código, comentários, commits e docs em pt-BR, como no resto do projeto.
- Antes de integrar: `pytest -v` verde e, se mexeu no React, `npx tsc --noEmit` e `npm run build`.
