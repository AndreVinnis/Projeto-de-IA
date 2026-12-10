# 🛫 Plano de Deploy em Produção (Magalu Cloud + GitHub Actions)

> Plano de execução escrito em 16/10/2026 a partir das notas *Deploy e CI/CD
> (Notas de Discussão)* de 14/10/2026, cruzadas com o código atual do
> repositório (`Projeto/`). Onde as notas e o código divergem, este plano segue
> o código (ver a seção 0).
>
> Fluxo alvo: o código entra em `main` por PR, depois `main` é mesclada em
> `prod` e o deploy é disparado à mão (botão *Run workflow*, escolhendo a
> branch `prod`). O pipeline testa, gera as imagens, publica no GHCR e faz o
> deploy por SSH na VPS. O disparo manual é a aprovação, e o Environment
> `production` só aceita a branch `prod` (ver Fase 1, item 7).
>
> Preços, limites de plano e recursos de provedor citados aqui precisam ser
> conferidos no site de cada provedor antes de contratar.

---

## 0. O que muda em relação às notas de discussão

As notas foram escritas sobre a documentação *Deploy e Operação*, que ainda
descreve a alternativa de embeddings locais. O código seguiu outro caminho, e
isso simplifica bastante o deploy.

| Nas notas | No código hoje | Consequência para o plano |
|---|---|---|
| Worker com PyTorch CPU-only, modelo do Hugging Face embutido, `HF_HUB_OFFLINE`, `OMP_NUM_THREADS` | Embeddings vêm da **API Gemini** (`app/ai/embeddings.py`). Não há modelo local | Some toda a parte de modelo na imagem. A imagem do backend é uma só e leve. A VPS não precisa de vCPU dedicado por causa de inferência |
| Duas filas Celery (`embedding` e `llm`) e Beat | Um worker, uma fila, sem Beat | Nada a separar agora. Beat só entra quando houver tarefa periódica |
| Asaas, webhook, middleware 402 | Não implementado | **Fica fora do go-live.** Cobrança manual no início (ver Fase 8) |
| Health em `/api/health` | A rota é `/health`, e o Caddy só encaminha `/api/*` | Precisa de ajuste de código (passo 2.6), senão o health check externo e o Uptime Kuma não enxergam a API |
| CI com MySQL e Redis como *services* | Os testes rodam em SQLite em memória, com Redis e broker mockados | MySQL no CI só serve para testar as migrations (passo 2.9). Redis no CI não é necessário |
| MySQL 8.4 no CI e na VPS | `mysql:8.0` no dev e no prod | Fixar a **mesma tag exata** nos dois. A linha 8.0 chegou ao fim de suporte em abril de 2026 (conferir), então a migração para 8.4 LTS entra como tarefa pós go-live, ensaiada em staging |
| XMLs originais no object storage | Os XMLs ficam no volume `nfe_uploads` (`/tmp/nfe_uploads`), e o DANFE/download relê o arquivo de lá (`routes_notas.py`) | **O volume `nfe_uploads` é prova e precisa entrar no backup**, junto com o dump do MySQL |
| Compose de produção a criar | `docker-compose.prod.yml` já existe, com Caddy, HTTPS, MySQL/Redis sem porta, Redis com senha, logs rotacionados e serviço `migrate` | O trabalho é adaptar esse arquivo para usar imagens do registry em vez de `build:` |

---

## Fase 1. Pré-requisitos fora do código (fazer antes de contratar)

Nada aqui depende de código. São decisões e registros que, se ficarem para
depois, travam o go-live.

1. **Confirmar o tier das duas chaves de IA.** `ANTHROPIC_API_KEY` precisa ser
   da API comercial (console.anthropic.com) e `GEMINI_API_KEY` precisa estar em
   projeto com faturamento ativo (tier pago). Guardar a política de
   não-treinamento de cada provedor junto ao contrato. **Gerar chaves novas
   exclusivas de produção**, com limite de gasto configurado no painel de cada
   provedor, em vez de reaproveitar as de desenvolvimento.
2. **Registrar por escrito com o escritório** se existe exigência de dado em
   território nacional. É o que justifica o Magalu. Aproveitar o mesmo
   documento para registrar onde ficam os backups (fora do Brasil, se for R2
   ou B2) e quais dados saem para Anthropic e Google (descrições de produto e
   perguntas da Consulta). Se o escritório exigir que até o backup fique no
   Brasil, o destino do backup muda (Object Storage do próprio Magalu, em
   outra região).
3. **Decidir a cobrança do primeiro período.** Recomendação: cobrança manual
   (boleto ou Pix avulso) até a Fase 8. O bloqueio por inadimplência não
   existe no código e não deve atrasar o deploy.
4. **Domínio.** Registrar (ou escolher o subdomínio, ex.:
   `app.dominiodoescritorio.com.br`) e ter acesso ao painel de DNS. O Caddy
   precisa do registro `A` apontando para a VPS antes da primeira subida, senão
   o Let's Encrypt falha e, com tentativas repetidas, aplica limite de emissão.
5. **Provedor de e-mail transacional.** Em produção não existe MailHog. O
   sistema manda e-mail de aprovação de cadastro e de redefinição de senha,
   então é preciso um SMTP real (Brevo, Amazon SES, Zoho, ou o SMTP do próprio
   domínio do escritório). Configurar SPF, DKIM e DMARC no DNS do domínio
   remetente, senão os e-mails caem em spam.
6. **Conta de object storage para backup** (Cloudflare R2 ou Backblaze B2, ou
   Magalu Object Storage, conforme o item 2). Criar um bucket privado e uma
   chave de acesso restrita a esse bucket.
7. **Plano do GitHub. Decidido: GitHub Pro.** O repositório
   `AndreVinnisMacambira/Leitor-de-XML` é privado e usa GitHub Pro:
   Environment `production` restrito à branch `prod`, rulesets de branch. O
   deploy continua **só manual** (`workflow_dispatch`), e o clique em *Run
   workflow* faz o papel da aprovação (*required reviewers* em repositório
   privado exige Enterprise, conferir). Os secrets de deploy são Environment
   secrets (Fase 4).
8. **Gerenciador de senhas.** Todos os segredos de produção (senhas do MySQL,
   do Redis, `SECRET_KEY`, chaves de IA, senha do restic, chave SSH de deploy)
   vão para um gerenciador de senhas. **Não manter o `.env.prod` na pasta do
   OneDrive**: hoje existe um `Projeto/.env.prod` dentro de uma pasta
   sincronizada, o que leva os segredos para a nuvem da Microsoft. Ele está no
   `.gitignore` (verificado), mas o OneDrive não respeita `.gitignore`. Os
   valores de produção devem ser gerados de novo e existir só no gerenciador e
   na VPS.

---

## Fase 2. Mudanças no código

Tudo numa branch `chore/pipeline-deploy`, com PR para `main`. Ordem sugerida,
da mais estrutural para a mais acessória. Os itens marcados **(go-live)** são
obrigatórios antes do primeiro deploy, os marcados **(desejável)** podem vir em
seguida.

### 2.1 Compose de produção usando imagens do registry (go-live)

Arquivo: `docker-compose.prod.yml`.

- Trocar o `build:` do âncora `x-backend` por
  `image: ghcr.io/andrevinnismacambira/leitor-de-xml-backend:${IMAGE_TAG:?defina IMAGE_TAG}`.
  O dono no GHCR precisa estar em minúsculas.
- Fazer o mesmo no serviço `caddy`:
  `image: ghcr.io/andrevinnismacambira/leitor-de-xml-caddy:${IMAGE_TAG:?defina IMAGE_TAG}`.
- Os dois Dockerfiles levam, na imagem final,
  `LABEL org.opencontainers.image.source="https://github.com/AndreVinnisMacambira/Leitor-de-XML"`,
  que vincula o pacote do GHCR ao repositório já no primeiro push.
- Nunca usar `latest` no compose. A tag é sempre o SHA do commit, que é o que
  permite rollback.
- Para continuar testando o compose de produção na máquina de dev (que hoje faz
  `--build`), criar um `docker-compose.prod.build.yml` só com os blocos
  `build:` e usar `-f docker-compose.prod.yml -f docker-compose.prod.build.yml`
  localmente. A VPS nunca usa esse override.
- Fixar a imagem do MySQL numa tag exata (ex.: `mysql:8.0.x`, a última
  publicada da linha) e a do Redis idem (`redis:7.x.y-alpine`). Idealmente por
  digest (`@sha256:...`). A mesma tag do MySQL vai para o job de migrations no
  CI (passo 2.9).
- Adicionar `stop_grace_period: 330s` no `worker`. Uma chamada ao Claude na
  normalização pode durar até 300 s (`_TIMEOUT_SEGUNDOS`), e o padrão do Docker
  é matar o processo depois de 10 s. Com o tempo de graça, o `SIGTERM` do
  deploy vira um *warm shutdown* do Celery, que espera a tarefa corrente: ela
  tem a chance de terminar, ou ao menos de commitar o lote em andamento, antes
  do `SIGKILL`. Atenção ao que isso **não** cobre. `normalizar_produtos_pendentes`
  (`app/workers/tasks.py`) é uma única tarefa para todos os lotes, não trata o
  `SIGTERM` e **não** tem `acks_late` nem `reject_on_worker_lost` (só
  `processar_xml_nfe` tem). Uma normalização longa é cortada aos 330 s, a
  tarefa morre e não é reentregue, a trava de normalização
  (`trava_normalizacao.py`) fica presa até o TTL de 900 s (o usuário recebe 409
  até lá) e um novo disparo retoma dos lotes já salvos. Por isso o deploy
  troca o worker por último (passo 3.9), com a API nova já atendendo.
- Definir `--concurrency` explícito no worker (ex.: `--concurrency=4`), em vez
  de depender do número de CPUs da máquina.
- Considerar limites de memória (`mem_limit`) por serviço, principalmente para
  o MySQL não disputar RAM com o worker. Ajustar depois de medir no staging
  (Fase 5).

### 2.2 Rollback que funcione depois de uma migration (go-live)

Hoje `api` e `worker` dependem de `migrate` com
`condition: service_completed_successfully`. Isso cria uma armadilha no
rollback: se a versão nova aplicou uma migration, a imagem antiga não conhece
aquela revisão, o `alembic upgrade head` dela falha com *Can't locate
revision*, e a API antiga **não sobe**.

A correção não é de código Python, é do roteiro de deploy (passo 3.9). O deploy
roda o `migrate` sozinho **antes** de tocar na stack (`run --rm migrate` com a
tag nova) e só então troca `api` e `caddy`, depois o `worker`, sempre com
`--no-deps`. Os `depends_on` do compose servem só ao `up` manual ou local. No
caminho de rollback, subir com `docker compose up -d --no-deps api worker caddy`,
pulando o `migrate`. Isso só funciona se a migration da versão nova for
retrocompatível (ver Fase 7). Registrar essa regra no comentário de topo do
`docker-compose.prod.yml`.

### 2.3 Dockerfile do backend endurecido (go-live)

Arquivo: `docker/Dockerfile`.

- **Multi-stage**: compilar as dependências (o `mysqlclient` precisa de
  `build-essential` e `pkg-config`) num estágio de build e copiar só o
  resultado (venv ou wheels) para a imagem final. A imagem final leva só a
  biblioteca de runtime do MySQL client, sem compilador.
- **Usuário não-root**: criar um usuário `app` e rodar com `USER app`.
  Atenção ao volume `nfe_uploads`, montado em `/tmp/nfe_uploads`: criar o
  diretório no Dockerfile com dono `app` antes do `USER`, para o volume novo
  herdar a permissão. Em volume já existente (staging), corrigir o dono uma vez.
- **Imagem base fixada por digest**: `python:3.12-slim@sha256:...`.
- `ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1`.
- Aceitar `ARG APP_VERSION` e expor como `ENV APP_VERSION` (é o SHA do commit,
  não é segredo, então `--build-arg` é aceitável aqui). Usado no passo 2.6 e no item 3
  da Fase 8.
- Nenhum segredo entra como `ARG`/`ENV` no build. Segredo de build, se um dia
  existir, vai por *build secret* do BuildKit.

### 2.4 Separar dependências de produção e de teste (go-live)

Hoje `requirements.txt` instala `pytest` e `aiosqlite` na imagem de produção.

- Criar `requirements-dev.txt` com `-r requirements.txt` mais `pytest` e
  `aiosqlite`.
- O CI instala `requirements-dev.txt`. O Dockerfile instala só
  `requirements.txt`.
- Atualizar o README e o `CLAUDE.md` (a seção *Commands* cita
  `pip install -r requirements.txt` para rodar os testes).
- **(desejável)** Gerar lockfile com hashes (`pip-compile --generate-hashes`
  ou `uv pip compile --generate-hashes`) e instalar com `--require-hashes`.

### 2.5 `.dockerignore` mais restrito (go-live)

Hoje ele já exclui `.env*` e `.git`, que era o essencial. Acrescentar o que não
precisa ir para a imagem do backend: `tests/`, `frontend/` (Streamlit, fora de
produção), `web/` (o React vai na imagem do Caddy, que copia `web/`
explicitamente, então conferir que o `Dockerfile.caddy` continua funcionando,
ou usar um `.dockerignore` por Dockerfile, no formato
`docker/Dockerfile.dockerignore`), `docker-compose*.yml`, `*.md`,
`.pytest_cache`. E qualquer pasta onde já tenha passado XML real de cliente.

### 2.6 Health check alcançável de fora (go-live)

A rota `/health` existe (`app/main.py`), mas o Caddyfile só encaminha `/api/*`,
então `https://dominio/health` cai no `index.html` do React e responde 200
mesmo com a API fora do ar. Isso engana o Uptime Kuma e o health check do
deploy.

- Adicionar `GET /api/health` (manter `/health`, que o healthcheck do Docker
  usa). Resposta mínima: `{"status": "ok", "versao": APP_VERSION}`.
- **(desejável)** Uma variante que confira o banco e o Redis (`SELECT 1` e
  `PING`) com timeout curto, para o monitor externo detectar banco caído, não
  só processo vivo. Sem expor detalhes de erro na resposta.
- Teste em `tests/` cobrindo a rota.

### 2.7 Ajustes no Caddy (go-live)

Arquivos: `docker/Dockerfile.caddy` e `docker/Caddyfile`.

- Fixar `caddy:2.8.4-alpine` e `node:22-alpine` por digest.
- Conferir se a versão do Caddy ainda é a mais recente da linha 2.x e
  atualizar se houver correção de segurança.
- **(desejável)** `Content-Security-Policy` no Caddyfile. Testar no staging,
  pois CSP mal ajustada quebra a SPA.

### 2.8 Workflow de testes reaproveitável (go-live)

Arquivo: `.github/workflows/tests.yml`.

- Hoje ele dispara em push para qualquer branch exceto `main`. Acrescentar
  `prod` em `branches-ignore`: o push em `prod` só acontece pelo merge do PR
  `main → prod`, que já rodou os testes no gatilho `pull_request`, e o deploy
  chama os testes de novo. Adicionar o gatilho `workflow_call`, para o workflow
  de deploy chamar exatamente os mesmos jobs.
- Acrescentar `pull_request` com destino `prod`, para o PR `main → prod` já
  mostrar os testes antes do merge.
- Fixar as actions por SHA (`actions/checkout@<sha> # v4.x.x`), não por tag.
- Declarar `permissions: contents: read` no topo.
- Trocar `pip install -r requirements.txt` por `requirements-dev.txt` (passo
  2.4).

### 2.9 Job de migrations contra MySQL real (go-live)

Os testes usam SQLite e por isso não pegam erro de migration específico do
MySQL (tipo de coluna, `ALTER` de enum, tamanho de índice). Como migration é a
parte irreversível do deploy, vale um job a mais:

- *Service* `mysql` com **a mesma tag exata** do `docker-compose.prod.yml`.
- `alembic upgrade head` numa base vazia.
- **(desejável)** `alembic downgrade -1` seguido de `upgrade head` de novo, para
  conferir que a última migration tem downgrade funcional.

Esse job entra no `tests.yml` e, portanto, também roda em todo PR.

### 2.10 Workflow de deploy (go-live)

Arquivo novo: `.github/workflows/deploy-prod.yml`. Resumo no Apêndice A. Pontos
que precisam estar nele:

- Gatilho **só** `workflow_dispatch`. Sem *required reviewers* (em
  repositório privado exigem Enterprise), o clique manual é a aprovação. Como
  o botão aceita qualquer branch, o job `checar-ref` falha com `::error::` se
  `github.ref != 'refs/heads/prod'`, e todos os outros jobs dependem dele.
  Rodar sempre com *Use workflow from: prod*.
- `environment: production` no job `deploy`; secrets de deploy são
  Environment secrets. O job `build` fica sem environment (usa só o
  `GITHUB_TOKEN`).
- O registry é montado a partir de `github.repository_owner` em minúsculas
  (`ghcr.io/andrevinnismacambira`), e precisa bater com o `image:` do
  `docker-compose.prod.yml`.
- `concurrency: { group: deploy-prod, cancel-in-progress: false }`.
- `permissions: contents: read` no topo, `packages: write` só no job de build.
- Job `testes`: `uses: ./.github/workflows/tests.yml`.
- Job `build` (depende de `testes`): `docker/setup-buildx-action`,
  `docker/login-action` no `ghcr.io` com `GITHUB_TOKEN`, dois
  `docker/build-push-action` (backend e caddy) com tag `${{ github.sha }}`,
  `build-args: APP_VERSION=${{ github.sha }}` (só no backend), cache `type=gha`
  com `scope` diferente por imagem.
- Scan com Trivy (`aquasecurity/trivy-action`) nas duas imagens, falhando em
  `CRITICAL` (com `ignore-unfixed: true` para não travar em CVE sem correção).
  O build usa `load: true` e `push: false`, o scan vem em seguida e o `docker
  push` só roda depois dos dois scans: imagem reprovada não chega ao registry.
- Job `deploy` (depende de `build`): carrega a chave SSH e o `known_hosts` dos
  secrets (passados por `env:`, nunca interpolados no script), roda
  `ssh deploy@host <sha>` e remove a chave no fim. Nada além do SHA é enviado
  (a chave é restrita a um comando só, passo 3.8).
- Ao final, gravar no *job summary* qual SHA subiu, quem disparou, o horário e
  o resultado.
- Timeouts: `timeout-minutes: 30` nos jobs `build` e `deploy`. O `ssh` do
  deploy usa `-o BatchMode=yes -o ConnectTimeout=15 -o ServerAliveInterval=30
  -o ServerAliveCountMax=10`, e o `deploy.sh` termina sozinho (inclusive o
  rollback) mesmo se a sessão cair (Apêndice B).
- Limitação conhecida: um *Re-run* reconstrói as imagens e sobrescreve no GHCR
  a tag do mesmo SHA, possivelmente com outro digest (o `apt` da imagem não é
  fixado). Melhoria futura: pular o build se a tag já existir no registry, ou
  fazer o deploy por digest em vez de tag.

### 2.11 Dependabot (go-live)

Arquivo novo: `.github/dependabot.yml` cobrindo `pip` (`/`), `npm` (`/web`),
`docker` (`/docker`) e `github-actions` (`/`). Frequência semanal, PRs para
`main`.

### 2.12 Documentação (go-live)

- Runbook de uma página: [`runbook-de-producao.md`](runbook-de-producao.md) (conteúdo na
  Fase 6).
- Atualizar o comentário de topo do `docker-compose.prod.yml` (ele hoje ensina
  `up -d --build`, que deixa de ser o caminho).
- Nota no topo de *Deploy e Operação* apontando para este plano, já que a §7
  (CI/CD) e a §3 (modelo local) daquela página ficam desatualizadas.
- Atualizar a seção de CI do `CLAUDE.md` do projeto.

---

## Fase 3. Infraestrutura no Magalu Cloud

### 3.1 Contratar a VM

- **Tamanho de partida: 4 vCPU, 8 GB de RAM, 100 GB de SSD.** Sem modelo local,
  os 16 GB das notas não são necessários. vCPU dedicado deixou de ser
  requisito. Medir no staging (Fase 5) e ajustar.
- Ubuntu Server LTS mais recente oferecido.
- IPv4 público fixo (conferir se está incluso ou é cobrado à parte).
- Região conforme o item 2 da Fase 1.
- Conferir se o Magalu oferece snapshot de disco agendado. Se oferecer,
  ativar como camada extra (não substitui o backup do passo 3.11, porque fica no
  mesmo provedor).

### 3.2 Firewall em duas camadas

- **Security group do Magalu**: entrada só 22, 80, 443 (TCP) e 443 (UDP, para
  HTTP/3). Saída liberada (a API precisa falar com Anthropic, Gemini, SMTP,
  GHCR e o storage de backup).
- **`ufw` na VM** com as mesmas regras. Atenção: portas publicadas pelo Docker
  passam por fora do `ufw`. Hoje só o Caddy publica porta, então está correto,
  mas é por isso que MySQL e Redis **nunca** podem ganhar `ports:` no compose
  de produção.

### 3.3 Endurecimento básico do sistema

1. Criar um usuário administrativo pessoal (ex.: `andre`) com sudo e chave SSH
   própria.
2. `/etc/ssh/sshd_config`: `PasswordAuthentication no`,
   `PermitRootLogin no`, `KbdInteractiveAuthentication no`,
   `AllowUsers andre deploy`.
3. `fail2ban` com a jail do `sshd`.
4. `unattended-upgrades` para patches de segurança do sistema.
5. Fuso horário `America/Sao_Paulo` e NTP ativo (logs e backups com hora
   correta).
6. Swap pequena (2 a 4 GB) como colchão contra OOM em pico de lote.

### 3.4 Docker

- Instalar Docker Engine e o plugin Compose pelo repositório oficial da
  Docker (não o pacote `docker.io` da distribuição).
- Habilitar `live-restore` em `/etc/docker/daemon.json` (contêineres continuam
  rodando durante atualização do daemon).

### 3.5 DNS

- Registro `A` do domínio apontando para o IP da VM (e `AAAA` só se a VM tiver
  IPv6 funcional, senão o Let's Encrypt pode tentar por IPv6 e falhar).
- Esperar a propagação e conferir com `dig` antes do primeiro `up`.

### 3.6 Estrutura de diretórios na VM

```
/opt/leitorxml/
  .env.prod                 # 640, dono root, grupo deploy (leitura)
  repo/                     # checkout esparso só do compose e do docker/mysql
    .env.prod -> ../.env.prod   # symlink (ver abaixo)
  deploy.sh                 # dono root, 755, deploy não pode editar
  estado/tag_atual          # SHA em produção
  estado/tag_anterior       # SHA para rollback
  backups/                  # dumps locais pré-deploy (manter os 3 últimos)
```

O compose de produção referencia `./docker/mysql` (script do usuário somente
leitura), então ele precisa existir na VM. Recomendação: o próprio `deploy.sh`
faz `git fetch` e `git checkout <sha> -- docker-compose.prod.yml docker/mysql`
num checkout esparso em `/opt/leitorxml/repo`, usando uma **deploy key somente
leitura** cadastrada no repositório. Assim o compose que sobe é sempre o do
mesmo commit das imagens.

O `deploy.sh` não define o remote, ele usa o `origin` que o clone deixou. Por
isso o clone inicial (uma vez, como `deploy`) precisa usar a URL SSH, que é a
que a deploy key autentica:

```bash
git clone --no-checkout --filter=blob:none \
  git@github.com:AndreVinnisMacambira/Leitor-de-XML.git /opt/leitorxml/repo
```

Se o clone foi feito com outra URL, corrigir com
`git -C /opt/leitorxml/repo remote set-url origin git@github.com:AndreVinnisMacambira/Leitor-de-XML.git`.

O `env_file: .env.prod` do compose é relativo ao arquivo do compose, então
resolve para `/opt/leitorxml/repo/.env.prod`, que não existe (o arquivo de
verdade fica em `/opt/leitorxml/.env.prod`, fora do checkout, para o
`git checkout` nunca encostar nele). A correção é um symlink, feito **uma vez,
como root, depois do clone**:

```bash
ln -s ../.env.prod /opt/leitorxml/repo/.env.prod
```

O `--env-file` da linha de comando só alimenta a interpolação do `${...}` no
próprio compose, e o `env_file:` dos serviços é lido à parte, daí a
necessidade dos dois caminhos. O `.gitignore` do repositório ignora `.env.*`,
então o link não aparece como alteração no checkout esparso.

O `.env.prod` fica `640`, dono `root`, grupo `deploy`, e não `600`: o
`deploy.sh` roda como `deploy` e lê o arquivo (`DOMINIO`, `--env-file`).

### 3.7 `.env.prod` na VM

- Gerar **todos** os valores de novo para produção, nunca reaproveitar os de
  dev: `SECRET_KEY` (`python -c "import secrets; print(secrets.token_urlsafe(48))"`),
  `MYSQL_ROOT_PASSWORD`, `MYSQL_PASSWORD`, `MYSQL_CONSULTA_PASSWORD` (sem aspas
  simples nem barra invertida, ver `criar_usuario_consulta.sh`),
  `REDIS_PASSWORD`.
- Preencher `DOMINIO`, `EMAIL_ACME`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`,
  `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_USE_TLS=true`,
  `EMAIL_FROM` (domínio com SPF/DKIM).
- Conferir os nomes contra o `.env.example` e contra o bloco `x-backend-env` do
  compose (as URLs de banco, Redis, CORS e cookie são montadas pelo compose,
  não precisam estar no arquivo).
- Copiar para a VM por `scp` a partir do gerenciador de senhas, nunca por
  e-mail ou chat. `chown root:deploy` e `chmod 640` (o `deploy.sh` roda como
  `deploy` e precisa ler; o grupo não escreve e o resto do sistema não lê).

### 3.8 Usuário e chave de deploy

1. Usuário `deploy` sem sudo, sem senha, no grupo `docker`. O grupo `docker`
   equivale a root na prática, por isso a chave dele é restrita.
2. Gerar um par de chaves **exclusivo** para o pipeline
   (`ssh-keygen -t ed25519 -C deploy-github-actions`). A privada vai para o
   GitHub Secret, a pública para `/home/deploy/.ssh/authorized_keys` assim:

   ```
   command="/opt/leitorxml/deploy.sh",restrict ssh-ed25519 AAAA... deploy-github-actions
   ```

   Com `command=`, qualquer coisa que o Actions mande vira só argumento do
   script (chega em `$SSH_ORIGINAL_COMMAND`). O `restrict` desliga TTY,
   encaminhamento de porta e de agente.
3. Coletar o host key da VM (`ssh-keyscan -t ed25519 <ip>`), **conferir a
   impressão digital pelo console do Magalu** e guardar como secret
   `DEPLOY_KNOWN_HOSTS`. Sem isso o workflow aceitaria qualquer servidor.
4. `/opt/leitorxml/deploy.sh` com dono root e sem permissão de escrita para
   `deploy`, para a chave não conseguir trocar o próprio script.

### 3.9 O `deploy.sh`

Esboço no Apêndice B. A ordem existe para a stack antiga continuar atendendo
enquanto a nova é preparada: um `up -d` com tudo de uma vez derrubaria a API e o
Caddy, esperaria o worker drenar (até 330 s) e o `migrate`, e só então subiria a
API nova, e se o `migrate` falhasse a stack antiga já teria sido removida.
Sequência:

1. Ler o SHA de `$SSH_ORIGINAL_COMMAND` e recusar qualquer coisa que não seja
   `^[0-9a-f]{40}$`.
2. Pegar um lock (`flock`) para não haver dois deploys simultâneos na VM.
3. Atualizar o checkout esparso do compose para aquele SHA.
4. `docker compose pull api caddy` com a tag nova (falhou, aborta sem tocar no
   que está rodando).
5. Garantir `db` e `redis` de pé (`up -d --no-deps db redis`, que não faz nada
   quando já estão rodando e cobre o primeiro deploy).
6. Backup pré-deploy: `mysqldump --single-transaction` para
   `/opt/leitorxml/backups/` (rápido e local), mantendo os 3 últimos.
7. `IMAGE_TAG=<novo> docker compose run --rm migrate`. Se falhar, o script
   registra no log e sai com erro **sem ter tocado no que roda** (o backup do
   passo 6 já existe).
8. `up -d --no-deps api caddy` com a tag nova.
9. Health check: aguardar até 90 s por `curl --resolve` direto no Caddy local
   devolvendo a versão nova em `/api/health`.
10. `up -d --no-deps worker`. O worker antigo recebe o `SIGTERM` e drena a
    tarefa corrente (até 330 s, ver 2.1) enquanto a API nova já atende.
11. Sucesso: mover `tag_atual` para `tag_anterior`, gravar a nova, e rodar
    `docker image prune` mantendo as imagens das 3 últimas tags.
12. Falha nos passos 8 a 10: `IMAGE_TAG=<anterior> docker compose up -d --no-deps
    api worker caddy` (sem `migrate`, ver passo 2.2), conferir o health de novo
    e sair com erro para o Actions marcar o deploy como falho.
13. Registrar tudo em `/var/log/leitorxml-deploy.log` (SHA, horário,
    resultado). **Nunca** imprimir o conteúdo do `.env.prod`.

Entre os passos 8 e 10 a API nova roda com o worker antigo, e o schema já é o
novo desde o passo 7. Isso só é seguro porque toda migration é retrocompatível
com o código anterior (Fase 7).

### 3.10 Credencial do GHCR na VM

- As imagens são privadas. Criar um token **somente leitura** (PAT classic com
  só `read:packages`, conferir se o fine-grained já suporta pacotes) numa conta
  que tenha acesso ao pacote.
- `docker login ghcr.io` como usuário `deploy`. A credencial fica em
  `/home/deploy/.docker/config.json`. Registrar a data de expiração do token no
  calendário.

### 3.11 Backup

O que entra:

- **Dump do MySQL** (`mysqldump --single-transaction --routines --triggers`
  via `docker compose exec -T db`), enviado ao restic por `--stdin`.
- **Volume `nfe_uploads`** (os XMLs originais, que são a prova). Fica em
  `/var/lib/docker/volumes/leitodexml-prod_nfe_uploads/_data`, por isso o
  backup roda como root.
- `.env.prod` **não** entra no restic (está no gerenciador de senhas).
- Redis não entra (só fila, resultado de tarefa e travas, tudo recriável).

Como:

1. Instalar `restic`, inicializar o repositório no bucket (R2, B2 ou Magalu).
   **A senha do restic vai para o gerenciador de senhas no mesmo dia**: sem
   ela, o backup é ilegível.
2. Script `/opt/leitorxml/backup.sh` (root) e um *systemd timer* diário, de
   madrugada. Como o compose exige `IMAGE_TAG` em qualquer subcomando, o script
   precisa de `export IMAGE_TAG=$(cat /opt/leitorxml/estado/tag_atual)` e de
   `docker compose -p leitodexml-prod -f /opt/leitorxml/repo/docker-compose.prod.yml
   --env-file /opt/leitorxml/.env.prod exec -T db ...` (o `-p` é obrigatório,
   senão o compose procura o projeto pelo nome da pasta).
3. Retenção: `restic forget --keep-daily 7 --keep-weekly 4 --keep-monthly 12 --prune`.
4. `restic check` semanal.
5. Alerta de falha: o script faz um ping num monitor de *heartbeat* (o próprio
   Uptime Kuma tem esse tipo, ou healthchecks.io). Se o ping não chega, o
   monitor avisa. Backup que falha em silêncio é o pior cenário.

### 3.12 Monitoramento

- **Uptime Kuma em outra máquina** (uma VPS mínima de outro provedor, ou um
  serviço gerenciado como UptimeRobot ou Better Stack no plano gratuito).
  Monitores: `https://<dominio>/api/health` (com verificação de palavra-chave),
  validade do certificado TLS, heartbeat do backup.
- **Alerta de disco**: um cron simples na VM que avisa (ping de heartbeat com
  falha, ou e-mail) quando o uso passar de 80%.
- Notificação por e-mail e, se possível, Telegram ou WhatsApp, para o alerta
  chegar fora do horário.

---

## Fase 4. Configuração do GitHub

1. **Branch `prod`** criada a partir de `main` depois que a Fase 2 estiver
   mesclada.
2. **Rulesets `proteger-main` e `proteger-prod`** (Settings → Rules →
   Rulesets), um para cada branch, com:
   - bloquear deleção e *force push*;
   - exigir PR antes do merge, com 0 aprovações (só há um desenvolvedor);
   - exigir os status checks do `tests.yml`: `test`, `frontend` e
     `migrations`;
   - **sem** exigir histórico linear.

   O deploy continua conferindo a ref (`checar-ref`) e rodando os testes de
   novo antes de publicar.
3. **2FA** obrigatório na conta (e em qualquer conta com acesso futuro).
4. **Environment `production`** (Settings → Environments), com
   *Deployment branches* restrito à branch `prod`. O job `deploy` declara
   `environment: production`, então um disparo a partir de outra branch é
   recusado pelo GitHub antes de qualquer secret ser entregue. *Required
   reviewers* em repositório privado exige Enterprise, então o clique manual
   em *Run workflow* continua sendo a aprovação.
5. **Environment secrets** do `production` (Settings → Environments →
   production → Environment secrets):
   - `DEPLOY_HOST` (IP ou nome da VM)
   - `DEPLOY_USER` (`deploy`)
   - `DEPLOY_SSH_KEY` (chave privada exclusiva do passo 3.8)
   - `DEPLOY_KNOWN_HOSTS` (linha do `ssh-keyscan` conferida)

   Se esses quatro já existiam como secrets de repositório, apagá-los de lá
   depois de cadastrar no Environment.
   Os segredos de runtime (banco, Redis, IA, SMTP) **não** vão para o GitHub.
6. **Settings → Actions**: permissões padrão do `GITHUB_TOKEN` em *read*, e
   "Allow GitHub Actions to create and approve pull requests" desligado.
   Exigir aprovação para workflows de forks externos.
7. **Pacotes no GHCR**: depois do primeiro build, conferir que os dois pacotes
   estão **privados** e vinculados ao repositório (*Manage Actions access*).
8. **Deploy key** somente leitura do passo 3.6 cadastrada em
   *Settings → Deploy keys*. Se a política da conta ou da organização
   bloquear deploy keys, é preciso liberar a política ou usar o desenho
   alternativo sem git na VPS.
9. **Dependabot alerts** e **secret scanning** ligados.

---

## Fase 5. Staging e primeiro deploy

### 5.1 Ensaio local com as imagens reais

Antes de tocar na VM, rodar o compose de produção na máquina de dev com as
imagens publicadas pelo primeiro build no GHCR (o nome de projeto
`leitodexml-prod` e a sub-rede `172.28.60.0/24` já foram escolhidos para isso).
Com um `DOMINIO=localhost` o Caddy emite certificado local. Conferir:

- login, aprovação de cadastro (e-mail chegando pelo SMTP real),
  upload de um lote, normalização, Consulta, DANFE,
- **um lote real de 1.000 ou mais XMLs**, medindo tempo e pico de memória
  (`docker stats`), para confirmar o tamanho da VM,
- permissões do volume `nfe_uploads` com o usuário não-root do passo 2.3.

Se o escritório não aceitar dado real fora da VM, esse lote grande é feito na
própria VM de produção antes do go-live, e o banco é recriado depois.

### 5.2 Primeiro deploy (bootstrap manual)

1. Mesclar a Fase 2 em `main` e mesclar `main` em `prod`.
2. Em *Actions → deploy-prod → Run workflow*, escolher a branch `prod` e
   disparar. O pipeline testa e publica as imagens, depois faz o deploy.
3. O `deploy.sh` sobe `db` e `redis`, roda o `migrate` (que cria o schema numa
   base vazia) e depois sobe `api`, `caddy` e `worker`, nessa ordem.
4. Passos de primeira vez, via SSH com o usuário administrativo (não com a
   chave de deploy):

   ```bash
   export IMAGE_TAG=$(cat /opt/leitorxml/estado/tag_atual)
   DC="docker compose -p leitodexml-prod -f /opt/leitorxml/repo/docker-compose.prod.yml --env-file /opt/leitorxml/.env.prod"
   $DC exec db sh /scripts/criar_usuario_consulta.sh
   $DC exec api python -m app.scripts.criar_admin --superadmin --nome "..." --email ...
   ```

   O `-p` e o `IMAGE_TAG` são obrigatórios em qualquer subcomando (ver passo 0
   do Runbook).

   O `backfill_embeddings` não é necessário numa base nova (todo canônico novo
   já nasce com embedding).
5. Conferir: HTTPS válido, `/docs` respondendo 404 (`EXPOR_DOCS_API=false`),
   `nmap` de fora mostrando só 22, 80 e 443 abertas, login funcionando, cookie
   com `Secure` e `HttpOnly` no navegador.

### 5.3 Ensaios obrigatórios antes de liberar para o escritório

1. **Restauração completa do backup**: rodar o backup, subir uma stack limpa
   (outra máquina ou a mesma com outro nome de projeto), restaurar o dump e o
   volume `nfe_uploads`, abrir o sistema e baixar o DANFE de uma nota. Anotar o
   tempo total no runbook.
2. **Rollback**: fazer um deploy de uma mudança trivial, depois forçar uma
   falha de health (ex.: um commit com a API quebrando no startup, em branch
   descartável apontando para staging, ou simulando com uma tag inexistente) e
   confirmar que o `deploy.sh` volta para a tag anterior sozinho.
3. **Deploy com tarefa em andamento**: disparar uma normalização grande e
   fazer um deploy no meio. A expectativa correta, já que a normalização é uma
   tarefa só e não tem `acks_late`: se ela couber nos 330 s de graça, termina
   normalmente. Se não couber, é cortada, **não** é reentregue, os lotes já
   commitados ficam salvos e a trava fica presa até o TTL de 900 s (409 no
   disparo até lá). Conferir que (a) a API nova atende durante a espera, (b)
   depois do TTL, ou liberando a chave no Redis, um novo disparo retoma dos
   lotes salvos e (c) nenhuma sugestão fica duplicada. Medir quantos minutos a
   normalização típica leva, para decidir se `stop_grace_period` precisa
   subir.

---

## Fase 6. Runbook de uma página

Escrever em [`runbook-de-producao.md`](runbook-de-producao.md), com comandos prontos para
copiar:

- Como acessar a VM (usuário administrativo, nunca a chave de deploy).
- Como ver logs (`docker compose logs -f api worker`).
- Como fazer rollback manual para uma tag específica.
- Como restaurar o backup (passo a passo do ensaio 5.3.1, com o tempo medido).
- Como rodar uma migration manualmente e como fazer `alembic downgrade` se
  necessário.
- Como trocar um segredo (ex.: chave de IA vazada): editar `.env.prod`,
  `docker compose up -d` dos serviços afetados.
- Como renovar o token do GHCR.
- Quem acionar e onde estão as credenciais (o gerenciador de senhas).

---

## Fase 7. Rotina de deploy e regras permanentes

### Fluxo de cada entrega

1. Branch de feature → PR para `main` → testes verdes → merge.
2. Quando quiser publicar: PR de `main` para `prod`, com os testes verdes
   exigidos pelo ruleset `proteger-prod`, e merge.
3. Em *Actions → deploy-prod → Run workflow*, escolher a branch `prod` e
   disparar. O pipeline testa, gera as imagens e faz o deploy.
4. Disparar **fora do horário comercial e longe de véspera de prazo
   processual**.
5. Conferir o *job summary* e o sistema no navegador.

### Política de migrations (também no README.md do projeto)

- Toda migration precisa ser **retrocompatível com o código anterior**, porque o
  rollback troca a imagem mas não desfaz o schema.
- Remover ou renomear coluna sempre em **dois deploys**: no primeiro, o código
  deixa de usar a coluna, e no segundo, a migration a remove.
- Coluna nova entra `nullable` ou com `server_default`.
- Mudança de enum do MySQL (frequente neste projeto: `StatusProcessamento`,
  `RoleUsuario`) só **adiciona** valor, nunca remove no mesmo deploy.
- Deploy com migration sempre tem backup imediatamente antes (o `deploy.sh` já
  faz).
- Retrocompatível não quer dizer sem ressalva. Com a migration `a6d1c8e4f2b9`
  aplicada, a imagem antiga ainda funciona, mas `excluir_caso` falha com
  `IntegrityError` num caso que tenha regras de conversão (sem perda de dado,
  ver o runbook, seção 5).

### Manutenção periódica

| Frequência | Tarefa |
|---|---|
| Semanal | Revisar PRs do Dependabot. Conferir `restic check` |
| Mensal | `apt upgrade` com reboot planejado. Conferir uso de disco e tamanho do banco |
| Trimestral | **Ensaio de restauração completa.** Revisar o runbook. Rotacionar a chave SSH de deploy |
| Ao expirar | Token do GHCR, chaves de IA (se tiverem validade) |

---

## Fase 8. Depois do go-live (ordem sugerida)

1. **Tailscale no lugar de SSH aberto.** Com `tailscale/github-action` (OAuth
   client, nó efêmero com tag), o runner entra na rede privada e a porta 22 é
   fechada no security group. Fazer no primeiro mês: elimina a classe inteira
   de ataque a SSH exposto.
2. **Sentry** no backend, no worker e no React. Mudança de código pequena, mas
   com cuidado de dado sigiloso: `send_default_pii=False` e um `before_send`
   que remova corpo de requisição, descrição de produto e pergunta da
   Consulta.
3. **Versão da aplicação no log de auditoria.** Coluna `versao_app` em
   `logs_auditoria` (migration aditiva) preenchida com `APP_VERSION`, e o
   mesmo valor nas sugestões de normalização. Responde "qual código gerou este
   resultado", o que importa para uso como prova.
4. **MySQL 8.4 LTS**: ensaiar em staging com um dump real, depois migrar a
   produção numa janela, com backup e plano de volta.
5. **Lockfile com hashes** no Python (passo 2.4, parte desejável).
6. **Assinatura e bloqueio** (Asaas, webhook idempotente, reconciliação diária,
   Beat, middleware 402, exportação sempre liberada), conforme §6 de *Deploy e
   Operação*. Só faz sentido quando o contrato estiver assinado com as
   cláusulas de bloqueio e retenção.
7. **Flower** atrás de autenticação, se a fila começar a ser gargalo.

---

## Checklist de go-live

**Fora do código**
- [ ] Chaves de IA de produção, tier pago, com limite de gasto
- [ ] Exigência (ou não) de dado em território nacional registrada por escrito
- [ ] Domínio e DNS apontando para a VM
- [ ] SMTP transacional com SPF, DKIM e DMARC
- [ ] Bucket de backup criado, senha do restic no gerenciador
- [ ] Segredos de produção gerados de novo, fora do OneDrive
- [x] Plano do GitHub conferido (Pro: Environment `production` restrito a `prod`, rulesets)

**Código (Fase 2)**
- [x] Compose de produção com `image:` e `IMAGE_TAG`, sem `latest`
- [x] MySQL e Redis com tag exata, a mesma no CI
- [x] `stop_grace_period` e `--concurrency` no worker
- [x] Dockerfile multi-stage, não-root, base por digest, `APP_VERSION`
- [x] `requirements-dev.txt` separado
- [x] `.dockerignore` revisado
- [x] `GET /api/health` com versão
- [x] `tests.yml` com `workflow_call`, actions por SHA, job de migrations em MySQL
- [x] `deploy-prod.yml` manual, com trava de ref, concurrency, permissões mínimas e Trivy
- [x] `environment: production` no job `deploy` e registry montado do dono do repositório
- [x] Imagens em `ghcr.io/andrevinnismacambira/...` e label `org.opencontainers.image.source` nos Dockerfiles
- [x] `dependabot.yml`

**GitHub (Fase 4)**
- [ ] Branch `prod` criada a partir de `main`
- [ ] Rulesets `proteger-main` e `proteger-prod` com os checks `test`, `frontend` e `migrations`
- [ ] Environment `production` restrito à branch `prod`
- [ ] Os 4 secrets de deploy como Environment secrets (e removidos do nível de repositório)
- [ ] Permissões do `GITHUB_TOKEN` em *read*, aprovação para workflows de forks
- [ ] Pacotes do GHCR privados e vinculados ao repositório
- [ ] Deploy key somente leitura cadastrada
- [ ] Dependabot alerts e secret scanning ligados

**Infra**
- [ ] VM com SSH só por chave, fail2ban, `ufw` e security group (22/80/443)
- [ ] Usuário `deploy` com chave restrita a `deploy.sh`, `known_hosts` fixado
- [ ] `deploy.sh` com backup pré-deploy, health check e rollback sem `migrate`
- [ ] Backup diário (MySQL + `nfe_uploads`) com retenção e heartbeat
- [ ] Uptime Kuma externo em `/api/health` e no certificado
- [ ] Alerta de disco

**Ensaios**
- [ ] Lote real de 1.000+ XMLs medido
- [ ] Restauração completa testada e cronometrada
- [ ] Rollback automático testado
- [ ] Deploy com normalização em andamento testado
- [ ] Runbook escrito

---

## Apêndice A — O `deploy-prod.yml`

O workflow real está em `.github/workflows/deploy-prod.yml`, com as actions
fixadas por SHA. Resumo da estrutura:

```
on: workflow_dispatch            # só manual, rodar com "Use workflow from: prod"
concurrency: deploy-prod         # cancel-in-progress: false
permissions: contents: read

checar-ref   falha com ::error:: se github.ref != refs/heads/prod
testes       needs checar-ref   uses: ./.github/workflows/tests.yml
build        needs testes       packages: write, timeout-minutes: 30, sem environment
               REGISTRY = ghcr.io/<github.repository_owner em minúsculas>
               buildx + login no GHCR com GITHUB_TOKEN
               build (load, sem push) + Trivy CRITICAL, backend e depois caddy
               docker push das duas imagens, tag = github.sha
deploy       needs build        timeout-minutes: 30, environment: production
               secrets de deploy são Environment secrets do production
               ssh -i ... -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes
                   -o BatchMode=yes -o ConnectTimeout=15
                   -o ServerAliveInterval=30 -o ServerAliveCountMax=10
                   "$DEPLOY_USER@$DEPLOY_HOST" "$SHA"
               resumo no GITHUB_STEP_SUMMARY (if: always) e remoção da chave
```

Os secrets entram no script por `env:`, nunca por `${{ }}` dentro do shell.

## Apêndice B — Esboço do `/opt/leitorxml/deploy.sh`

Ilustrativo. Revisar com calma antes de usar, é o script mais sensível do
sistema.

```bash
#!/usr/bin/env bash
set -euo pipefail

# Se a sessão SSH cair no meio (rede, timeout do Actions), o deploy.sh precisa
# terminar mesmo assim, inclusive o rollback: um deploy cortado entre a
# migration e a troca do worker deixaria a stack em estado misto. Por isso
# HUP e PIPE são ignorados, e toda a saída dos comandos vai para o arquivo de
# log. O stderr original (fd 3) só recebe as linhas do `log`, e uma falha ao
# escrever nele nunca derruba o script.
trap '' HUP PIPE

BASE=/opt/leitorxml
DC=(docker compose -p leitodexml-prod -f "$BASE/repo/docker-compose.prod.yml" --env-file "$BASE/.env.prod")
LOG=/var/log/leitorxml-deploy.log
SHA="${SSH_ORIGINAL_COMMAND:-}"

exec 3>&2
exec >>"$LOG" 2>&1

log() {
  local linha
  linha="$(date -Is) $*"
  echo "$linha"
  echo "$linha" >&3 || true
}

[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || { log "SHA inválido recusado"; exit 2; }

exec 9>"$BASE/estado/.lock"
flock -n 9 || { log "outro deploy em andamento"; exit 3; }

ANTERIOR="$(cat "$BASE/estado/tag_atual" 2>/dev/null || true)"
DOMINIO="$(grep -E '^DOMINIO=' "$BASE/.env.prod" | cut -d= -f2-)"

log "deploy $SHA (anterior: ${ANTERIOR:-nenhum})"

# O script não define o remote: usa o `origin` do clone inicial, que precisa
# ser git@github.com:AndreVinnisMacambira/Leitor-de-XML.git (URL SSH, a que a
# deploy key autentica). Ver passo 3.6.
git -C "$BASE/repo" fetch --quiet origin "$SHA"
git -C "$BASE/repo" checkout --quiet "$SHA" -- docker-compose.prod.yml docker/mysql

export IMAGE_TAG="$SHA"
"${DC[@]}" pull api caddy

# db e redis de pé (no-op quando já rodam; no primeiro deploy é aqui que sobem).
"${DC[@]}" up -d --no-deps db redis

if [[ -n "$ANTERIOR" ]]; then
  # Backup local rápido antes de qualquer migration (o diário vai para o restic).
  # Roda com a stack antiga, que ainda não foi tocada.
  "${DC[@]}" exec -T db sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqldump -uroot --single-transaction --routines --triggers "$MYSQL_DATABASE"' \
    | gzip > "$BASE/backups/pre-deploy-$(date +%Y%m%d-%H%M%S)-$SHA.sql.gz"
  ls -1t "$BASE"/backups/pre-deploy-*.sql.gz | tail -n +4 | xargs -r rm --
fi

# Consulta o Caddy local, sem depender de DNS nem de hairpin NAT: --resolve
# fixa o domínio em 127.0.0.1 e o TLS continua validando o certificado pelo
# nome (SNI).
saudavel() {
  for _ in $(seq 1 18); do
    if curl -fsS --max-time 5 --resolve "$DOMINIO:443:127.0.0.1" "https://$DOMINIO/api/health" | grep -q "$1"; then return 0; fi
    sleep 5
  done
  return 1
}

# 1. Migration ANTES de tocar em api/caddy/worker. `run` (sem --no-deps) espera
#    o db ficar healthy pelo depends_on. Falhou: nada do que roda foi alterado.
if ! "${DC[@]}" run --rm migrate; then
  log "migrate falhou para $SHA, nada foi alterado no que roda (backup pré-deploy em $BASE/backups)"
  exit 1
fi

# 2. API e Caddy novos, 3. health check, 4. worker por último: o worker antigo
#    drena a tarefa corrente (até 330 s) enquanto a API nova já atende.
if "${DC[@]}" up -d --no-deps api caddy \
   && saudavel "$SHA" \
   && "${DC[@]}" up -d --no-deps worker; then
  [[ -n "$ANTERIOR" ]] && echo "$ANTERIOR" > "$BASE/estado/tag_anterior"
  echo "$SHA" > "$BASE/estado/tag_atual"
  # remove imagens sem uso, mas as 3 últimas tags continuam referenciadas
  # por estado/ e podem ser puxadas de novo do GHCR se preciso
  docker image prune -af --filter "until=168h" >/dev/null
  log "deploy $SHA ok"
  exit 0
fi

log "deploy falhou para $SHA, voltando para ${ANTERIOR:-nenhuma tag}"
[[ -n "$ANTERIOR" ]] || exit 1
export IMAGE_TAG="$ANTERIOR"
git -C "$BASE/repo" checkout --quiet "$ANTERIOR" -- docker-compose.prod.yml docker/mysql
# --no-deps: não roda o migrate da imagem antiga, que não conhece a revisão nova
"${DC[@]}" up -d --no-deps api worker caddy
saudavel "$ANTERIOR" && log "rollback para $ANTERIOR ok" || log "ROLLBACK FALHOU, intervenção manual"
exit 1
```

Observações sobre o esboço:

- O usuário `deploy` precisa de permissão de escrita em `estado/`, `backups/`
  e no log, e de leitura no `.env.prod` (grupo `deploy`, modo 640).
- O `git fetch` usa a deploy key somente leitura, configurada em
  `/home/deploy/.ssh/config` para o host `github.com`.
- O `docker image prune` com `until=168h` é uma aproximação. Se o disco
  apertar, trocar por uma limpeza que preserve explicitamente as tags de
  `tag_atual` e `tag_anterior`.
- No primeiro deploy (`ANTERIOR` vazio) não há backup nem rollback, o que é
  correto, porque a base está vazia.
- Falhou o `migrate`: o script sai com erro sem rollback, porque nada foi
  trocado. Uma migration que falha no meio pode ter aplicado parte do DDL (o
  MySQL não tem DDL transacional), então conferir `alembic current` e, se
  preciso, restaurar o backup pré-deploy antes de tentar de novo.
- Durante a espera do `up -d --no-deps worker` (até 330 s) o script segue
  rodando, e é por isso que o `timeout-minutes: 30` do job e o
  `ServerAliveInterval` do `ssh` são folgados.

---

*Ver também: [Deploy e Operação](deploy-e-operacao.md) · [Segurança](../seguranca/seguranca.md) · [Arquitetura](../arquitetura/arquitetura.md)*
