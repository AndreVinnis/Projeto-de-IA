# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## This is a university clone

This repository is a **clone of the production system** (original repository
`AndreVinnis/Leitor-de-XML`), used by André, Myllena, Rafael and Wellington for
the Artificial Intelligence course at UEPB. The goal here is to implement the
**normalization agent**: a learning agent that decides, item by item, between a
deterministic rule and the LLM to suggest the canonical product, and learns
vocabulary from the LLM suggestions that a human approves. Its docs are in
`Projeto/docs/agente-normalizacao/`. Where this section conflicts with the rest
of this file (CI, deploy, rollout gates of the rule-based roadmap), this section
wins.

### Clone rules

- **Never push to the product repository** and never run the production deploy.
  `git remote -v` must not point to `AndreVinnis/Leitor-de-XML`; if it does, stop
  and ask.
- The deploy workflows don't apply here. No workflow runs at all: they live in
  `Projeto/.github/`, below the repository root, so GitHub ignores them. Run
  `pytest -v` (and `npx tsc --noEmit` + `npm run build` for React) locally before
  integrating, and test migrations on MySQL by hand.
- `Projeto/docker-compose.yml` uses `name: fiscalis-agente` and the subnet
  `172.28.70.0/24`, so the clone has its own volumes and network. Never set
  them back to the original's values (`-p` or `COMPOSE_PROJECT_NAME` included).
  Host ports are the same, so don't run both stacks at once.
- No production secret belongs in this clone. Don't open or print `.env*` files.
- The Streamlit app stays frozen.
- `app/contagem/triagem_nucleo.py` is still **not edited** (decision D12 of the
  scope).
- The migration policy still applies, and **only round R0 creates the agent's
  migration**. A later column is agreed with the team, one migration at a time.

### Agent architecture (summary)

Source of truth: `Projeto/docs/agente-normalizacao/escopo.md`. R0, the window
and critic from Front 1, the performance element from Front 2, and R1/R2 of
Front 3 are implemented. Front 3 records IA mappings, proposes candidate
vocabulary rules after confirmation, calculates previews, and exposes
administrator routes under `/api/agente/vocabulario`. Activating a rule
recalculates its preview and refuses conflicts with already linked items.

- Package `app/agente/`: perception, action and state types; `agente.passo()`
  decides without I/O, `atuadores.py` is the only place that writes, and the
  existing worker and routes reach the agent only through `ganchos.py`.
- `AGENTE_MODO`: `desligado` (default, today's behaviour), `sombra` (decides and
  records, everything still goes to the LLM), `ativo` (items resolved by rule
  skip the LLM).
- `AGENTE_DISPARO`: `manual` (default) or `automatico` (closes the batch by
  itself after an upload).
- `AGENTE_JANELA_SEGUNDOS`: quiet window after the last upload, default 60.
- The agent only creates PENDING suggestions and PROPOSED vocabulary rules. A
  human writes the item link, and an admin activates a rule.
- Suggestions from the IA carry at most five validated mappings. Only a
  confirmed IA suggestion can propose a rule; rejected or corrected mappings
  are ignored. Rules remain case-scoped and are activated, rejected, or
  deactivated by an administrator.

### Division of work

| Front | Owner | Components | Delivers | Branch |
|---|---|---|---|---|
| R0. Contracts | André | Migration, types, hooks, cycle recording | The base all fronts share | `feat/agente-r0-...` |
| 1. Agent program, trigger and critic | Myllena | State, `agente.passo()`, actuators, 60 s window, first review, metrics | The agent decides and acts on each event, and is measured | `feat/agente-f1-...` |
| 2. Performance element | André | Applied vocabulary, rule × LLM triage, `regra` suggestions, shadow mode | Covered items don't go to the LLM | `feat/agente-f2-...` |
| 3. Learning | Wellington | LLM mappings, candidate rules, preview, vocabulary routes | Vocabulary grows with human approval | `feat/agente-f3-...` |
| 4. Interface and evaluation | Rafael | React screens, test data, evaluation script and report | The team sees and measures the agent | `feat/agente-f4-...` |

André also owns the end-to-end integration.

**Order:** R0 (contracts, `rodadas/R0-contratos.md`) comes before everything and
is reviewed by all; then the four fronts run in parallel, followed by
integration and evaluation. The base branch is `feat/agente-normalizacao`, and
fronts merge into it in the team repository only. **Every round has a short plan
in `Projeto/docs/agente-normalizacao/rodadas/`**, pytest tests and one commit.

## What this is

FastAPI + Celery + MySQL system for a tax-law firm to ingest batches of Brazilian
NF-e (nota fiscal eletrônica) XML files, normalize product descriptions with an
LLM (human-reviewed), and eventually reconcile stock entries vs. exits to flag
inconsistencies for legal defense. Full product context and rationale lives in
`Projeto/docs/visao-geral/instrucoes-do-projeto.md` (Portuguese) — read it before designing new
features, especially the "Onde a IA agrega valor (e onde não deve ser usada)"
section, since it's the source of truth for what must stay deterministic vs. what
may use an LLM.

All project docs live in the repo at `Projeto/docs/` (one folder per subject,
each with a `README.md` index, listed in `Projeto/docs/README.md`): product
overview, architecture and data model, security, deploy/runbook, audit counting
rules and reports, AI cost, pricing, the rule-based normalization roadmap
(`normalizacao/`) and merge-conflict records. The old `Documentação/` folder at
the workspace root still exists but is empty (docs live in `Projeto/docs/`).
Planning notes referenced there (`planos/...`) are git-excluded and exist only
on the owner's machine.

All code, comments, commit messages and docs are in Portuguese (pt-BR). Match
that when editing.

**The Streamlit app (`Projeto/frontend/`) is frozen**: don't change it unless
the user explicitly asks for a Streamlit change. New features and fixes go to
the React app (`Projeto/web/`) only — don't port them to Streamlit, and don't
count "Streamlit not updated" as a gap. Exception: if a backend change would
outright break Streamlit (e.g. a new validation making an existing call
fail), say so and ask before touching it.

## Commands

Run everything through Docker Compose from `Projeto/` (there is no local venv
workflow documented — `.env` is required, copy from `.env.example` first):

```bash
docker compose up --build                                   # api:8000, worker, db:3306 (MySQL), redis, mailhog (UI :8025)
docker compose exec api alembic upgrade head                # create/update schema
docker compose exec api python -m app.scripts.criar_admin --nome "X" --email a@b.com
```

Tests run without Docker/MySQL — they use an in-memory SQLite DB and mock the
Celery broker (see `tests/conftest.py`):

```bash
pip install -r requirements-dev.txt
pytest -v
pytest tests/test_nfe_parser.py -v                           # single file
pytest tests/test_nfe_parser.py::test_classificar_tipo_entrada -v  # single test
```

CI (`.github/workflows/tests.yml`) runs on every push to a branch other
than `main`/`prod` and on PRs into `main` or `prod`, and is also callable
(`workflow_call`) by the deploy workflow. Three jobs: `test` (`pytest -v`,
Python 3.12, installs `requirements-dev.txt`), `frontend` (`npx tsc --noEmit`
+ `npm run build` for the React app in `Projeto/web/`) and `migrations`
(`alembic upgrade head` / `downgrade -1` / `upgrade head` against a real MySQL
service, same pinned tag as `docker-compose.prod.yml`, since the SQLite tests
don't catch MySQL-specific migration errors). Deploy is
`.github/workflows/deploy-prod.yml`, **manual only** (`workflow_dispatch`,
must run from branch `prod`; GitHub Pro, the `deploy` job uses Environment
`production` restricted to branch `prod`, whose Environment secrets hold the
SSH deploy credentials; rulesets protect `main`/`prod`; images live at
`ghcr.io/andrevinnismacambira/...`): tests, build + Trivy scan + push of the
backend and caddy images to GHCR tagged with the commit SHA, then SSH to the
VPS (`deploy.sh`). Actions are pinned by SHA. No linter/type-checker runs on
the Python side (no ruff/mypy configured), and the Streamlit app
(`Projeto/frontend/`) has no CI coverage. See `Projeto/docs/deploy/plano-de-deploy.md`
and `Projeto/docs/deploy/runbook-de-producao.md`.

**Migration policy** (rollback swaps the image but does not undo the schema):
every migration must be backward-compatible with the previous code. Removing
or renaming a column takes two deploys (first the code stops using it, then a
migration drops it). New columns are nullable or have a `server_default`.
MySQL enum changes only add values, never remove them in the same deploy.

Alembic migrations (autogenerate, then review the diff):

```bash
docker compose exec api alembic revision --autogenerate -m "descricao"
docker compose exec api alembic upgrade head
```

## Architecture

Pipeline (see the diagram in `Projeto/docs/visao-geral/instrucoes-do-projeto.md`):

```
XML upload → deterministic parser → AI product normalization (human-reviewed)
  → audit product counting (deterministic, implemented) → reconciliation engine
  (not yet built) → structured DB → NL→SQL query layer (implemented and tested)
  → AI explanation layer (not yet built)
```

**Audit product counting** (`app/contagem/`, rules in `Projeto/docs/contagem/regras-de-negocio.md`, Parte 1) is pure logic, never AI: `gtin.py` (check digit, internal
ranges 2/02/04 refused; a box GTIN-14 with indicator 1-8 derives the product's
GTIN-13 with the check digit recomputed, indicator 9 only matches exactly),
`conversao.py` (every item to the product's counting unit, KG by default, see
"Quantity normalization by rules" below: uCom KG → qTrib when uTrib is KG →
package weight read from the description; anything else or ambiguous stays
**out** with a reason, never summed. A unit that is a known family plus glued
digits reads as the family: KG/KGS/KGM/QUILO/KILO + digits = kilo, never
"K"+digits; a package + 1 (CXA1) uses the description weight, a package with a
glued number > 1 (CX12, FD6) and a weight in the description stays out (original
conversion code `embalagem_com_contador`, now in `motivo_conversao`; the item
goes to the quantity queue with a suggestion and a human rule resolves it, the
firm still has to confirm the default reading), while a package with NO glued
number and a single description weight keeps converting automatically (firm's
decision); uTrib KG with qTrib = qCom on a package uCom is not trusted:
description weight, else out (original code `utrib_suspeita`); a package uCom
with both uTrib and qTrib NULL, i.e. a note imported before those columns,
stays out as `campos_trib_ausentes` (its own `motivo_codigo`, not the queue, no
case rule applies), pointing to `reprocessar_campos_auditoria`), `cfop.py` (CFOP categories, to be reviewed by the
firm), `sentido.py` (role from tpNF/finNFe/CFOP: compra, devolução ao
fornecedor, devolução de venda, venda, fora), `marca.py` (brand written in the
description, else same valid GTIN as purchase items that write it in at least
2 distinct purchase notes (`MINIMO_NOTAS_MARCA_GTIN`), else indeterminate;
only purchases feed the GTIN index and conflict, a non-purchase writing
another brand keeps its own and gets an alert; never emitter or GS1 prefix),
`eventos.py` (national event-code sets and `evento_registrado`: cStat
135/136/155 and tpAmb 1; 110111/110112 cancel the note; registered
210240/210220 take the items out as `operacao_negada`, original role kept;
passage set 610500/610510/610514/610550/610552/610554/510630; transport or
delivery evidence/annulment pairs 610600↔610601, 610610↔610611,
610614↔610615, 110130↔110131, 610130↔610131, paired by
`eventos_nfe.chave_documento` (chCTe/chMDFe) or by count when it is empty; the
410300 reads only `chNFeRefte`), `motivos.py` (stable `motivo_codigo` for every
out-of-count reason, `ROTULOS` must cover all, there is a test) and
`motor.py::recalcular_contagem` (idempotent per case: rewrites
`contagem_itens`, matches each return to the purchase cited in refNFe or by a
410300 event, same supplier, capped at what entered, counted on its own
date; each row stores the *effective* canonical in
`contagem_itens.produto_canonico_id`, i.e. a counted return carries the
purchase's canonical, so the summary, the export and NL→SQL all read the same
attribution; it also stores `papel`, `motivo_codigo` and `fator`). It runs in
the Celery task `recalcular_contagem_caso` (logs the duration per round and
returns `duracao_segundos`), guarded by
`app/core/trava_contagem.py` (Redis lock per case + "dirty" flag + last
failure shown as `ultima_falha`), triggered at the end of each batch, after
every normalization review and by `POST /api/contagem/recalcular`.
`app/api/routes_contagem.py` serves the summary (`app/relatorios/resumo_contagem.py`:
gross entries, purchase returns, sales and net per product and year, in the
SEFAZ criterion where a purchase return counts as an exit; returned is
attributed to the purchase's canonical; `itens_sem_utrib` counts every item
with uTrib NULL in the case/CNPJ, any unit, ignoring the period and product
filters, as a hint that old notes need reprocessing), the lists `GET /cfops-sem-categoria`
and `GET /fora-por-motivo`, the `com_alerta` filter and several
`produto_canonico_id`, and the CSV/XLSX item export
(`app/relatorios/exportacao_itens.py`, 51 columns in `COLUNAS`, paged by id,
never `yield_per` with nested queries). Scripts: `reprocessar_campos_auditoria`
(re-reads stored XML to fill the new columns of old notes and
`eventos_nfe.chave_documento`, applies already-stored 110112 cancellations via
`tasks.aplicar_cancelamentos_retroativos` (mandatory after the deploy that
adds them), then enqueues the recount; it now also runs by itself through the
reprocessing registry after the deploy, see below), `pacote_conferencia` (read-only,
writes 4 CSVs for the check against an external count: items of the given
products, all items of the period, summary per product and year, items out by
reason), `conferir_contagem` (diff against an external CSV),
`propor_fusao_canonicos` (lists canonicals that differ only by package size,
conservation state or packaging/presentation, plus a separate `duvida` block
for those that only differ by a doubtful term such as FATIADO/INT; never
merges), `preencher_marca_canonicos` (dry-run by default, `--aplicar`
fills `ProdutoCanonico.marca` from the name of legacy canonicals). A
canonical's *effective* brand is `marca or marca_na_descricao(nome)`
(`nome_canonico.marca_efetiva`); `nome_canonico.agrupar_canonicos` groups
canonicals with the same `chave_nome_canonico` (cleaned name + effective
brand), used by NL→SQL (see below), never to merge them. Not
handled yet: CNPJ root (branches), the same key in two cases, own-issued entry
notes as purchases, rural producer/import, grouping exits by the client's
cProd. The firm's editable configuration (brands, CFOP, parameters) is phase 2,
after the first check against real XML.

**Quantity normalization by rules** (branch `feat/normalizacao-quantidade`,
rules in `Projeto/docs/contagem/regras-de-negocio.md`, "Conversão de unidade";
open points in `Projeto/docs/normalizacao/pendencias.md`): every item is
converted to the **counting unit of its product**
(`produtos_canonicos.unidade_contagem`: KG default, PCT, UN, CX; no canonical
counts in KG), and `contagem_itens.fator` now means "final unit per commercial
unit". Still pure logic, never AI: a person creates the rules, the signals only
suggest.
- Modules: `app/contagem/conversao.py::converter_item` (precedence below),
  `regras_conversao.py` (`RegraAplicavel`, `validar_regra`, `escolher_regra`,
  `escolher_regra_caso`, `aplicar_regra`, `peso_e_n_na_descricao`),
  `sinais_quantidade.py` (S1-S5, `sugerir_fator`), `motor.py`
  (`calcular_linhas` computes without writing, `recalcular_contagem` writes;
  quantities quantized to 4 places by `quantizar_quantidade`),
  `app/api/routes_quantidade.py`.
- Table `regras_conversao` (`RegraConversao`): scope `item` | `produto_unidade` |
  `caso_unidade`, `familia_unidade`, `contador_modo` (`qualquer`/`sem`/`exato`),
  `origem_peso` (`descricao`/`fixo`/`nenhum`), `peso_kg_fixo`,
  `unidades_por_embalagem`, `usar_contador`, `unidade_alvo`, `ativa`. Per case
  only (no general scope yet). Rules are **never deleted**, only deactivated;
  changing one = deactivate + create with `substitui_regra_id` in the same
  transaction; an identical active rule is 409; `excluir_caso` clears them.
  They are INPUT of the recount (like the human canonical link), `contagem_itens`
  stays derived and idempotent.
- Precedence per item: (1) active `item` rule, (2) active `produto_unidade`
  rule (same uCom family, compatible counter, `exato` beats `qualquer`/`sem`,
  tie: highest id), (3) automatic conversion (KG product: `converter_quantidade`
  as before; PCT/UN/CX product: only a uCom of the same family without glued
  counter > 1, factor 1, origin `unidade_igual`, else out as
  `unidade_diferente_da_contagem`), (4) `caso_unidade` rule only for what (3)
  left out, never for `campos_trib_ausentes`, only rules whose target is the
  item's counting unit compete, (5) out, in the queue. A rule that matches but
  cannot compute, or whose target differs from the counting unit, is out as
  `regra_nao_aplicavel` (item/product level) and does not fall to the level
  below. A case rule that cannot compute just does not match. `usar_contador`
  only matches a glued counter > 1 (FD10), `exato` 1 with it is refused; an `n`
  in the description different from the rule's makes it not applicable (except
  uCom in kilo).
- Codes (`motivos.py`, `ROTULOS` covers all): `quantidade_com_sugestao`
  (medium), `quantidade_sem_sugestao` (none or low), `regra_nao_aplicavel`
  (the three form `CODIGOS_AGUARDANDO_QUANTIDADE`, the queue),
  `devolucao_unidade_diferente`, `unidade_diferente_da_contagem`; the original
  conversion code (`unidade_sem_conversao`, `utrib_suspeita`,
  `embalagem_com_contador`...) is kept in `contagem_itens.motivo_conversao`
  and those three stay in `motivos.py` for old rows. Other new columns:
  `origem_fator` (`uCom`/`uTrib`/`descricao`/`regra`/`unidade_igual`),
  `regra_conversao_id`, `regra_escopo`, `fator_sugerido`, `unidade_sugerida`,
  `confianca_sugestao`, `evidencia_sugestao`, `peso_lido_kg`.
- Confidence: "high" is only what was already automatic plus a human rule's
  factor. Signals only run for items left out by conversion and **never apply**:
  S1 qTrib/qCom with uTrib UN/PCT, S2 glued counter + description weight (n x
  weight vs total weight), S3 GTIN-14 box (text evidence only), S4 history of
  the same case (same GTIN or canonical, uCom family, counter), S5 price
  tie-break between S1/S2 hypotheses (median price per counting unit of
  resolved items of the product, at least 2, "clear" = exactly one hypothesis
  within the 1/3 to 3x band of `conferir_preco_por_kg`). Max confidence is
  medium, **price only picks which hypothesis becomes the suggestion, never
  applies**. Priority S4 > S5 over S1/S2 > single S1 > low (no factor).
- Returns are reconverted into the matched purchase's unit
  (`devolucao_unidade_diferente` when impossible, never discounted across
  units). Price alert groups by (canonical or description, `unidade_final`),
  text `/PCT` etc. for non-KG.
- Routes (`/api/contagem`, `routes_quantidade.py`; reads `usuario_atual_ativo`,
  **writes `requer_administrador`**): `GET /quantidade/pendentes` (groups by
  family, counter, read weight, canonical; `confianca`, `produto_canonico_id`),
  `GET /quantidade/grupo/itens`, `GET /regras`, `POST /regras/previa` (reads
  only, computes in memory against the stored count, optional
  `substitui_regra_id`; warns when a recount is running/pending or last failed
  via `trava_contagem.recalculo_pendente`; a queued, not yet started recount is
  not seen), writes `POST /regras`, `/regras/{id}/alterar`,
  `/regras/{id}/desativar`, `/quantidade/confirmar-lote` (medium single
  suggestions only, up to 50 groups and 500 items; grouped with canonical = one
  `produto_unidade` rule, without = one `item` rule per item; the rest goes to
  `ignoradas`). Logs `regra_conversao_criada|alterada|desativada` and
  `unidade_contagem_alterada`; every write enqueues the case recount after the
  commit (best-effort, warns). Write order of locks: case, then rule, then
  canonical (`_travar_caso`, `_regra_travada`); only tested on SQLite.
  `PATCH /api/produtos/canonicos/{id}` takes `unidade_contagem` (admin only for
  that field, 403 otherwise, 409 while an active product rule targets another
  unit).
- Screen: React `web/src/paginas/NormalizacaoQuantidade/` at
  `/casos/:casoId/auditoria-contagem/quantidade` (button on Auditoria de
  contagem, `?produto_canonico_id=` filter): queue of groups, prévia before
  "Gravar regra" (required), rules list with Alterar/Desfazer, "Confirmar médias
  desta página" (current page only); non-admins see "Simular regra" and the
  prévia but cannot write. The counting unit selector is in the canonicals tab
  of Produtos (admin). Not yet exercised in a browser.
- Warnings: the summary returns `itens_aguardando_quantidade` (also per product
  row) and `total_parcial`, the screen shows "N itens fora da conta aguardando
  normalização de quantidade" with a link to the queue; `POST /api/consulta`
  returns `aviso_quantidade` (`texto`, `itens_aguardando_quantidade`,
  `produto_canonico_ids`) when the query reads `contagem_itens` or `itens_nota`,
  never changing the SQL. The NL→SQL schema now exposes `unidade_contagem`,
  `origem_fator`, `motivo_conversao`, `fator_sugerido`, `confianca_sugestao` and
  talks about the product's counting unit instead of "KG".
- Export: 51 columns, titles say "unidade final" (dict keys unchanged), 9 new
  ones, and each quantity column sums to the summary **per unit**.
  `conferir_contagem` does not compare items counted in a non-KG unit with the
  external kg count (list "outra unidade").
- Reprocessing registry entry `recontagem_normalizacao_quantidade_2026_11`
  only enqueues the recount of every case at worker boot (no XML re-read; the
  query user needs no new GRANT, `regras_conversao` is not whitelisted).
  Rollback caveat: the old image's `excluir_caso` fails with `IntegrityError`
  on a case that has rules (no data lost).
- Open firm decisions (not implemented, don't assume): default reading of
  FD10 + "1KG", case rules overriding the automatic conversion, the "clear"
  band of the price tie-break, a general (all cases of the client) rule scope.

**Products screen** (`app/api/routes_produtos.py`, React
`web/src/paginas/Produtos/`) has three tabs: suggestions, canonicals and
"Itens por descrição", backed by `GET /api/produtos/descricoes` (items of the
case grouped by original description, brand and canonical, cancelled notes
included: item/note counts, period, pending suggestions, how the items landed
in the count (`entrou`/`devolucao_descontada`/`saiu`/`fora`/`sem_calculo`) and
the most frequent out-of-count reason; literal search of up to 10 AND tokens,
filters `sem_canonico`, `produto_canonico_id`, `tipo`; `sem_canonico` with
`produto_canonico_id` is 422). It is how unlinked descriptions are found and
linked to a canonical. `listar_canonicos` counts items only within the case.
`_disparar_recalculo` is best-effort after the commit, but logs a warning when
the recount can't be enqueued instead of swallowing it.
The suggestions list (`GET /sugestoes`) searches up to 10 space-separated
terms, all of them in the original description OR all in the suggested
canonical's name (literal `contains`, autoescaped, `busca` ≤ 200 chars), and
returns `item_ja_vinculado` (pending suggestion whose item already points to
another canonical). `_revisar` locks the item, then the suggestion
(`SELECT … FOR UPDATE`, `populate_existing`, always in that order) and
refuses a plain confirm when the item is already linked elsewhere ("use
Escolher produto"); batch confirm/reject take at most 200 ids, sorted by
`item_nota_id` to keep the lock order, with a `flush` per item.
`reatribuir_item` also locks the item.

**Rule-based normalization triage** (branch `feat/normalizacao-regex`, docs in
`Projeto/docs/normalizacao/`): a deterministic pre-AI step that suggests the
canonical when the case's own human links agree. Three deploys gated by
measured numbers: deploy 1 (R1–R3b, measurement only, no migration of its
own, the rule writes nothing and changes nothing sent to the AI; done and
already in `main` via PR #62, which carries `e4b8d2f6a1c3` after `origin/main`
was merged into the branch on 2026-10-31; `main` is not on `prod` yet)
→ gate P1 (SIM ≥ 20% of pending keys and historical consistency ≥ 99%) →
deploy 2 (R4: migration with 8 frozen columns on `sugestoes_normalizacao`,
origin IA/regra, prediction, first human review; R5a: env
`NORMALIZACAO_TRIAGEM` = `desligada`/`sombra`/`sim`, default `desligada`,
shadow mode records but still sends everything to the AI) → gate P2 (≥ 99%
hits on ≥ 100 distinct reviewed decisions, Wilson lower bound ≥ 97%) →
deploy 3 (R5b: SIM becomes a PENDING suggestion of the rule, plus a per-case
alarm; R6: "Regra"/"IA" badge on the screen) → R7 copies the core to the
notas-sefaz repo. **Only a human writes the link**, even with SIM.
- `app/contagem/triagem_nucleo.py` (`VERSAO_NUCLEO = "2"`) is a portable
  core: standard library only, no I/O, brands and lists come in as
  parameters, shared byte-for-byte with notas-sefaz (don't edit without that
  sync; `tests/test_triagem_nucleo.py` checks version, hash and imports). It
  now owns `normalizar` (re-exported as `marca.normalizar_texto`) and the
  canonical-name cleaning/key functions, re-exported by `nome_canonico.py`
  (behaviour frozen by `tests/fixtures/nome_canonico_golden.json`).
  `triar()` classifies an item as `SIM`/`TALVEZ_SIM`/`TALVEZ_NAO`/`NAO`; SIM
  (confidence 0.99) needs all locks: (1) 8-digit NCM ≠ `00000000`, (2) an
  identity word (3+ letters, outside the empty/generic/brand lists), (3)
  human-linked history of non-cancelled items in the case with the same
  normalized description, brand and NCM, (4) that history points to a single
  canonical, (5) the canonical exists in the case with the same brand, (6) no
  rejection or later-corrected confirmation of that suggestion. Never uses
  other cases' history.
- `app/contagem/triagem.py` is the adapter: `marcas_em_memoria` (brands
  computed in memory, nothing written), `carregar_contexto`, `classificar`.
- `app/scripts/medir_normalizacao.py`, read-only, never calls the AI:
  `consumo` (per-run tokens from the audit log, `--desde` in UTC, inclusive),
  `estimar` (`p1_cobertura_chaves`, `itens_por_trava`, estimated AI calls
  with/without SIM), `consistencia` (`p1_consistencia`). Without `--detalhes`
  the output has no descriptions/names, safe to paste.
- Open decision before R5b: a single human link is enough for SIM today
  (generic descriptions like "MERCADORIA DIVERSA" would get SIM 0.99).

**Name filter before normalization** (branch `feat/filtro-normalizacao-por-nome`,
docs in `Projeto/docs/normalizacao/filtro-por-nome.md`): the React "Normalizar
produtos pendentes" button opens `web/src/paginas/Produtos/ModalNormalizar.tsx`
(free-text product names, or "Normalizar todos os produtos"). `POST /normalizar`
takes optional `nomes` (≤ 50, ≤ 200 chars each, deduplicated by
`filtro_nomes.chave_termo`; empty list, invalid name or combination with
`repetir_sem_sugestao` is 422) and passes `kwargs={"nomes", "usuario_id"}` to
the task only when there are names (call otherwise unchanged). In
`_normalizar_produtos_pendentes`, after dedup and before the batches,
`app/contagem/filtro_nomes.py::classificar` (pure, `rapidfuzz`, never AI) gives
each description its best score (0–1, 4 decimals) among all names: per-word
coverage of the name (equal 1; 0.9 for an abbreviation in the description with
4+ letters, for a typed word that is the start of a description word covering
≥ 75% of it, or for a word glued in the middle of another; `fuzz.ratio` ≥ 70,
≥ 80 for words ≤ 5 letters; digits only equal) weighted by word length, or 1
when the whole name without spaces is inside the description aligned on word
boundaries. Only scoring pairs are visited (cdist + bisect/find + inverted
index; 50k descriptions × 50 names ≈ 3 s). Approved =
score ≥ `settings.normalizacao_filtro_limiar` (env
`NORMALIZACAO_FILTRO_LIMIAR`, default 0.65, validated in `config.py`). A
different measure only lowers the score (firm's decision). Rejected items get
no write at all and stay pending. Before the 1st batch, in its own commit
after a lock check, `_filtrar_por_nome` writes a `LogAuditoria`
`normalizacao_filtro` (user, names, limit, `VERSAO_FILTRO`, totals) and one
`AprovacaoFiltroNormalizacao` per approved item (own description copy, matched
name, similarity; item/case FKs `SET NULL`); if that fails the run ends with
`falha_filtro` and nothing goes to the AI (not fail-open). Counters
`itens_aprovados_filtro`/`itens_retidos_filtro`/`descricoes_aprovadas_filtro`
go to the result, PROGRESS and the consumption log. Admin route
`GET /api/logs-auditoria/{id}/aprovacoes-filtro` feeds the audit page details.

**Normalization run audit log**: every `normalizar_produtos_pendentes` run
(any outcome, including `interrompida` on `BaseException`) writes a
`LogAuditoria` with `acao="normalizacao_execucao"`, `usuario_id` NULL (shown as
"Normalização automática") and a JSON summary of structured fields only (never
`motivo`, which may carry item descriptions): counters, `itens_ja_resolvidos`,
`duracao_segundos` and `consumo`, collected by the `ContextVar`
`app/ai/consumo.py` (Claude attempts/responses and the four token kinds,
Gemini embedding calls split by query/document, descriptions sent, which sums
per attempt). Fail-open, own session. The React audit page formats it.
The worker re-reads which batch items are still pending (`filtrar_pendentes`,
same rule as the initial query, including `ia_sem_sugestao_em IS NULL`, also
used by `medir_normalizacao estimar`) before and after the Claude call, with a
`rollback` to refresh the MySQL REPEATABLE READ snapshot, and
`_exigir_sessao_sem_escrita` fails the attempt if the session holds an
unflushed write at that point.

**Automatic reprocessing after a deploy** (re-reading stored XMLs when the
parser changes): the registry `app/reprocessamento/registro.py::REPROCESSAMENTOS`
maps a unique name to a description and an `executar` function (today it wraps
`reprocessar_campos_auditoria`). Each run is a row in
`execucoes_reprocessamento` (status `na_fila`/`em_andamento`/`concluido`/`falhou`,
scope `todos`/`caso`, `disparado_por_id` NULL = system). On `worker_ready`, the
scheduler (`agendar_reprocessamentos_pendentes`) enqueues every registry name
without a `concluido` run of scope `todos`, and marks orphan `em_andamento` runs
as `falhou`; it never takes the worker down. One run at a time system-wide, via
the global lock `app/core/trava_reprocessamento.py` (Redis, renewed per batch).
Each run writes the audit logs `reprocessamento_iniciado` and
`reprocessamento_concluido` or `reprocessamento_falhou` (shown as "Sistema
(deploy)" when automatic). Routes: `GET /api/reprocessamentos/{id}` (admin) and
`POST /api/reprocessamentos/{id}/repetir` (superadmin only, same scope as the
original, 409 while another run is active, 422 if the name left the registry or
the case was deleted); the React "Logs de Auditoria" modal shows the details and
the "Repetir reprocessamento" button (superadmin only). Tests swap the lock for
a dict via the autouse `trava_reprocessamento` fixture in `tests/conftest.py`.
**Convention:** a PR that changes the parser or the fields read from the XML adds
a NEW registry entry with a unique name, never reused (the name is what records
that the reprocessing was already done).

**Two async paths, don't confuse them:**
- The app's own domain logic (uploads, parsing, normalization, notifications) is
  synchronous SQLAlchemy (`SessionLocal` from `app/core/database.py`) dispatched
  to Celery tasks — see `app/workers/tasks.py`.
- `fastapi-users` (registration/login/JWT) requires an `AsyncSession` and uses a
  separate async engine (`AsyncSessionLocal` / `get_async_session`) that's driver
  is swapped (`mysql+pymysql` → `mysql+asyncmy`) but points at the same DB. Don't
  mix the two sessions in one request.

**Route handlers that aren't `Depends`-injected open `SessionLocal()` directly**
(e.g. `app/api/routes_produtos.py`, `app/api/routes_contagem.py`,
`app/api/routes_auth.py::_processar_decisao`, and the scripts
`reprocessar_campos_auditoria`/`conferir_contagem`).
Tests patch these at the module level (`monkeypatch.setattr("app.api.routes_auth.SessionLocal", ...)`,
`monkeypatch.setattr("app.workers.tasks.SessionLocal", ...)`) — if you add a new
module that opens `SessionLocal()` at call time, it needs the same monkeypatch
treatment in `tests/conftest.py` to be testable.

**AI has three call sites across two providers — don't confuse them:**

- **Product normalization** (`app/ai/normalizador_produtos.py`,
  `sugerir_normalizacao()`) and **NL→SQL query layer**
  (`app/api/routes_consulta.py`, `app/ai/consulta_nl_sql.py::gerar_plano_consulta()`)
  both run on **Anthropic Claude** (`anthropic` SDK, `client.messages.create`,
  model `settings.anthropic_model` — default `claude-sonnet-5`). Structured
  output is done via forced tool-use (`tool_choice={"type": "tool", "name":
  ...}`), not free-text JSON parsing: the SDK returns the parsed dict directly
  in the `tool_use` content block's `.input`, validated against the module's
  private Pydantic response models. Both calls use **prompt caching**:
  `system` is a block with `cache_control: ephemeral` (the breakpoint also
  covers the tool), and the user message is a list of blocks where the case
  catalog block is cached when it is stable. Normalization: only the canonicals
  loaded at the start of the run are the cached prefix
  (`_CatalogoEmMemoria.quantos_da_carga` -> `sugerir_normalizacao(...,
  quantos_estaveis=N)`), the ones created during the run go in a second
  uncached block, and with the embedding pre-filter nothing of the catalog is
  cached (`quantos_estaveis=0`). NL→SQL: `cachear_catalogo` (False when the
  catalog was pre-filtered). The cached block must stay byte-identical between
  calls (catalog loaded ordered by id, no variable data in it).
  `app/ai/uso_anthropic.py::registrar_uso` logs `usage` (input, output, cache
  creation and cache read tokens) after every call and warns on
  `stop_reason == "max_tokens"`: that is where to read the real cost.
  `thinking` is explicitly disabled on both
  calls (rules are fully explicit in each system prompt, so extended thinking
  only adds latency/cost). NL→SQL's retry policy lives in
  `app/ai/anthropic_retry.py` (`retry_anthropic`, tenacity, 3 attempts,
  retries on 429/5xx via `anthropic.APIStatusError.status_code`, and on
  connection/timeout errors) — **not** the same module as embeddings below.
  Normalization deliberately does **not** use `retry_anthropic`: its only
  retry layer is the per-batch one in the worker (see below), otherwise each
  batch attempt would multiply into up to 3 API calls. The project used Anthropic
  originally, switched to Gemini for a while (`google-genai`, see git history
  around `feat(config): troca provedor de IA de Anthropic para Google
  Gemini`), then moved these two call sites back to Claude, keeping Gemini
  only for embeddings.
- **Embeddings** (`app/ai/embeddings.py`) still run on **Google Gemini**
  (`google-genai` SDK, model `settings.gemini_embedding_model` — default
  `gemini-embedding-2`; check that default against
  `ai.google.dev/gemini-api/docs/deprecations` before assuming it's current,
  Google's embedding model lineup churns), used only as a pre-filter before
  product normalization. The worker sends the normalization model a list of
  candidate canonical products as context on every batch call
  (`TAMANHO_LOTE_IA = 50` items per call in `app/workers/tasks.py`) and asks
  it to match or propose new ones. Each item goes with its index, its
  deterministic brand (`motor.atribuir_marcas` runs before batching), NCM,
  unit and emitter; the answer is matched **by index**, never by echoed text
  (items without an answer are logged and counted in `itens_sem_resposta`).
  Items are deduplicated by (normalized description, brand). The model never
  chooses the brand: a new canonical takes the item's brand, and a suggestion
  for an existing canonical with a different brand is dropped
  (`sugestoes_descartadas_marca`). The tool schema no longer asks for the
  `descricao_original` echo (output tokens); `SugestaoIA` still accepts it as
  optional. `NovoProdutoCanonicoIA` caps `nome_canonico` (255) and `categoria`
  (120) at the column sizes, so an oversized value fails the call's validation
  (not memorized, call is redone) instead of a repeated INSERT failure, and
  `sugerir_normalizacao` raises on `stop_reason == "max_tokens"` (a cut answer
  must not mark items as `sem_resposta`). Canonical name = product + brand, no
  package size, conservation state (CONGELADO/CONG/RESF...) or packaging
  (IWP/PVAR/vácuo/bandeja/granel/inteiro); what changes the product
  (defumado, temperado, a different cut) stays. Enforced after the AI by
  `app/contagem/nome_canonico.py`: a proposed new canonical whose
  `chave_nome_canonico` (cleaned name, brand) matches an existing one is
  linked to it instead, and a created one gets `limpar_nome_canonico`.
  Doubtful terms (`TERMOS_EM_DUVIDA`, incl. INT = integral?) stay in the
  name. For small catalogs
  (`len(canonicos_existentes) <= LIMIAR_FILTRO_EMBEDDING`, 150) that candidate
  list is still the whole case catalog, same as always. For larger catalogs,
  `app/ai/embeddings.py` generates a Gemini embedding per description and per
  canonical name, and `selecionar_candidatos_similares()` narrows each
  batch's candidate list to the union of the `TOP_K_CANDIDATOS` (15) most
  cosine-similar canonicals per description (capped at
  `MAX_CANDIDATOS_POR_LOTE`, 150) — cosine similarity is computed in-process
  with numpy over `ProdutoCanonico.embedding` (a `LargeBinary` column storing
  a raw float32 vector via `numpy.tobytes()`, paired with an
  `embedding_modelo` column recording which Gemini model produced it —
  migrated from an earlier JSON representation by
  `5f2e9a1c7d34_embedding_blob_float32_e_modelo`; no vector DB/extension
  involved, MySQL stays on 8.0). Every new `ProdutoCanonico` (AI-created or
  via `POST /api/produtos/canonicos`) gets its embedding generated
  immediately; pre-existing rows, or rows embedded under a previous
  `gemini_embedding_model`, need `app/scripts/backfill_embeddings.py` run
  once per environment (it re-embeds anything with
  `embedding_modelo != settings.gemini_embedding_model`, not just nulls). The
  AI **never writes `produto_canonico_id` directly** — it only creates
  `SugestaoNormalizacao` rows with `status=PENDENTE`; a human
  confirms/rejects via `POST /api/produtos/sugestoes/{id}/confirmar|rejeitar`,
  which is what actually sets `ItemNota.produto_canonico_id`.
- **Normalization runs batch by batch** (`normalizar_produtos_pendentes`):
  each batch is sent, committed, and only then the next one goes. A failing
  batch (any exception: API, Pydantic, Gemini embedding, DB) is rolled back
  and retried up to `TENTATIVAS_POR_LOTE` (3) times with
  `ESPERAS_ENTRE_TENTATIVAS` between tries; on the last failure the task
  stops with `status="falha_lote"` (`lote_com_falha`, `lotes_salvos`,
  `motivo`), keeping earlier batches. Re-triggering resumes naturally,
  since items with a suggestion drop out of the pending query. The
  in-memory catalog (`_CatalogoEmMemoria`) only learns a batch's new
  canonicals **after** its commit, so a rolled-back id is never offered to
  the AI. Progress is published as Celery state `PROGRESS`
  (`lotes_salvos`/`total_lotes`, `itens_marcados_sem_sugestao`), surfaced by
  `GET /normalizar/{id}/status`. **A failure after the Claude call does not pay
  for it twice:** `_processar_lote_normalizacao` keeps the answer in a
  per-batch dict (`memoria_resposta`) keyed by (effective batch keys after the
  `ja_sugeridos` filter, ids of the candidates sent); the next attempt reuses it
  only if both are identical (the candidates are compared by id, name, brand and
  category), otherwise (batch shrank, reloaded catalog changed
  the candidates) or when the call/Pydantic validation itself failed, it calls
  again.
- **Items the AI could not suggest are marked, not re-sent**:
  `itens_nota.ia_sem_sugestao_em`/`ia_sem_sugestao_motivo` (`sem_resposta`,
  `sem_canonico_nem_novo`, `marca_no_nome`, `nome_nao_cabe`,
  `marca_diferente`) are written in the batch's own transaction (a rollback
  undoes the mark; `SugestaoNormalizacao.produto_canonico_sugerido_id` is NOT
  NULL, so the mark can't live there). The pending query skips marked items.
  `POST /normalizar` takes `repetir_sem_sugestao` (default false): the task then
  clears the case's marks before building the batches. `GET
  /normalizar/sem-sugestao` returns `itens_marcados_sem_sugestao` for the React
  button "Tentar de novo os itens sem sugestão" (next to "Normalizar", shown
  only when the count is > 0). Linking an item to a canonical by hand (confirm,
  correct or `PATCH /itens/{id}`) clears the mark, and so does
  `atribuir_marcas` when an item's brand changes (the earlier decision rested on
  another brand). The marks of a batch are accumulated and written as one
  UPDATE per reason at the end of the batch (no row lock held during the Gemini
  calls), and the per-attempt re-read (`ja_sugeridos`) also skips marked items
  (ambiguous commit). `POST /normalizar` sends `args=[caso]` and only adds the
  2nd argument when `repetir_sem_sugestao` is true (old worker during a
  deploy). Streamlit doesn't send the field.
- **One normalization per case at a time**: `app/core/trava_normalizacao.py`
  keeps a Redis key per `cliente_caso_id` (value = owning task_id, TTL 900s,
  compare-and-set/delete via Lua). The task renews it before every batch
  attempt and re-checks ownership right before each commit (lost lock →
  rollback + `falha_lote`, never a commit racing another run); the Claude
  call is capped at 300s (`_TIMEOUT_SEGUNDOS`) so one attempt fits the TTL.
  Each attempt also re-reads which batch items already have a suggestion
  (ambiguous commit) and, from the 2nd attempt on, reloads the catalog.
  `POST /normalizar` acquires it before enqueueing (409 if held);
  `GET /normalizar/em-andamento` returns the running task_id (releasing a
  lock stuck on an already-finished task) so the React page resumes polling
  after a reload; `GET /normalizar/{id}/status?cliente_caso_id=` adds
  `ativa` (lock still owned) so the page detects a dead task. Not handled:
  Celery redelivering the *same* task_id (Redis visibility_timeout) would
  pass the lock check as the same owner. Tests swap it for a dict (`trava_normalizacao` autouse fixture in
  `tests/conftest.py`); calling the task directly (no Celery request id)
  skips the lock.

**NL→SQL query layer** is fully implemented and tested — not a gap. The
model only *drafts* a `SELECT`; it never runs against the database directly.
Every generated statement passes through
`app/core/sql_seguranca.py::validar_e_finalizar_sql()` first. It parses
the statement with `sqlglot` (MySQL dialect, not regex): single statement
only, `SELECT`-only (no `WITH`), table whitelist (`notas`, `itens_nota`,
`produtos_canonicos`, `contagem_itens`) checked on every `exp.Table` in the tree (comma joins,
subqueries, UNION), no schema-qualified tables, no comments, no `@`
variables, no `SLEEP`/`BENCHMARK`/`USER()`/`DATABASE()`-style functions,
`INTO`/`DUMPFILE` blocked, mandatory `:cliente_caso_id` bind param, outer
`LIMIT` forced to 200 when missing and rejected when above 200. The output
is the original string (never re-emitted by sqlglot). A rejected statement
returns HTTP 422 to the caller instead of running. A second, semantic
validator, `app/core/regras_consulta.py::validar_regras_contagem()`, refuses
`SUM`/`AVG` of a quantity column without its unit column in `GROUP BY` or
fixed by `=` in `WHERE` (also 422). The unit is written by the backend after
each value (the model may not cite `{N.unidade}`); the API returns `unidades`
and, when a query reads `contagem_itens`, `aviso_contagem` (items not yet
counted, last recount failure). A query on `contagem_itens` without `notas`
must filter `contagem_itens.situacao`.

**Cancelled notes option** in NL→SQL: `POST /api/consulta` takes
`canceladas` (`excluir` default = "Sem canceladas", `incluir`, `somente`),
chosen by radio buttons in the React page and sent to the model as an
instruction that overrides the question's wording. It is enforced, not just
requested: `validar_e_finalizar_sql(sql, canceladas)` demands the option's
exact `n.situacao` form (`= 'autorizada'`, `IN ('autorizada','cancelada')`,
`= 'cancelada'`) in the AND chain of the WHERE of **every** SELECT that uses
`notas` (subqueries and UNION branches included), and refuses `situacao`
without the alias, only in `ON`, or with `<>`/`NOT IN`/`OR`; it also refuses
CTE, `LATERAL`, `JSON_TABLE` and `JOIN … USING/NATURAL`. With `incluir`/
`somente` the model must not use `contagem_itens` (the count only sums
authorized notes): totals come from notes and items, in each item's unit,
without KG conversion or return discount, and a query without `notas` is
refused unless it reads only `produtos_canonicos` or comes from the count
(then it runs with a warning that it wasn't checked against the option). A
`contagem_itens`-only query under `excluir` trusts the last recount (a note
cancelled after it still counts until the next one) and the page warns. The
backend appends the cancelled-notes remark to the answer sentence and refuses
a model sentence that talks about cancellation
(`app/core/resposta_consulta.py`); the API returns `canceladas`,
`canceladas_conferida` and `aviso_canceladas` (option not provable, or the
question hints at another intent; intent only warns, never changes the
policy). Streamlit doesn't send the field and gets the `excluir` default.
Also: the user message lists **groups of equivalent canonicals**
(`agrupar_canonicos`) and the model must filter by all ids of a group, a SQL
that filters only part of a group gets a warning
(`regras_consulta.ids_de_canonico_filtrados`, SQL never rewritten); when the
answer is zero, `_diagnostico_do_zero` explains it (items out of the count or
a stale count, skipped with `somente`), and "0 KG" only shows when the unit
is fixed in the WHERE (`regras_consulta.unidade_fixada`). **Catalog pre-filter**:
above `LIMIAR_FILTRO_CONSULTA` (300) canonicals, `routes_consulta._canonicos_para_o_modelo`
embeds the question (`embeddings.gerar_embedding_pergunta`: own Gemini client
with a 5 s `HttpOptions` timeout, no retry) and sends the model the
`TOP_K_CONSULTA` (80) most similar per `selecionar_candidatos_similares` (only
canonicals whose `embedding_modelo` is the current one), plus each selected
canonical's whole `agrupar_canonicos` group, plus **every canonical without an
embedding of the current model** (can't be measured, never dropped; the count
is logged). The canonicals are queried `order_by(id)`. When filtered, the
catalog block of the user message says the list is PARTIAL ("os N mais
parecidos com a pergunta, de M") and tells the model to also use `LIKE` on the
canonical name/description for broad family questions (the system prompt is
untouched, so it stays byte-stable for the cache), the catalog block is not
cached (`cachear_catalogo=False`, `total_catalogo=M`), and the API returns
`aviso_catalogo` (PT-BR notice, shown by the React Consulta page next to
`aviso_contagem`/`aviso_canceladas`). Only what goes to the model is filtered:
the full list still feeds the group-warning, cancelled-notes and diagnostic
logic. Without embeddings, or if the question embedding fails or times out,
the full catalog goes (fail-open, log warning). Statements that pass run
on a separate connection, `SessionConsulta` (`app/core/database.py`),
backed by `DATABASE_URL_CONSULTA`, a MySQL user with `SELECT` only on the
four tables (`docker/mysql/criar_usuario_consulta.sh`, run by hand: after a
migration that adds a whitelisted table, re-run it in every environment, see
the Runbook); it falls back to
the main engine with a warning when unset. Tests patch it next to
`SessionLocal` in `tests/conftest.py`. React (`Projeto/web/src/paginas/Consulta/`) and Streamlit
(`Projeto/frontend/paginas/consulta.py`) both consume this endpoint.

**Security layers** (full write-up in `Projeto/docs/seguranca/seguranca.md`): upload
filenames are reduced to a basename and size-capped
(`routes_upload._nome_arquivo_seguro`), and `LimiteTamanhoCorpoMiddleware`
(`app/core/limite_corpo.py`) caps every request body before routing, since
FastAPI parses multipart before auth; the NL->SQL connection sets
`max_execution_time=10000` and `consultar` is a sync `def`; `SECRET_KEY` is validated at
startup (`config.py`, empty/`change-me`/<32 chars refuses to boot, and
`tests/conftest.py` sets a test key before importing `app`); rate limits
live in `app/core/limite_taxa.py` (Redis fixed window, fail-open, applied
to login/forgot-password/register via `include_router(dependencies=...)`,
keyed by e-mail read by route path, never by Content-Type, and by IP, which
relies on the `web` container's fixed IP 172.28.70.10 being the only
`FORWARDED_ALLOW_IPS` entry in docker-compose.yml
and to `/api/consulta` and `/normalizar` per user; tests swap Redis for a
dict via the autouse `limite_taxa` fixture); `UserManager.validate_password`
enforces 8+ chars and no e-mail inside the password.

**NF-e XML parsing is deliberately non-AI** (`app/parsers/nfe_parser.py`,
`lxml`): the schema is public/stable, so extraction must be 100% deterministic.
Same for the audit counting (`app/contagem/`) and the reconciliation engine
described in the docs (not yet implemented) — they must stay pure logic,
never AI-decided.

**DANFE (PDF) download** (`POST /api/notas/danfe`, `app/relatorios/danfe.py`)
renders the original XML with `brazilfiscalreport`, next to the XML download
button (`web/src/componentes/BarraSelecaoNotas.tsx`, used by Notas Fiscais and
Consulta). Capped at `LIMITE_DOWNLOAD_DANFE` (200, ~0.1 s per PDF) vs. 500 for
XML; the "CANCELADA" watermark comes from `Nota.situacao` (the note's own XML
never says it was cancelled); non-55 models (NFC-e) are refused. Notes that fail
to render are counted in `X-Arquivos-Ausentes`, never a 500.

**Registration/approval flow**: `fastapi-users` creates users active, but
`UserManager.on_after_register` (`app/core/auth.py`) immediately flips
`is_active=False`; a user only gets `is_active=True` once an admin approves via
a signed, single-use, time-limited token (`app/core/tokens.py`,
`itsdangerous`, 30 min default) delivered by email (`app/core/email.py`, caught
by mailhog in dev) and processed by the HTML-response endpoints in
`app/api/routes_auth.py`. `RoleUsuario` (`comum`/`administrador`/`superadministrador`)
is separate from `StatusCadastro` (`pendente`/`aprovado`/`reprovado`) — check both
where relevant. Admin routes use `requer_administrador` (accepts admin **and**
superadmin); `requer_superadministrador` gates role changes (`PATCH
/api/usuarios/{id}`, role only) and `POST /api/usuarios/{id}/redefinir-senha`
(server-generated 8-char password returned once, never logged).
`POST /{id}/bloquear|desbloquear` follow `pode_bloquear` (superadmin: `comum`
and `administrador`; admin: only `comum`). A superadmin can't block, reset the
password of, or change the role of another superadmin (403; demoting one is
DB-only); "blocked" = `APROVADO` + `is_active=False`. No action on
one's own account. Emailed approval links are refused if the admin is no longer
active/admin. First superadmin: `criar_admin --superadmin` (promotes the account
if the e-mail exists).

**Sixteen Alembic migrations exist** (linear chain, no branches): `0c771bc92658`
(initial schema, recreating what was previously created via
`Base.metadata.create_all`) → `baf1eebe0db2` (auth/approval fields on
`usuarios`) → `d3a1f9c2b4e7` (scopes `produtos_canonicos` by
`cliente_caso_id`) → `e29b41d4a716` (`lotes`/`arquivos_lote` +
`StatusProcessamento`) → `5f2e9a1c7d34` (embedding column JSON → BLOB
float32 + `embedding_modelo`) → `8b1e4f6a2c90` (`cnpj_cliente` on
`clientes_casos`) → `c4d6a1f9b7e3` (`PROCESSANDO` added to
`StatusProcessamento` on `arquivos_lote`) → `a8f73b976685` (`EVENTO` status,
`situacao`/`cancelada_em` on `notas` + new `eventos_nfe` table) →
`f1b7c3e9a2d5` (`SUPERADMINISTRADOR` added to `roleusuario`) →
`b5c2d8e1f3a7` (audit counting: tpNF/finNFe/natOp/transport on `notas`, new
`notas_referencias`, GTIN/uTrib/qTrib/brand on `itens_nota`, `marca` on
`produtos_canonicos`, `chave_referenciadora` + protocol in the `eventos_nfe`
unique key, new `contagem_itens`) → `c7e3a9d1f5b2` (nullable `papel`,
`motivo_codigo`, `fator` on `contagem_itens` and `chave_documento` on
`eventos_nfe`) → `d9a4e2b7c1f6` (new `execucoes_reprocessamento` table,
`usuario_id` nullable and `reprocessamento_id` on `logs_auditoria`) →
`e4b8d2f6a1c3` (nullable `ia_sem_sugestao_em`/`ia_sem_sugestao_motivo` on
`itens_nota`) → `f3c9a7e1b5d2` (new `aprovacoes_filtro_normalizacao`
table) → `a6d1c8e4f2b9` (new `regras_conversao` table,
`produtos_canonicos.unidade_contagem` with `server_default 'KG'` and nine nullable
columns on `contagem_itens`) → `b7f2a9c4d1e8` (new `ciclos_agente` and
`regras_vocabulario` tables and the agent columns on `sugestoes_normalizacao`;
current head). A pre-Alembic DB needs `alembic stamp
0c771bc92658` before `upgrade head`; a fresh DB just needs `upgrade head`.

**Known gaps** (don't assume these exist): reconciliation engine
(`AchadoReconciliacao` model exists, nothing populates it) and AI
explanation layer. Registration approval now has both paths: the emailed
single-use links (`app/api/routes_auth.py`) and an admin UI
(`web/src/paginas/AprovacaoDeCadastros`, backed by
`POST /api/usuarios/{id}/aprovar|reprovar` and the batch
`/aprovar-lote|/reprovar-lote` variants in `app/api/routes_usuarios.py`).
**In progress in this clone:** the normalization agent (`app/agente/`, see
"This is a university clone" at the top). R0 is in place; no front is
implemented yet and there is no agent screen.

**`cliente_caso_id` access control is intentionally not implemented**: any
authenticated, approved user can pass any `cliente_caso_id` to
`routes_produtos.py` and `routes_consulta.py` (NL→SQL) and read/act on that
client/case's data — `listar_casos`/`obter_caso` in `routes_casos.py` likewise
return any case to any user. This was a deliberate decision (2026-09-05), not
an oversight: there's no `Usuario`↔`ClienteCaso` link in the schema, only the
global `RoleUsuario` (`comum`/`administrador`). Don't propose per-case
authorization as a bug fix; it's a scoped future feature if the firm ever
needs it.
