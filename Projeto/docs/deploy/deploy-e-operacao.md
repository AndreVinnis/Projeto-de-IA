# 🚀 Deploy, Operação e Modelo de Assinatura

> **Nota (2026-10-18):** o plano de execução do deploy em produção está em
> [Plano de Deploy](plano-de-deploy.md). Nele, a §3 desta página (modelo local de
> embeddings) e a §7 (CI/CD) estão **desatualizadas**: os embeddings vêm da API
> Gemini e o deploy é manual, por `workflow_dispatch`, com imagens no GHCR.

> **⚠️ Nota de atualização:** esta página foi escrita em torno da hipótese de
> um **modelo de embedding local** (ONNX/PyTorch embarcado no worker). A
> decisão que de fato ficou registrada em
> [Instruções do projeto](../visao-geral/instrucoes-do-projeto.md) (atualizada em 2026-09-14) e
> implementada no código é diferente: os embeddings são gerados pela **API
> Gemini** (`app/ai/embeddings.py`), não por um modelo local. A parte de
> **armazenamento** descrita abaixo (§3, vetor em `BLOB` de float32 + coluna
> de modelo/versão) bateu com o que foi implementado — isso continua válido.
> Já a §3 como um todo (PyTorch CPU-only, modelo embutido na imagem Docker,
> filas separadas `embedding`/`llm`, ONNX/int8) descreve uma arquitetura que
> **não é a que está rodando** hoje — mantida aqui só como referência de uma
> alternativa não adotada, não como o estado atual. Ver também §5, que
> assume esse mesmo cenário de embeddings locais ao listar "o que ainda vai
> para a IA externa".
>
> **Stack considerada nesta decisão:** Python (FastAPI) + React · Celery + Redis · MySQL · ~~embeddings com modelo local no worker~~ **embeddings via API Gemini**, vetores em MySQL (BLOB) + NumPy · IA externa para normalização (desempate + embeddings), NL→SQL e explicação.
>
> **Contexto comercial:** um único escritório é o cliente; a assinatura cobre todos os usuários dele. O sistema é single-tenant, o volume é baixo e previsível, e quase toda a complexidade de SaaS (billing multi-tenant, autoescala, Kubernetes) é desnecessária. O risco real aqui não é escala — é **perda de dados** e **vazamento de dado sigiloso**.

---

## 1. O que a decisão de embeddings locais resolve

> Ver nota de atualização no topo da página: o que foi implementado usa a
> API Gemini para gerar os embeddings, não um modelo local. Os pontos (2) e
> (3) abaixo (vetor guardado no próprio MySQL, sem vector-store dedicado)
> continuam valendo; o ponto (1) e a menção a "dentro da sua própria infra"
> descrevem a alternativa não adotada.

Vale registrar, porque simplifica três coisas de uma vez:

- **Fecha o ponto em aberto da Arquitetura.** Não há vector-store. Nem Qdrant, nem Milvus, nem MySQL 9 vetorial, nem arrependimento do `pgvector`. Para alguns milhares de produtos canônicos, similaridade por cosseno em NumPy é instantânea e o banco continua sendo um só.
- **Tira o dado sigiloso do caminho da rede.** As descrições de produto — que são o grosso do volume — são vetorizadas dentro da sua própria infra. Só os casos ambíguos, já reduzidos a um punhado de candidatos, chegam ao provedor externo de IA.
- **Derruba o custo de IA em cerca de uma ordem de grandeza** e melhora a precisão, porque o modelo passa a escolher entre ~10 candidatos plausíveis em vez de varrer a lista canônica inteira.

O preço disso é operacional, e é o tema da §3: o worker vira um container pesado, com modelo embarcado.

---

## 2. Ambiente de execução

### Recomendação: uma VPS única rodando o `docker-compose.yml`

Sem Kubernetes. Sem PaaS por serviço (Railway/Render/Fly) — você tem serviços stateful (MySQL, Redis) e um worker com modelo local, que é exatamente o caso em que PaaS fica caro e desconfortável.

**Dimensionamento: 4 vCPU dedicados / 16 GB RAM / 160 GB SSD.**

O pico é o processamento de um lote de 1.000+ XMLs: parsing com `lxml` + geração de ~10.000 embeddings no worker. É CPU-bound e curto. Os 16 GB cobrem MySQL + Redis + API + o modelo de embedding carregado em memória, sem swap. vCPU **dedicado** (não compartilhado) importa aqui: inferência em CPU num vCPU com steal time vira lentidão imprevisível.

### Topologia

```
Internet
   ↓ 443
Caddy  ── HTTPS automático (Let's Encrypt)
   ├── /*       → build estático do React (volume)
   └── /api/*   → api (FastAPI)
                    ↓ rede interna do Compose — nada exposto
        broker (Redis) ─ worker (Celery) ─ beat ─ db (MySQL)
```

**Sirva o React e a API na mesma origem.** O React em `/`, a API em `/api`, tudo atrás do mesmo Caddy e do mesmo domínio. Isso elimina CORS por completo e faz o cookie `HttpOnly` de refresh token funcionar sem configuração exótica. É uma linha de Caddyfile que evita uma classe inteira de bugs.

**Autenticação em SPA:** access token JWT curto (15 min) mantido em memória no React, refresh token em cookie `HttpOnly; Secure; SameSite=Lax`. **Não guarde token em `localStorage`** — dado sob sigilo profissional e XSS não combinam.

Regras que não são opcionais:

- **MySQL e Redis nunca com porta publicada.** Só na rede interna do Compose. Um `ports: "3306:3306"` no `docker-compose.yml` expõe seu banco fiscal para a internet inteira — é o erro nº 1 em deploy com Compose.
- **Firewall só com 22, 80 e 443.** SSH por chave, `PasswordAuthentication no`, fail2ban.
- **Redis com `requirepass`**, mesmo interno.
- **Secrets fora do repositório.** `.env` no servidor com permissão 600. A chave de IA nunca é commitada.

### Onde hospedar

Com React (build estático, servido pela borda) a latência deixou de ser argumento técnico — as chamadas são poucas e assíncronas, e o parsing roda em background de qualquer jeito. **A escolha de região agora é puramente jurídica e contratual.**

Dois pontos que resolvem a dúvida que ficou em aberto:

1. **A LGPD não exige que o dado fique no Brasil.** Transferência internacional é permitida (art. 33), com cláusulas contratuais padrão ou país de nível adequado. Não há bloqueio legal.
2. **Mas o dado é coberto por sigilo profissional do advogado** e é prova em processo administrativo fiscal. A pergunta certa não é "posso?", é "o escritório aceita?". **Pergunte antes de fechar o contrato e registre por escrito.** É cláusula, não decisão de infraestrutura.

| Opção | Região | Custo aprox./mês | Observação |
|---|---|---|---|
| **Hetzner** CCX23/CCX33 (vCPU dedicado) | Alemanha / Finlândia / EUA | € 25–60 | Melhor preço por vCPU dedicado do mercado. Com React, a latência não pesa |
| **Magalu Cloud / Hostinger BR** | Brasil | R$ 150–400 | Dado em território nacional, CNPJ e NF brasileira, suporte em PT |
| **AWS Lightsail sa-east-1** | São Paulo | US$ 40–80 | Mais caro, mas é o nome que o escritório reconhece |
| **Oracle Cloud** | São Paulo | Free tier ARM | Free tier é real, mas a disponibilidade de instância é instável — não recomendo para produção paga |

**Recomendação:** sem exigência de território, **Hetzner CCX (vCPU dedicado)**. Com exigência, **Magalu Cloud**.

---

## 3. O worker com modelo local — os detalhes que quebram o deploy

Esta seção existe porque quase todo problema de "funciona na minha máquina" com embeddings locais está em um destes cinco pontos.

**1. Instale o PyTorch CPU-only, explicitamente.**

```dockerfile
RUN pip install torch --index-url https://download.pytorch.org/whl/cpu
```

Sem isso, o `pip install torch` puxa as bibliotecas CUDA e a imagem vai de ~800 MB para 6+ GB — num servidor que não tem GPU. É o desperdício mais comum e o mais fácil de evitar.

**2. Embuta o modelo na imagem Docker. Não baixe em runtime.**

Faça o download do modelo no build (multi-stage) e rode com `HF_HUB_OFFLINE=1` e `TRANSFORMERS_OFFLINE=1`. Se o modelo for baixado na primeira execução, o seu deploy passa a depender do Hugging Face estar no ar, o primeiro lote do dia fica lento, e um `docker compose up` num servidor com egress restrito simplesmente falha.

**3. Limite as threads do PyTorch.**

O torch tenta usar todos os cores. Com o Celery rodando `--concurrency=4`, quatro processos disputam os mesmos 4 vCPU e o throughput **cai**. Defina `OMP_NUM_THREADS` e `torch.set_num_threads()` de forma coerente com a concorrência do worker.

**4. Separe as filas do Celery.**

São dois perfis opostos de carga no mesmo worker:

| Fila | Carga | Concorrência |
|---|---|---|
| `embedding` | CPU-bound (inferência local) | baixa — 1 a 2 |
| `llm` / `io` | IO-bound (chamadas de API, espera de rede) | alta — 8 a 16 |

Misturar as duas faz as chamadas de rede ficarem presas atrás da inferência. Duas filas e dois workers resolvem.

**5. Escolha do modelo.**

`multilingual-e5-base` ou `BGE-M3` — ambos fortes em português. Considere exportar para **ONNX com quantização int8** (`optimum`): em CPU isso costuma dar 2–4× de throughput com perda de qualidade desprezível para essa tarefa. Descrições de NF-e são textos curtos (~15 tokens); 10.000 itens devem levar menos de um minuto num 4 vCPU.

### Armazenamento dos vetores no MySQL

- **Guarde como `BLOB` de `float32`** (`np.float32(v).tobytes()`), não como JSON. É ~4× menor, e desserializar com `np.frombuffer` é ordens de magnitude mais rápido que parsear JSON. 1.024 dimensões × 4 bytes = 4 KB por produto canônico; 5.000 produtos = 20 MB. Cabe inteiro em memória no worker.
- **Carregue a matriz de canônicos uma vez por tarefa** e faça a similaridade vetorizada em NumPy contra todos os itens do lote de uma vez, em vez de item a item.
- **Grave `modelo_embedding` e `versao_modelo` na tabela.** Vetores de modelos diferentes não são comparáveis. No dia em que você trocar o modelo, essa coluna é o que diz quais vetores precisam ser regerados — sem ela, o sistema devolve similaridades silenciosamente sem sentido.
- **Vetores são dado derivado.** Podem ser recalculados a partir das descrições, então não precisam de backup prioritário — mas guarde o modelo embutido na imagem versionada, senão "recalculável" vira "irreprodutível".

---

## 4. Backup — a parte mais importante deste documento

Os dados do sistema sustentam a defesa de um contribuinte contra a Receita Federal. Perder o banco não é um incidente de TI, é um problema jurídico do cliente do seu cliente. Trate assim.

- **`mysqldump` diário**, comprimido, para **object storage fora da VPS** (Cloudflare R2 ou Backblaze B2 — baratos e com egress barato ou zero). Use **`restic`**, que criptografa no cliente e deduplica.
- **Retenção 3-2-1:** 7 diários + 4 semanais + 12 mensais.
- **XMLs originais no object storage, não no disco da VPS**, com versionamento e object lock se disponível. O XML com a chave de acesso da NF-e é o que garante a rastreabilidade prevista na Arquitetura — ele é a prova.
- **Teste de restauração trimestral.** Backup nunca restaurado não é backup. Coloque no calendário.
- **Criptografia em repouso:** volume com LUKS se o provedor permitir; no mínimo, os backups criptografados pelo restic.

---

## 5. Chave de IA

> **Atualização (2026-09-27):** normalização de produtos e NL→SQL passaram do
> Gemini para a **Anthropic** (Claude Sonnet 5) — ver "Provedor de IA
> generativa" em [Arquitetura](../arquitetura/arquitetura.md). O sistema agora usa duas chaves
> de IA, não uma: `GEMINI_API_KEY` (só embeddings, o que já valia antes) e
> `ANTHROPIC_API_KEY` (normalização e NL→SQL). O cuidado com tier abaixo,
> escrito pensando só na chave Gemini, vale para as duas.

### ⚠️ Verifique o tier de cada chave de IA (Gemini e Anthropic)

Se a chave Gemini atual é do **tier gratuito** do AI Studio, os dados enviados **podem ser usados pelo Google para melhoria de produtos**. Com dados de clientes de um escritório de advocacia, sob sigilo profissional, isso é um problema contratual e ético — não apenas técnico. No tier pago essa política não se aplica.

A chave Anthropic tem o mesmo risco espelhado: gerada pelo console comercial (console.anthropic.com), a API por padrão não treina com os dados enviados — mas essa política é da API paga, não do Claude.ai gratuito voltado a pessoa física. Confirme que a chave em uso é mesmo a da API comercial.

Regra geral: **sempre API paga, nunca tier gratuito**, em qualquer provedor. Guarde a política de não-treinamento de cada fornecedor junto ao contrato com o escritório.

### O que vai para a IA externa

> Diferente do previsto nesta seção quando escrita: como os embeddings não
> são locais, a **geração do próprio embedding de cada descrição de item**
> (não só o desempate final) também sai para a API Gemini — é mais um item
> na tabela abaixo, de volume mais alto que os outros três (uma chamada por
> descrição distinta de item, deduplicada por lote de normalização).

| Uso | Volume | Sensibilidade |
|---|---|---|
| Geração de embedding (descrições de item + nomes canônicos) | Todo item pendente de normalização em catálogos grandes, deduplicado por descrição | Descrição de produto, sem identificação de emitente |
| Desempate na normalização (item + ~10-15 candidatos) | Todo item pendente de normalização | Descrição de produto, sem identificação de emitente |
| NL→SQL | Dezenas de perguntas/dia | Pergunta do advogado + schema |
| Explicação dos achados | Idem (não implementada ainda) | Resultado agregado |

**Reduza mais ainda o que sai:** mande para o modelo apenas a descrição do item e os candidatos, **nunca** CNPJ do emitente, razão social ou chave de acesso da NF-e. O modelo não precisa disso para decidir se "ARR.TJ 5 KG" é "ARROZ TIO JOÃO 5KG". Isso é uma decisão de prompt, custa nada e reduz bastante a exposição.

### Modelo e custo

| Modelo | Input (US$/M) | Output (US$/M) |
|---|---|---|
| Claude Sonnet 5 | 2,00 | 10,00 |
| Claude Haiku 4.5 | 1,00 | 5,00 |
| Gemini 3.8 Flash | 0,75 | 3,75 |
| Gemini 3.5 Flash-Lite | 0,30 | 2,50 |

Estimativa realista com o pré-filtro por embedding: **~US$ 1 por lote de 1.000 notas** para a normalização e **US$ 5–15/mês** para NL→SQL e explicação. Duas otimizações que valem a pena:

- **Prompt caching:** o schema do banco no system prompt do NL→SQL é fixo e grande. Com cache, o input do Sonnet cai de US$ 2 para US$ 0,20/M.
- **Batch API (50% de desconto):** a normalização já roda em background no Celery e o usuário já está esperando o lote. É o encaixe perfeito.

**Sugestão:** Claude Sonnet 5 com caching para NL→SQL e explicação (é onde um erro gera um número errado numa defesa fiscal — otimize por acerto), Haiku ou Gemini Flash para o desempate da normalização, que é tarefa mais simples.

> **Implementado (2026-09-27):** Claude Sonnet 5 nos dois pontos, não o
> desempate mais barato (Haiku/Gemini Flash) sugerido acima para a
> normalização — reveja o volume real de lotes depois de rodar em produção
> antes de decidir se vale trocar a normalização para um modelo mais barato.

**Isole as chamadas atrás de uma interface sua** (`sugerir_canonico()`, `gerar_sql()`, `explicar()`) ou use **LiteLLM**. Trocar de provedor vira variável de ambiente, e você ganha fallback se um deles cair. São poucas horas e se pagam na primeira depreciação de modelo.

**Auditoria:** grave no log, para cada sugestão e cada consulta, o provedor, o modelo, a versão, o prompt e a resposta. Use `temperature=0`. Sem isso você não consegue explicar, seis meses depois, por que o sistema propôs um determinado mapeamento — e esse mapeamento é premissa de um número apresentado à Receita.

---

## 6. Assinatura e bloqueio por inadimplência

### Gateway: Asaas

Com Pix e boleto, um cliente e nenhuma mensalidade, o **Asaas** é a escolha clara: conta gratuita, sem mensalidade, **R$ 1,99 por Pix ou boleto recebido**, API REST com assinaturas recorrentes e webhooks nativos. Para comparação, o Stripe cobra 1,19% por Pix + 0,7% de Billing sobre o volume — numa assinatura de R$ 2.000/mês, ~R$ 38 contra R$ 1,99. Alternativas equivalentes: Pagar.me, Iugu, Vindi.

### Modelo de dados (`assinatura`)

| Campo | Descrição |
|---|---|
| `status` | `ativa` \| `em_atraso` \| `bloqueada` \| `cancelada` |
| `asaas_subscription_id` | ID da assinatura no gateway |
| `asaas_payment_id` | ID da cobrança corrente |
| `vencimento_atual` | Vencimento da cobrança em aberto |
| `data_limite_bloqueio` | `vencimento + 3 dias úteis` |
| `ultimo_evento_id` | Idempotência do webhook |

### Fluxo

1. `POST /api/webhooks/asaas` no FastAPI. Valida o header `asaas-access-token` e **é idempotente por ID de evento** — o Asaas reentrega em caso de falha.
2. `PAYMENT_RECEIVED` / `PAYMENT_CONFIRMED` → `status = ativa`, limpa `data_limite_bloqueio`.
3. `PAYMENT_OVERDUE` → `status = em_atraso`, grava `data_limite_bloqueio = vencimento + 3 dias úteis`.
4. **Celery Beat, diário:** se `em_atraso` e `hoje > data_limite_bloqueio` → `bloqueada`.
5. **Middleware no FastAPI:** com `bloqueada`, retorna **HTTP 402** em tudo, exceto login, `/health`, `/api/webhooks/*`, a tela de faturamento e **a exportação de dados**. No React, um interceptor do Axios/fetch captura o 402 e redireciona para a tela de assinatura suspensa com o link de pagamento.

**Dias úteis:** use **`workalendar`** (`from workalendar.america import Brazil`) ou `python-bizdays`. Eles já têm os feriados nacionais brasileiros, inclusive os móveis. Decida se feriados municipais da cidade do escritório contam e escreva isso no contrato.

### Cuidados que evitam problema real

- **Não confie só no webhook.** Uma tarefa diária consulta `GET /v3/payments` e reconcilia. Webhook perdido significa cliente pagante bloqueado — ou inadimplente com acesso.
- **Fail-open, nunca fail-closed.** Se o banco estiver inacessível ou o job falhar, o sistema **libera**. Bloquear um advogado por bug de infra na véspera de um prazo processual causa um dano muito maior do que um dia de acesso não pago.
- **Avise antes.** E-mail em D‑3, no vencimento e em cada dia do prazo. Bloqueio nunca deve ser surpresa. O Asaas já manda as cobranças; o aviso de *bloqueio iminente* é seu.
- **⚠️ Bloqueio ≠ exclusão.** Os dados dentro do sistema são base da defesa de um contribuinte. Retê-los como alavanca de cobrança é eticamente ruim e provavelmente indefensável num litígio — ainda mais tendo um escritório de advocacia do outro lado. Desenhe assim:
  - Bloqueie o **processamento** (upload, reconciliação, consultas de IA — o que custa dinheiro a você).
  - **Mantenha a exportação sempre disponível**, mesmo bloqueado. Um botão que gera CSV/XLSX dos dados do escritório.
  - **Nunca apague nada** por inadimplência. Defina em contrato o prazo de retenção após cancelamento (sugestão: 90 dias) e como se dá a devolução.
  - Coloque bloqueio, prazo e retenção **explicitamente no contrato assinado**. Seu cliente é um escritório de advocacia; a cláusula vai ser lida com atenção.

---

## 7. CI/CD

Repositório privado no GitHub. GitHub Actions com dois jobs:

1. **Build do React** (`npm ci && npm run build`) → artefato estático.
2. **Build da imagem Python**, que já inclui o modelo de embedding → push para o GHCR.

Deploy por SSH: `docker compose pull && docker compose up -d`. Migrações com **Alembic** como step anterior ao `up`.

Dois cuidados específicos desta stack:

- **Cacheie a camada do modelo no Dockerfile.** O download do modelo deve ficar numa camada anterior ao `COPY` do código, senão todo commit rebaixa 2 GB.
- **Versione o build do React com hash no nome do arquivo** e sirva `index.html` com `Cache-Control: no-cache`. Sem isso, o advogado fica com a SPA antiga em cache depois de um deploy e você recebe um bug que não existe.

---

## 8. Observabilidade mínima

- **Sentry** (tier gratuito) para exceções da API, do worker e **do React**. É o que avisa que o parsing quebrou num XML atípico.
- **Uptime Kuma** monitorando `/api/health` — **em outra máquina**. Monitor que cai junto com o servidor não monitora nada.
- **Flower** para as filas do Celery, atrás de autenticação. Com duas filas de perfis diferentes, ver a profundidade de cada uma é o que denuncia gargalo de embedding.
- **Alerta de disco.** Modelo + imagens + MySQL + logs enchem 160 GB mais rápido do que parece. Limite a retenção de log do Docker (`max-size`, `max-file`).
- O **log de auditoria** (pergunta → SQL → resultado, e sugestão de normalização → modelo → resposta) vai no MySQL, não em arquivo de log. É dado do sistema e precisa entrar no backup.

---

## 9. Custo mensal estimado

| Item | Custo |
|---|---|
| VPS 4 vCPU dedicado / 16 GB | € 25–60 (Hetzner) ou R$ 150–400 (BR) |
| Object storage (XMLs + backups, ~100 GB) | ~US$ 1,50 |
| API de IA (com caching e batch) | US$ 5–20 |
| Domínio | ~R$ 40/ano |
| Asaas | R$ 1,99 por cobrança |
| Sentry / Uptime Kuma | Gratuito |
| **Total** | **~R$ 250–550/mês** |

Embeddings locais tiraram o maior item variável da conta. O custo agora é dominado pela VPS, que é fixo e previsível — bom para precificar a assinatura.

---

## 10. Ordem sugerida de execução

1. **Verificar hoje** se as chaves Gemini e Anthropic estão nos tiers pagos (§5).
2. Perguntar ao escritório sobre exigência de dados em território nacional e registrar por escrito.
3. Fechar o `Dockerfile` do worker: torch CPU-only, modelo embutido, ONNX int8, threads limitadas (§3).
4. Contratar VPS e domínio; subir Caddy + Compose, React e API na mesma origem, sem portas de banco expostas.
5. Configurar backup com restic + object storage e **testar uma restauração completa**.
6. Implementar `assinatura`, webhook do Asaas, tarefa do Beat e middleware 402 + interceptor no React.
7. Redigir o contrato com as cláusulas de bloqueio, retenção e devolução de dados.
8. Sentry + Uptime Kuma + alerta de disco.

---

*Ver também: [Arquitetura](../arquitetura/arquitetura.md) · [Instruções do projeto](../visao-geral/instrucoes-do-projeto.md) · [Modelo de Dados](../arquitetura/modelo-de-dados.md)*