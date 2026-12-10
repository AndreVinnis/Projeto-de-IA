# 🏗️ Arquitetura do Sistema

Esta página detalha a arquitetura técnica do Sistema de Análise de Notas Fiscais (XML) com IA: camadas do pipeline, estrutura de containers, fluxo de dados e decisões técnicas que sustentam essas escolhas.

---

## 🧭 Princípio Arquitetural Central

A arquitetura separa deliberadamente **o que é determinístico** do **que é assistido por IA**:

| Camada | Determinística | Assistida por IA |
|---|:---:|:---:|
| Extração de dados do XML | ✅ | |
| Normalização de nomes de produtos | | ✅ (com revisão humana) |
| Cálculo de saldo e detecção de inconsistência | ✅ | |
| Consulta em linguagem natural | | ✅ (gera SQL, não decide dados) |
| Explicação dos resultados ao advogado | | ✅ (resume, nunca conclui) |

Essa separação existe porque o schema da NF-e é público e estável — usar IA para extrair dados seria mais lento, mais caro e sujeito a alucinação sem necessidade. Já a detecção de inconsistência e qualquer conclusão jurídica **nunca** podem depender de uma decisão de IA, por motivos de confiabilidade e sustentação jurídica.

---

## 🔄 Fluxo de Dados (Pipeline)

### 1. Processamento e Ingestão
* **Entrada:** O sistema recebe **XML de Entrada (compras)** e **XML de Saída (vendas)**.
* Ambos passam pelo **Parser Determinístico (lxml)**.
* Os dados extraídos seguem para a **Normalização de Produtos (IA/LLM)**.
* Uma **Revisão Humana** é solicitada (o advogado aprova?):
  * **Se Rejeitado/Ajustado:** Volta para a etapa de normalização.
  * **Se Aprovado:** Os dados são gravados no **Banco de Dados Estruturado (MySQL)**.

### 2. Reconciliação
* O **Banco de Dados** alimenta o **Motor de Reconciliação (lógica pura)**.
* O motor gera **Achados de Reconciliação (inconsistências sinalizadas)**.
* Esses achados são gravados de volta no **Banco de Dados Estruturado**.

### 3. Consulta e Interação
* O **Advogado (usuário final)** envia uma pergunta.
* A **Camada de Consulta (IA: linguagem natural → SQL)** recebe a pergunta e gera um **SQL validado (whitelist + somente leitura)**.
* O SQL validado é executado no **Banco de Dados Estruturado**.
* O resultado da consulta vai para a **Camada de Explicação (IA resume, nunca conclui)**.
* A explicação final é entregue de volta ao **Advogado**.

### Descrição das camadas

1. **Parser determinístico (lxml):** lê os XMLs de NF-e e extrai os campos padronizados (`<det>`, `<prod>`, `<xProd>`, `<qCom>`, `<vProd>`, `<NCM>`, `<CFOP>` etc.), tanto de notas de entrada quanto de saída.
2. **Normalização de produtos (IA + revisão humana):** agrupa descrições diferentes do mesmo produto usando LLM (Claude, Anthropic) — o modelo recebe como contexto uma lista de produtos canônicos candidatos do caso (o catálogo inteiro em casos pequenos; nos grandes, um pré-filtro por embeddings reduz aos candidatos mais similares antes do prompt, ver seção de decisões técnicas) e sugere, para cada descrição nova, um canônico existente ou um produto novo. Cada sugestão é exibida com descrição original, nome canônico proposto e nível de confiança — **nada é gravado como definitivo sem aprovação humana**.
3. **Motor de reconciliação (lógica pura):** cruza entradas e saídas por produto canônico, calcula saldo de estoque e aplica regras determinísticas para sinalizar inconsistências (ex: venda sem estoque correspondente, produto vendido sem entrada equivalente).
4. **Banco de dados estruturado (MySQL):** armazena notas, itens, produtos canônicos e achados de reconciliação — é a única fonte consultada pela camada de IA (nunca o XML bruto).
5. **Camada de consulta (IA → SQL):** traduz a pergunta do advogado em SQL somente leitura, validado contra whitelist antes de ser executado.
6. **Camada de explicação (IA):** transforma o resultado estruturado da consulta/reconciliação em texto legível, resumindo achados e sinalizando pontos de atenção, sem declarar conclusão de fraude ou má-fé.

---

## 🐳 Estrutura de Containers (Docker Compose)

### Topologia de Comunicação de Rede
* **`frontend`** ➡️ faz requisições para a **`api`**
* **`api`** ➡️ comunica-se com **`broker`** e **`db`**, e chama a API da Anthropic (Claude) para a tradução de linguagem natural → SQL
* **`broker`** ➡️ enfileira tarefas para o **`worker`**
* **`worker`** ➡️ processa e salva dados no **`db`**, e chama a API da Anthropic (Claude) para normalização de produtos e a do Gemini para embeddings (pré-filtro de similaridade)

### Tabela de Serviços

| Serviço | Container | Responsabilidade |
|---|---|---|
| **Frontend** | `frontend` | Interface do usuário (Streamlit no MVP; React na versão madura). |
| **API** | `api` (FastAPI) | Recebe requisições HTTP, autentica usuários, orquestra consultas e delega processamento pesado ao worker. |
| **Worker** | `worker` (Celery) | Processa em background: parsing de XML em lote, normalização via IA, motor de reconciliação. |
| **Broker** | `broker` (Redis) | Fila de mensagens entre a `api` e o `worker`. |
| **Banco de Dados** | `db` (MySQL) | Banco relacional — armazena notas, itens, produtos canônicos e achados. |

> ~~Banco Vetorial (`vector-store`)~~ — **removido do escopo:** o pré-filtro por embeddings roda em Python/numpy sobre a coluna `embedding` (`LargeBinary`, vetor float32) de `ProdutoCanonico`, no próprio MySQL 8.0 já usado pelo resto do sistema, sem precisar de um serviço de banco vetorial dedicado (ver decisão em [Instruções do projeto](../visao-geral/instrucoes-do-projeto.md)).

> Cada serviço roda em container isolado, orquestrado via Docker Compose em desenvolvimento (e possivelmente Kubernetes ou similar em produção, a definir).

---

## 📤 Fluxo de Upload e Processamento (Sequência)

Abaixo está o passo a passo de como o sistema se comporta quando o usuário envia os arquivos:

1. **Advogado** faz upload de um lote de XMLs (1.000+ arquivos) para a **API**.
2. **API** responde imediatamente ao Advogado com *HTTP 202 Accepted ("processando")*.
3. **API** enfileira o job de processamento no **Broker (Redis)**.
4. **Broker** distribui o job para o **Worker (Celery)** trabalhar em background.
5. **Worker** executa o Parser dos XMLs utilizando *lxml*.
6. **Worker** executa a etapa de normalização de produtos utilizando IA.
7. **Worker** grava as notas, itens e as sugestões de produto canônico no **Banco de Dados (MySQL)**.
8. **Worker** aciona o motor de reconciliação interno.
9. **Worker** grava os achados de reconciliação (inconsistências) no **Banco de Dados**.
10. **Worker** atualiza o status final do job de processamento.
11. **Advogado** (via interface) consulta o status do envio na **API**.
12. **API** retorna "Concluído" e envia a notificação para o usuário.

*O upload nunca bloqueia a aplicação: a API apenas enfileira o trabalho e responde imediatamente, enquanto o worker processa em background e atualiza o status consultável pelo usuário.*

---

## 📡 Endpoints da API Implementados

| Método | Rota | Responsabilidade |
|---|---|---|
| `POST` | `/api/notas/upload` | Recebe um lote de arquivos XML (multipart), salva em disco e enfileira uma task Celery (`processar_xml_nfe`) por arquivo. Responde de imediato com `lote_id` e a lista de `task_ids`. |
| `GET` | `/api/notas/upload/{task_id}/status` | Consulta o status de uma task de processamento de XML. |
| `POST` | `/api/produtos/normalizar` | Dispara, de forma assíncrona, a task `normalizar_produtos_pendentes` (Celery) para todos os itens sem `produto_canonico`, opcionalmente restrita a um `cliente_caso_id`. O campo opcional `nomes` (até 50, com até 200 caracteres cada) liga o filtro por nome: só os itens parecidos com algum nome vão para a IA. |
| `GET` | `/api/logs-auditoria/{id}/aprovacoes-filtro` | Lista paginada (só administrador) dos itens aprovados pelo filtro por nome numa execução, com descrição, nome correspondente e similaridade. |
| `GET` | `/api/produtos/normalizar/{task_id}/status` | Consulta o status/resultado da task de normalização. |
| `GET` | `/api/produtos/sugestoes` | Lista `SugestaoNormalizacao` por `status` (padrão `pendente`), opcionalmente filtrado por `cliente_caso_id`, para revisão humana. |
| `POST` | `/api/produtos/sugestoes/{id}/confirmar` | Aprova uma sugestão: grava `produto_canonico_id` no item e marca a sugestão como `confirmado`. |
| `POST` | `/api/produtos/sugestoes/{id}/rejeitar` | Marca a sugestão como `rejeitado`; o item permanece sem `produto_canonico_id`. |

> A task `normalizar_produtos_pendentes` deduplica os itens pendentes pela `descricao_original` normalizada, chama a Anthropic (Claude Sonnet 5) em lotes de até 50 descrições (`TAMANHO_LOTE_IA`), cria `ProdutoCanonico` novos quando a IA não encontra correspondência, e sempre grava as sugestões como `pendente` — a IA nunca atualiza `item.produto_canonico_id` diretamente. Quando o catálogo de canônicos do caso passa de `LIMIAR_FILTRO_EMBEDDING` (150), a lista de candidatos enviada em cada lote deixa de ser o catálogo inteiro e passa a ser a união dos `TOP_K_CANDIDATOS` (15) canônicos mais similares (embedding + cosseno) a cada descrição do lote, capada em `MAX_CANDIDATOS_POR_LOTE` (150) — ver `app/ai/embeddings.py`.

---

## 🔐 Camadas de Segurança na Arquitetura

* **SQL gerado por IA nunca é executado diretamente** — passa por validação contra whitelist de tabelas/colunas permitidas e é restrito a comandos `SELECT`.
* **Conexão de banco somente leitura** para a camada de consulta, como proteção adicional mesmo em caso de erro da IA.
* **Log de auditoria completo:** pergunta do usuário → SQL gerado → resultado retornado, permitindo sustentar como um número foi obtido.
* **Rastreabilidade por nota/item** via chave de acesso da NF-e (única e verificável na SEFAZ).
* **Autenticação e controle de acesso** por cliente/caso — cada advogado só acessa os casos atribuídos a ele.

---

## 🧩 Decisões Técnicas e Pontos em Aberto

* **MySQL em vez de PostgreSQL:** decisão já tomada; invalidava o plano original de usar `pgvector` para busca por similaridade de embeddings. **Resolvido (atualizado em 2026-09-14):** a normalização usa embeddings como pré-filtro, mas sem depender de `pgvector` nem de upgrade para MySQL 9.x (que teria tipo `VECTOR` nativo) — o embedding de cada `ProdutoCanonico` fica na própria coluna `embedding` (`LargeBinary`, vetor float32 serializado via `numpy.tobytes()`, acompanhado de `embedding_modelo` — migrado de uma representação JSON anterior pela migração `5f2e9a1c7d34`) e a similaridade de cosseno é calculada em Python/numpy no worker, no momento da normalização. Catálogos pequenos continuam recebendo o catálogo inteiro no prompt do Claude, como antes; só catálogos acima de `LIMIAR_FILTRO_EMBEDDING` passam pelo pré-filtro. Ver `app/ai/embeddings.py` e `app/ai/normalizador_produtos.py`.
* **Provedor de IA generativa:** trocado de Anthropic (Claude) para Google Gemini (`google-genai`) e, depois, de volta para Anthropic (**atualizado em 2026-09-27**). Na fase Gemini, a normalização usava `client.models.generate_content` com `response_mime_type="application/json"` e `response_schema` (saída estruturada validada por Pydantic) — a alternativa `client.interactions.create` com `response_format` foi testada primeiro, mas o SDK não a suporta para a Gemini API (o modelo respondia com texto livre em vez de JSON estruturado). Na implementação atual, `normalizador_produtos.py` e `consulta_nl_sql.py` chamam `client.messages.create` (SDK `anthropic`, modelo `claude-sonnet-5`) com **tool-use forçado** (`tool_choice={"type": "tool", ...}`) como mecanismo de saída estruturada: o SDK devolve o JSON já parseado no bloco `tool_use.input`, validado contra os mesmos schemas Pydantic de antes. `thinking` é desligado nas duas chamadas, porque as regras de cada tarefa já são explícitas no prompt. O retry passou a viver em `app/ai/anthropic_retry.py`, separado do `gemini_retry.py` que continua servindo só `embeddings.py`. Gemini permanece como único provedor de embeddings — essa parte não mudou (ver decisão de MySQL/embeddings acima).
* **Frontend em duas fases:** Streamlit para o MVP (rapidez de entrega), migração para React na versão madura — isso implica que a API deve ser desacoplada do frontend desde o início (contrato REST bem definido). **Estado atual:** os dois frontends são mantidos em paralelo, mas o React já está bem à frente — tem telas que o Streamlit nunca ganhou (Clientes/Casos, Configurações, Aprovação de Cadastros, Notas Fiscais/Itens dedicados) e é o único coberto por CI (typecheck + build). Vale decidir se e quando o Streamlit é descontinuado.
* **Escalabilidade do worker:** como o volume de upload é de mil+ arquivos por lote, vale considerar paralelismo de workers Celery e particionamento por lote/caso.

---

## 🔜 Próximos Passos Relacionados à Arquitetura

1. ~~Decidir a estratégia de armazenamento/busca de embeddings~~ — resolvido: embedding em `LargeBinary` (float32) no próprio `ProdutoCanonico`, similaridade calculada em numpy no worker, sem banco vetorial dedicado (ver seção de pontos em aberto).
2. Detalhar o `docker-compose.yml` com todos os serviços, variáveis de ambiente e volumes.
3. Definir se o ambiente de produção usará orquestração adicional (ex: Kubernetes) ou apenas Docker Compose.
4. Especificar contratos de API (endpoints REST) entre frontend e backend — endpoints de upload de notas e de normalização de produtos já implementados (ver seção "Endpoints da API Implementados" acima); consulta em linguagem natural e reconciliação ainda em aberto.

---
*Ver também: [Home](../visao-geral/home.md) para visão geral do projeto.*