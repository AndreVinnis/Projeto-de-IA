# Sistema de Análise de Notas Fiscais (XML) com IA para Escritório Tributarista

## Contexto e objetivo

Sistema web para um escritório de advocacia tributarista, cujos clientes são
acusados pela Receita Federal de inconsistências em compra e venda de
produtos (venda sem estoque correspondente, produto comprado registrado com
nome diferente do vendido), geralmente causadas por má gestão de estoque.

O sistema deve:
- Ler em lote (tipicamente mil+ arquivos) notas fiscais eletrônicas em XML,
  tanto de entrada (compras) quanto de saída (vendas).
- Permitir que o usuário (advogado) pergunte por um produto e receba: notas
  em que ele aparece, quantidade, valor total, preço, categoria.
- Identificar e sinalizar possíveis inconsistências entre entradas e saídas
  (reconciliação de estoque), como base para a defesa do cliente.
- Futuramente: gráficos e resumos visuais dos dados.

## Público-alvo

Escritório de advocacia tributarista. Múltiplos advogados/usuários,
possivelmente com múltiplos clientes/casos cada. Dado sensível e com
potencial uso como evidência/base de argumentação jurídica — exige
rastreabilidade e auditoria.

## Onde a IA agrega valor (e onde não deve ser usada)

**Não usar IA para:**
- Extração de dados do XML da NF-e. O schema da NF-e é público, estável e
  padronizado (mesmas tags — `<det>`, `<prod>`, `<xProd>`, `<qCom>`,
  `<vProd>`, `<NCM>`, `<CFOP>` etc. — para qualquer emitente). Extração deve
  ser feita com parser XML determinístico. Usar IA aqui seria mais lento,
  mais caro e sujeito a erro/alucinação sem necessidade.
- Detecção de inconsistência em si. Isso deve ser calculado por lógica
  determinística (motor de reconciliação), não "decidido" pela IA.
- Concluir fraude ou má-fé. A IA nunca deve declarar culpa ou conclusão
  jurídica — apenas apontar padrões e pontos que merecem verificação
  humana. Isso deve estar explícito no prompt do sistema.

**Usar IA para:**
1. **Normalização de produtos** — agrupar descrições inconsistentes do
   mesmo produto (ex: "ARROZ TIO JOAO 5KG" vs "ARR.TJ 5 KG") via LLM
   (Claude, Anthropic): o modelo recebe uma lista de produtos canônicos
   candidatos do caso como contexto e decide, para cada descrição nova, se
   ela corresponde a um canônico existente (`produto_canonico_id`) ou
   representa um produto novo. Para catálogos pequenos essa lista é o
   catálogo inteiro do caso; para catálogos grandes, um pré-filtro por
   similaridade de embeddings reduz a lista aos candidatos mais prováveis
   antes de montar o prompt (ver "Decisões técnicas atualizadas" abaixo) —
   a IA generativa continua sendo quem decide o match final, incluindo
   dizer "nenhum destes, é produto novo". Sempre com **revisão humana
   obrigatória** das correspondências antes de considerá-las definitivas
   (mostrar descrição original + nome canônico + nível de confiança).
   Também usada para sugerir categoria do produto quando não explícita na
   nota.
2. **Linguagem natural → SQL** — traduzir a pergunta do usuário em uma
   consulta estruturada sobre o banco de dados já populado (não sobre o
   XML bruto).
3. **Explicação e resumo dos resultados** — depois que a lógica
   determinística filtra os dados e o motor de reconciliação gera achados
   estruturados, a IA traduz isso em texto legível para o advogado,
   resumindo e apontando pontos de atenção, sem tirar conclusões
   definitivas.

## Cuidados de segurança para a IA gerar SQL

- Nunca executar o SQL gerado pela IA diretamente. Validar contra uma
  whitelist de tabelas/colunas permitidas.
- Bloquear qualquer comando que não seja `SELECT`.
- Usar uma conexão de banco **somente leitura** como camada extra de
  proteção (mesmo que a IA erre, o banco recusa alterações).
- Manter log de auditoria: pergunta do usuário → SQL gerado → resultado
  retornado. Importante para poder sustentar como um número foi obtido.
- Manter rastreabilidade por nota/item usando a chave de acesso da NF-e
  (única e verificável na SEFAZ).

## Arquitetura do pipeline

```
XML (entradas + saídas)
   → Parser determinístico (extrai dados brutos)
   → Normalização de produtos (IA/LLM + revisão humana)
   → Motor de reconciliação (lógica pura — calcula saldo entrada/saída,
     sinaliza inconsistências: venda sem estoque, produto sem entrada
     correspondente, etc.)
   → Banco de dados estruturado (notas, itens, produto_canonico,
     achados_reconciliacao)
   → Camada de consulta (IA: linguagem natural → SQL, somente leitura)
   → Camada de explicação (IA: resume achados e resultados — nunca
     conclui, só sinaliza pontos de atenção)
```

## Decisão: Web (não aplicativo)

Sistema web, não app desktop/mobile. Motivos:
- Processamento pesado (parsing de mil+ XMLs, reconciliação, chamadas de
  IA) deve rodar em servidor, não no dispositivo do usuário.
- Múltiplos usuários do escritório precisam de acesso centralizado com
  controle de permissão por cliente/caso.
- Dado sensível é mais fácil de auditar e proteger centralizado do que
  espalhado em instalações locais.
- Abre caminho natural para integrações futuras via API.

Se exigência de sigilo extremo (dados não podem sair da máquina local)
surgir no futuro, ainda é possível manter a arquitetura web rodando
localmente (servidor local + navegador), sem precisar virar app nativo.

## Decisões técnicas atualizadas

- **Infraestrutura**: Docker (containerização de todos os serviços).
- **Banco de dados**: MySQL (trocado de PostgreSQL), versão 8.0 — sem tipo
  `VECTOR` nativo (só existe a partir do MySQL 9.x) e sem `pgvector` (era
  específico do Postgres).
  - **Decisão (atualizada em 2026-09-14):** a normalização usa embeddings
    como pré-filtro, mas sem upgrade de MySQL nem banco vetorial externo.
    Cada `ProdutoCanonico` guarda seu embedding na própria coluna
    `embedding` (`LargeBinary`, vetor float32 serializado via
    `numpy.tobytes()`, com uma coluna `embedding_modelo` companheira
    registrando qual modelo Gemini gerou o vetor — era `JSON` originalmente,
    migrado para esse formato pela migração
    `5f2e9a1c7d34_embedding_blob_float32_e_modelo`) e a similaridade de
    cosseno é calculada em Python/numpy no momento da normalização — sem
    índice ANN dedicado,
    porque o catálogo é escopado por `cliente_caso_id` e por caso tende a
    ficar na casa de centenas/milhares de vetores, volume que uma
    varredura vetorizada resolve sem problema.
    - Catálogos pequenos (até `LIMIAR_FILTRO_EMBEDDING = 150` produtos
      canônicos no caso) continuam recebendo o catálogo inteiro no prompt,
      como antes — sem custo extra de embedding e sem risco de perder
      precisão nesse regime.
    - Catálogos maiores: o worker gera o embedding de cada descrição nova
      e, por lote, monta a lista de candidatos como a união dos
      `TOP_K_CANDIDATOS = 15` canônicos mais similares a cada descrição do
      lote (capada em `MAX_CANDIDATOS_POR_LOTE = 150`) — é essa lista
      reduzida, não o catálogo inteiro, que vai no prompt. Isso mantém o
      custo em tokens sob controle conforme o catálogo cresce.
    - Todo `ProdutoCanonico` novo (criado pela IA ou manualmente via
      `POST /canonicos`) já nasce com embedding. Canônicos pré-existentes
      recebem o embedding via `app/scripts/backfill_embeddings.py`,
      rodado uma vez por ambiente.
    - Limitação conhecida: se o pré-filtro não trouxer o candidato certo
      no top-K, a IA pode propor um canônico duplicado em vez de
      reaproveitar o existente — não é um erro silencioso, só mais um item
      para a revisão humana, que continua sendo o portão de gravação.
    - Ver `app/ai/embeddings.py` (geração de embedding e seleção de
      candidatos) e `app/workers/tasks.py::normalizar_produtos_pendentes`
      (orquestração do pré-filtro).
- **Provedor de IA generativa (atualizado em 2026-09-27):** normalização de
  produtos e tradução linguagem natural → SQL rodam agora em **Claude
  Sonnet 5** (SDK `anthropic`, `client.messages.create` com tool-use
  forçado para saída estruturada), voltando ao provedor original do
  projeto depois de uma passagem pelo Gemini (ver "Provedor de IA" em
  [Arquitetura](../arquitetura/arquitetura.md) para o histórico completo). O Gemini continua
  como único provedor de embeddings — a mudança não afeta o pré-filtro de
  similaridade descrito acima.

### Stack sugerida (Python)

| Camada | Ferramenta |
|---|---|
| Backend/API | FastAPI |
| Parsing XML | lxml |
| Processamento em lote | Celery + Redis |
| Banco de dados | MySQL |
| ORM | SQLAlchemy |
| Busca por similaridade (embeddings) | Gemini embeddings + cosseno em numpy (pré-filtro, ver decisão acima) |
| IA generativa (normalização, NL→SQL) | SDK Anthropic Claude (`anthropic`) |
| Frontend (MVP) | Streamlit |
| Frontend (produto maduro) | React |
| Infraestrutura | Docker / Docker Compose |

### Processamento em lote

Upload de mil+ arquivos não deve travar a aplicação. Fluxo:
usuário faz upload → API responde "processando" → worker (Celery)
processa em background → usuário recebe status/notificação quando
concluído.

### Segurança e controle de acesso

- Autenticação robusta (ex: `fastapi-users` ou OAuth) — implementado via
  `fastapi-users`, com aprovação de cadastro por administrador.
- Log de auditoria completo: quem consultou o quê e quando — implementado
  (`LogAuditoria`).
- **Controle de acesso por cliente/caso — decisão (2026-09-05): não
  implementar.** Qualquer usuário autenticado e aprovado enxerga e opera
  sobre todos os clientes/casos cadastrados; não existe vínculo
  usuário↔caso no modelo de dados, só o papel global `comum`/`administrador`.
  A ideia original ("advogado só vê os casos atribuídos a ele") fica
  registrada aqui como possível evolução futura, não como pendência do MVP.

## Próximos passos em aberto

1. ~~Resolver a questão de embeddings/busca por similaridade~~ — resolvido
   (pré-filtro em numpy sobre embedding armazenado em BLOB float32), ver "Decisões
   técnicas atualizadas" acima.
2. Desenhar o esquema das tabelas (notas, itens, produto_canonico,
   achados_reconciliacao) — `notas`, `itens_nota`, `produtos_canonicos` e
   `sugestoes_normalizacao` já implementados; `achados_reconciliacao`
   ainda em aberto.
3. Detalhar as regras do motor de reconciliação (como cruzar entrada e
   saída por produto, cálculo de saldo, critérios de sinalização de
   inconsistência).
4. Definir estrutura dos containers Docker (quais serviços: API, worker,
   banco, broker, frontend).
5. Definir fluxo de upload → processamento → status.