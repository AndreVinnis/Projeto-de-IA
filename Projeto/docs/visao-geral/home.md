# 📌 Home - Sistema de Análise de Notas Fiscais (XML) com IA

Bem-vindo à documentação oficial do projeto na Wiki do GitHub. Este espaço centraliza todas as informações sobre o desenvolvimento do sistema de análise, reconciliação e consulta de notas fiscais eletrônicas (NF-e) para um escritório de advocacia tributarista.

---

## 📖 Visão Geral do Projeto

O sistema é uma solução web voltada para escritórios de advocacia tributarista, cujos clientes são frequentemente acusados pela Receita Federal de inconsistências em operações de compra e venda de produtos — como venda sem estoque correspondente ou produto comprado registrado com nome diferente do vendido, geralmente decorrentes de má gestão de estoque. A plataforma lê em lote (tipicamente mil ou mais arquivos) notas fiscais eletrônicas em XML, tanto de entrada (compras) quanto de saída (vendas), organiza esses dados em uma base estruturada e utiliza uma combinação de lógica determinística e Inteligência Artificial para permitir consultas em linguagem natural, identificar possíveis inconsistências de estoque e apoiar a defesa dos clientes com rastreabilidade completa.

## 💡 O Problema e a Solução

### O Cenário Atual (O Problema)

Na defesa de clientes autuados pela Receita Federal, os advogados tributaristas precisam analisar manualmente milhares de notas fiscais eletrônicas para reconstruir o histórico de compra e venda de cada produto. Esse processo é:
* **Extremamente demorado**, dado o volume de arquivos XML (mil+) envolvidos em cada caso.
* **Sujeito a erro humano**, já que a mesma mercadoria pode aparecer com descrições diferentes em notas distintas (ex: "ARROZ TIO JOAO 5KG" vs "ARR.TJ 5 KG").
* **Difícil de sustentar juridicamente**, por faltar rastreabilidade clara entre o número apresentado e a nota fiscal de origem.

### A Abordagem Proposta (A Solução)

A plataforma automatiza a leitura, organização e cruzamento das notas fiscais da seguinte forma:
1. **Extração determinística:** os XMLs de NF-e são processados por um parser determinístico (não por IA), já que o schema da NF-e é público, estável e padronizado.
2. **Normalização assistida por IA:** descrições inconsistentes do mesmo produto são agrupadas via LLM (Claude, Anthropic), que recebe a lista de produtos canônicos candidatos do caso como contexto e decide, para cada descrição, se ela corresponde a um canônico existente ou representa um produto novo. Em catálogos pequenos essa lista é o catálogo inteiro; em catálogos grandes, um pré-filtro por similaridade de embeddings (Gemini) reduz a lista aos candidatos mais prováveis antes do prompt (ver [Instruções do projeto](instrucoes-do-projeto.md)). Sempre com **revisão humana obrigatória** antes de qualquer correspondência ser considerada definitiva.
3. **Reconciliação por lógica pura:** um motor determinístico cruza entradas e saídas por produto, calcula saldo de estoque e sinaliza inconsistências (venda sem estoque, produto sem entrada correspondente etc.) — a IA **nunca decide** o que é inconsistência.
4. **Consulta em linguagem natural:** o advogado pergunta por um produto e recebe notas em que ele aparece, quantidade, valor total, preço e categoria, traduzido de linguagem natural para SQL somente leitura.
5. **Explicação em linguagem legível:** a IA resume os achados estruturados em texto claro para o advogado, apontando pontos de atenção **sem tirar conclusões jurídicas ou de culpa**.

> ⚠️ **Princípio central:** a IA nunca declara fraude, má-fé ou conclusão jurídica. Ela apenas aponta padrões que merecem verificação humana — essa restrição deve estar explícita no prompt do sistema.

---

## 🎯 Requisitos Funcionais (RF)

### Módulo de Ingestão
* **RF-001 (Upload em Lote):** O sistema deve permitir o upload de mil ou mais arquivos XML de NF-e (entradas e saídas) sem travar a aplicação, processando-os de forma assíncrona em background.
* **RF-002 (Status de Processamento):** O usuário deve poder acompanhar o status do processamento (ex: *Processando*, *Concluído*, *Erro*) após o upload.

### Módulo de Normalização
* **RF-003 (Agrupamento de Produtos):** O sistema deve sugerir, via IA (LLM), o agrupamento de descrições de produtos equivalentes vindas de notas diferentes.
* **RF-004 (Revisão Humana):** Toda correspondência de produto sugerida pela IA deve ser exibida com descrição original, nome canônico sugerido e nível de confiança, exigindo aprovação humana antes de ser considerada definitiva.

### Módulo de Consulta (Advogado)
* **RF-005 (Consulta por Produto):** O usuário deve poder perguntar por um produto (em linguagem natural) e receber notas em que ele aparece, quantidade, valor total, preço e categoria.
* **RF-006 (Tradução Linguagem Natural → SQL):** As perguntas do usuário devem ser traduzidas em consultas SQL somente leitura sobre o banco já populado (nunca sobre o XML bruto).

### Módulo de Reconciliação
* **RF-007 (Motor de Reconciliação):** O sistema deve calcular, por lógica determinística, o saldo de entrada/saída por produto e sinalizar inconsistências (venda sem estoque correspondente, produto sem entrada correspondente etc.).
* **RF-008 (Resumo em Linguagem Natural):** A IA deve traduzir os achados estruturados da reconciliação em texto legível, resumindo e apontando pontos de atenção, sem declarar conclusões definitivas.

### Módulo de Acesso e Auditoria
* **RF-009 (Log de Auditoria):** O sistema deve registrar pergunta do usuário → SQL gerado → resultado retornado, além de quem consultou o quê e quando.

---

## ⚙️ Requisitos Não Funcionais (RNF)

* **RNF-001 (Arquitetura):** O sistema deve seguir um pipeline claro que separa etapas determinísticas (parsing, reconciliação) de etapas assistidas por IA (normalização, consulta, explicação).
* **RNF-002 (Tecnologia Base):** Backend em **Python**, com **FastAPI** para a API, **lxml** para parsing de XML e **Celery + Redis** para processamento em lote/background.
* **RNF-003 (Segurança de IA/SQL):** SQL gerado pela IA nunca deve ser executado diretamente — deve ser validado contra whitelist de tabelas/colunas, restrito a comandos `SELECT`, e executado sobre uma conexão de banco **somente leitura**. Detalhes de cada camada em [Segurança](../seguranca/seguranca.md).
* **RNF-004 (Rastreabilidade):** Cada item consultado deve ser rastreável até a nota fiscal de origem via chave de acesso da NF-e (única e verificável na SEFAZ).
* **RNF-005 (Persistência):** Banco de dados relacional **MySQL**, com ORM **SQLAlchemy**.
* **RNF-006 (Autenticação):** Autenticação robusta (ex: `fastapi-users` ou OAuth), com controle de acesso por cliente/caso.
* **RNF-007 (Virtualização):** Todo o ecossistema (API, worker, banco, broker, frontend) deve ser containerizado utilizando **Docker/Docker Compose**.
* **RNF-008 (IA):** Uso do SDK Anthropic (Claude) para normalização de produtos, tradução linguagem natural → SQL e geração de explicações; SDK Google Gemini (`google-genai`) para geração de embeddings, usados como pré-filtro de similaridade em catálogos grandes.

## 🧱 Stack Tecnológica

| Camada | Ferramenta |
|---|---|
| Backend/API | FastAPI |
| Parsing XML | lxml |
| Processamento em lote | Celery + Redis |
| Banco de dados | MySQL |
| ORM | SQLAlchemy |
| Busca por similaridade (embeddings) | Gemini embeddings como pré-filtro de candidatos em catálogos grandes (acima de 150 produtos canônicos no caso); catálogos pequenos continuam indo inteiros no prompt (ver [Instruções do projeto](instrucoes-do-projeto.md) e [Arquitetura](../arquitetura/arquitetura.md)) |
| IA generativa (normalização, NL→SQL, explicação) | SDK Anthropic Claude (`anthropic`) |
| Frontend (MVP) | Streamlit |
| Frontend (produto maduro) | React |
| Infraestrutura | Docker / Docker Compose |

## 🔜 Próximos Passos em Aberto

1. ~~Definir estrutura dos containers Docker (API, worker, banco, broker, frontend)~~ — **feito**, ver [Arquitetura](../arquitetura/arquitetura.md).
2. ~~Resolver a questão de embeddings/busca por similaridade~~ — **resolvido:** para catálogos pequenos, o Claude recebe a lista de produtos canônicos existentes do caso diretamente no prompt; para catálogos grandes (acima de 150 canônicos no caso), um pré-filtro por embeddings (Gemini) reduz a lista antes do prompt, sem banco vetorial dedicado — vetor guardado como BLOB float32 no próprio `ProdutoCanonico` (ver [Instruções do projeto](instrucoes-do-projeto.md) e [Arquitetura](../arquitetura/arquitetura.md)).
3. Desenhar o esquema das tabelas (`notas`, `itens`, `produto_canonico`, `achados_reconciliacao`) — modelos de `notas`, `itens_nota`, `produtos_canonicos` e `sugestoes_normalizacao` já implementados; `achados_reconciliacao` ainda em aberto.
4. Detalhar as regras do motor de reconciliação (critérios de sinalização de inconsistência).
5. Definir fluxo de upload → processamento → status — feito para upload de NF-e e para normalização de produtos.

---
*Nota: Esta documentação serve como referência viva para a equipe de desenvolvimento durante todo o ciclo de vida do projeto.*