# 📟 Runbook de Produção

> Comandos prontos para copiar. O contexto e as decisões estão no
> [Plano de Deploy](plano-de-deploy.md). Tudo que está entre `<...>` é um
> placeholder a preencher. Tempos de restauração e itens que dependem da
> infraestrutura ainda não foram medidos: ficam marcados como **a medir na Fase
> 5**.

## 0. Preparar o terminal (sempre, a cada sessão)

O compose de produção interpola `${IMAGE_TAG:?}` nas imagens, e isso é avaliado
em **qualquer** subcomando, inclusive `ps`, `logs` e `exec`. Sem a variável o
comando falha. Sem o `-p leitodexml-prod`, o compose procura o projeto pelo nome
da pasta e não enxerga a stack. Por isso, ao entrar na VM:

```bash
export IMAGE_TAG=$(cat /opt/leitorxml/estado/tag_atual)
DC="docker compose -p leitodexml-prod -f /opt/leitorxml/repo/docker-compose.prod.yml --env-file /opt/leitorxml/.env.prod"
```

Daí em diante, `$DC` (sem aspas) substitui o comando longo nesta página. Num
rollback ou numa migration com outra imagem, prefixar a tag só naquele comando
(`IMAGE_TAG=<sha> $DC ...`).

## 1. Acessar a VM

- Entrar com o **usuário administrativo pessoal**, nunca com a chave de deploy:
  `ssh <usuario-admin>@<ip-ou-dominio-da-vm>`.
- A chave de deploy só executa o `deploy.sh` e não abre shell.
- Credenciais e chaves: gerenciador de senhas (`<nome do cofre>`).

## 2. Ver logs e estado

```bash
$DC ps
$DC logs -f --tail=200 api worker
$DC logs --tail=200 caddy
```

Versão em produção: `curl -s https://<dominio>/api/health` (campo `versao`, que
é o SHA do commit). Histórico de deploys: `/var/log/leitorxml-deploy.log`. SHA
atual e anterior: `/opt/leitorxml/estado/tag_atual` e `tag_anterior`.

## 3. Deploy pelo botão

1. Garantir que `main` está mesclada em `prod`.
2. No GitHub: *Actions → deploy-prod → Run workflow*, em *Use workflow from*
   escolher a branch **`prod`**, e confirmar. Outra branch faz o job
   `checar-ref` falhar de propósito.
3. Acompanhar o run. No fim, o *job summary* mostra SHA, quem disparou, horário
   e resultado.
4. Conferir `https://<dominio>/api/health` e abrir o sistema no navegador.

Disparar fora do horário comercial e longe de véspera de prazo processual.

## 4. Rollback manual para uma tag

O `deploy.sh` já volta sozinho para a tag anterior quando o health check falha.
Para voltar à mão, escolher um SHA que já esteve em produção (ver
`/var/log/leitorxml-deploy.log`):

```bash
cd /opt/leitorxml/repo
git checkout <sha-anterior> -- docker-compose.prod.yml docker/mysql
IMAGE_TAG=<sha-anterior> $DC pull api worker caddy
IMAGE_TAG=<sha-anterior> $DC up -d --no-deps api worker caddy
curl -s https://<dominio>/api/health
```

O `--no-deps` pula o `migrate` de propósito. A imagem antiga não conhece a
revisão do Alembic aplicada pela nova, e o `alembic upgrade head` dela falharia
com *Can't locate revision*. Isso só funciona porque toda migration é
retrocompatível com o código anterior. Depois do rollback, ajustar
`estado/tag_atual` para o SHA que ficou no ar e refazer o `export IMAGE_TAG`
do passo 0. **Nunca usar `latest`.**

## 5. Migration manual e downgrade

Migrations rodam sozinhas no `up` (serviço `migrate`). Para rodar ou inspecionar
à mão, com a imagem que está no ar:

```bash
$DC run --rm --no-deps migrate alembic current
$DC run --rm --no-deps migrate alembic upgrade head
```

Downgrade é exceção. **Fazer backup antes** (seção 7) e usar a imagem que
contém a migration a desfazer, porque é ela que tem o arquivo da revisão.
Depois de um rollback, o `tag_atual` aponta para a imagem antiga, que não
conhece essa revisão, então o `IMAGE_TAG` do passo 0 **não** serve aqui: passar
o SHA explícito da imagem que contém a migration.

```bash
IMAGE_TAG=<sha-que-contém-a-migration> $DC run --rm --no-deps migrate alembic downgrade -1
```

Depois do downgrade, subir o código compatível com o schema resultante (seção
4). O CI testa `upgrade`, `downgrade -1` e `upgrade` em MySQL real, mas um
downgrade que remove coluna ou valor de enum perde dado: só com backup.

### GRANT do usuário de consulta após migration que cria tabela

O script `criar_usuario_consulta.sh` **não** roda sozinho: nem no `up`, nem na
criação do volume do MySQL (não está em `docker-entrypoint-initdb.d`). Ele é
manual, idempotente e dá `SELECT` só nas tabelas da whitelist do NL→SQL. Quando
um release cria uma tabela que a consulta passa a ler (caso de
`contagem_itens`, Fase 7 da auditoria de contagem), o usuário `nfe_consulta` de
um ambiente já existente **não** ganha o GRANT sozinho, e toda consulta que
cita a tabela nova falha com HTTP 502. Depois do deploy (a migration já criou a
tabela), rodar uma vez:

```bash
$DC exec db sh /scripts/criar_usuario_consulta.sh
```

O script refaz o usuário inteiro (revoga tudo e concede de novo) e não derruba
a API. Conferir com
`$DC exec db sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -uroot -e "SHOW GRANTS FOR \"nfe_consulta\"@\"%\""'`:
precisa listar `notas`, `itens_nota`, `produtos_canonicos` e `contagem_itens`.

### Primeiro deploy da auditoria de contagem (migration `b5c2d8e1f3a7`)

A migration só cria as colunas. As notas já importadas continuam sem tpNF, finNFe, refNFe, GTIN e qTrib até o XML guardado ser relido, e a contagem delas fica com o alerta "derivados do CFOP". Depois do deploy, rodar uma vez, nesta ordem:

```bash
# 1. GRANT da tabela nova (subseção acima)
$DC exec db sh /scripts/criar_usuario_consulta.sh
# 2. Reler os XML guardados e enfileirar o recálculo de cada caso tocado
#    (desde a migration d9a4e2b7c1f6 isso roda sozinho após o deploy, ver abaixo;
#    o comando manual segue valendo como alternativa)
$DC exec api python -m app.scripts.reprocessar_campos_auditoria
# 3. Marca dos produtos normalizados antigos, a partir do nome (primeiro só listar)
$DC exec api python -m app.scripts.preencher_marca_canonicos
$DC exec api python -m app.scripts.preencher_marca_canonicos --aplicar
# 4. Por caso: listar canônicos que diferem só pelo tamanho (não funde nada)
$DC exec api python -m app.scripts.propor_fusao_canonicos --cliente-caso-id <id>
```

O passo 2 lista as notas cujo XML não está mais no volume `nfe_uploads`, e essas ficam com os campos novos vazios. As fusões do passo 4 são feitas por uma pessoa, pela tela de produtos.

### Retorno da auditoria da contagem (migration `c7e3a9d1f5b2`)

A migration `c7e3a9d1f5b2` acrescenta `papel`, `motivo_codigo` e `fator` em `contagem_itens` e `chave_documento` em `eventos_nfe`. Todas as colunas aceitam nulo, então o rollback de imagem continua seguro. Não cria tabela, e por isso não exige novo GRANT do usuário de consulta.

O deploy pelo botão já aplica a migration, porque o `deploy.sh` roda o serviço `migrate` (`alembic upgrade head`) com a tag nova antes de subir a API, e aborta sem tocar no que está no ar se ele falhar. Depois do deploy, conferir que a revisão aplicada é a nova:

```bash
$DC run --rm --no-deps migrate alembic current   # deve listar c7e3a9d1f5b2 (head)
```

Só se a migration não tiver rodado (por exemplo, subida manual sem o `migrate`), aplicar à mão com `$DC run --rm --no-deps migrate alembic upgrade head`.

Em seguida, **conferir que o reprocessamento rodou. Este passo é obrigatório**, porque é ele que preenche `chave_documento` dos eventos de transporte e entrega já gravados (sem a chave, o pareamento entre evidência e anulação cai na contagem do par) e que aplica os cancelamentos 110112 que estavam apenas armazenados. Ele também enfileira o recálculo de cada caso tocado.

Desde a migration `d9a4e2b7c1f6`, o worker aplica sozinho, ao subir, cada reprocessamento novo declarado em `app/reprocessamento/registro.py`. Não é preciso entrar na VM. Em Logs de Auditoria, conferir a dupla `reprocessamento_iniciado` e `reprocessamento_concluido` (ou `reprocessamento_falhou`, com o erro), disparada por "Sistema (deploy)". Em "Ver detalhes" do log aparecem o escopo, a duração e o resumo das contagens. Se o worker morreu no meio, a execução presa vira `falhou` ("interrompido: worker reiniciou") assim que a trava expirar (até 30 min), no boot seguinte ou ao abrir o modal, e uma mensagem perdida na fila vira `falhou` ("mensagem perdida na fila") após 15 min. Se o reprocessamento falhou, o worker tenta de novo no próximo boot, e o superadministrador também pode usar o botão "Repetir reprocessamento" nesse modal.

Como alternativa (por exemplo, para rodar fora do registro ou com o worker parado), o comando manual continua valendo:

```bash
$DC exec api python -m app.scripts.reprocessar_campos_auditoria
```

A saída do comando informa quantos eventos de transporte ou entrega tiveram a chave do documento preenchida, quantas notas foram canceladas por 110112 já gravado e quais casos tiveram o recálculo enfileirado. O script é idempotente e aceita rodar de novo. Caso algum caso não seja recalculado (o script foi chamado com `--sem-recalcular`), usar o botão "Recalcular" da página Auditoria de contagem.

Até o reprocessamento e o recálculo, as linhas de `contagem_itens` ficam sem `papel`, `motivo_codigo` e `fator`, e o quadro "Itens fora da conta por motivo" mostra esses itens como "Sem código do motivo".

### Filtro por nome antes da normalização (migration `f3c9a7e1b5d2`)

A migration só cria a tabela `aprovacoes_filtro_normalizacao`, então o rollback de imagem continua seguro. A tabela não está na whitelist do NL→SQL e por isso não exige novo GRANT do usuário de consulta. O downgrade apaga a tabela inteira, com as aprovações gravadas: só com backup. A imagem passa a depender de `rapidfuzz` (já no `requirements.txt`).

A variável `NORMALIZACAO_FILTRO_LIMIAR` é opcional (padrão `0.65`). Para mudar o limite, acrescentar no `.env.prod` e recriar `api` e `worker`. Um valor fora de 0 (exclusivo) a 1 impede a subida. API e worker sobem da mesma imagem no `deploy.sh`, mas se por algum motivo um worker antigo receber um disparo com nomes, essa execução falha sem chamar a IA, e um disparo sem nomes funciona normalmente.

Depois do deploy, conferir com `$DC run --rm --no-deps migrate alembic current` que a revisão é `f3c9a7e1b5d2 (head)` e, em Logs de Auditoria, que uma normalização com nomes gera o log "normalizacao_filtro" com a lista de aprovados.

### Normalização de quantidade por regras (migration `a6d1c8e4f2b9`)

A migration cria a tabela `regras_conversao`, acrescenta `produtos_canonicos.unidade_contagem` com `server_default 'KG'` e nove colunas nullable em `contagem_itens`. Nada que a imagem anterior leia deixa de existir, então o rollback de imagem continua seguro, com uma ressalva descrita adiante. Depois do deploy, conferir com `$DC run --rm --no-deps migrate alembic current` que a revisão é `a6d1c8e4f2b9 (head)`.

**GRANT do usuário de consulta.** Nenhum comando novo. A migration cria uma tabela, mas `regras_conversao` não está na whitelist do NL→SQL, e as colunas novas ficam em tabelas já liberadas (`produtos_canonicos` e `contagem_itens`), cobertas pelo `SELECT` de tabela que o usuário de consulta já tem.

**Recálculo automático.** O registro de reprocessamento ganhou a entrada `recontagem_normalizacao_quantidade_2026_11`. Ao subir, o worker a executa sozinho: ela não relê XML, só enfileira o recálculo da contagem de todos os casos (`recalcular_contagem_caso`), para que os códigos novos da fila apareçam (`quantidade_com_sugestao`, `quantidade_sem_sugestao` e os demais). Se algum caso não puder ser enfileirado, a execução termina como `falhou`, com a lista dos casos, e o worker tenta de novo no próximo boot. Em Logs de Auditoria, conferir a dupla `reprocessamento_iniciado` e `reprocessamento_concluido` (disparada por "Sistema (deploy)"), cujo resumo traz `casos_recalculados`. Enquanto o recálculo não termina, a contagem de cada caso mostra os motivos antigos. Itens que antes saíam como `unidade_sem_conversao`, `utrib_suspeita` ou `embalagem_com_contador` passam a aparecer na fila de normalização de quantidade, e os totais por produto ganham o selo "parcial" até as regras serem criadas.

**Aviso de rollback.** Com a imagem antiga no ar e a migration já aplicada, `excluir_caso` falha com `IntegrityError` num caso que tenha regras de conversão, porque a imagem antiga não conhece a tabela `regras_conversao` e não a esvazia antes de apagar o caso. Nenhum dado se perde, pois a exclusão é revertida, e o caso só pode ser excluído depois de voltar à imagem nova. O downgrade da migration apaga a tabela inteira, com as regras gravadas, e por isso só vale com backup.

#### Pacote de conferência

Para gerar os arquivos da conferência com uma contagem de fora, depois do recálculo do caso:

```bash
$DC exec api python -m app.scripts.pacote_conferencia \
    --cliente-caso-id <id> --produtos <id1,id2,id3> \
    --inicio 2021-01-01 --fim 2021-12-31 --saida /tmp/pacote
$DC cp api:/tmp/pacote ./pacote
```

O script só lê. Grava `itens_produtos.csv`, `itens_periodo.csv`, `resumo_produto_ano.csv` e `itens_fora_por_motivo.csv` e imprime o número de linhas de cada um. O período usa a data de emissão, com o fim inclusivo, e os ids dos produtos vêm da tela de produtos. Para comparar com uma planilha externa por item, usar `conferir_contagem` com `--cliente-caso-id`, `--esperado` e `--saida`.

#### Duração do recálculo

Cada recálculo grava no log do worker uma linha por rodada (`Contagem: caso <id> recalculado em <s>s (<n> itens, rodada <k>)`) e uma linha final (`Contagem: caso <id> concluído em <s>s ...`). O resultado da tarefa traz também `duracao_segundos`. Para ver:

```bash
$DC logs --tail=500 worker | grep "Contagem: caso"
```
## 6. Trocar um segredo

Exemplo: chave de IA vazada.

1. Revogar a chave no painel do provedor e gerar outra (com limite de gasto).
2. Editar `/opt/leitorxml/.env.prod` (`ANTHROPIC_API_KEY` ou
   `GEMINI_API_KEY`) e atualizar o gerenciador de senhas.
3. Recriar os serviços que leem a variável:

```bash
$DC up -d --no-deps api worker
```

Trocar `SECRET_KEY` derruba as sessões abertas e invalida links de aprovação
pendentes. Trocar senha de MySQL ou Redis exige alterar também o banco (o
MySQL ignora `MYSQL_*_PASSWORD` quando o volume já existe) e recriar todos os
serviços que usam a senha. Nunca imprimir o conteúdo do `.env.prod` em log.

## 7. Backup e restauração

Backup diário (restic, MySQL + volume `nfe_uploads`) e dump pré-deploy em
`/opt/leitorxml/backups/`. Dump manual imediato:

```bash
$DC exec -T db sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysqldump -uroot --single-transaction --routines --triggers "$MYSQL_DATABASE"' | gzip > /opt/leitorxml/backups/manual-$(date +%Y%m%d-%H%M%S).sql.gz
```

Restauração completa (passo a passo a fechar no ensaio da Fase 5.3.1):

1. Subir stack limpa (outra máquina, ou a mesma com outro nome de projeto).
2. `restic restore <snapshot> --target <destino>` do dump e do volume
   `nfe_uploads`. Repositório: `<bucket>`, senha do restic no gerenciador.
3. Carregar o dump no MySQL e copiar os XMLs para o volume `nfe_uploads`.
4. Subir a stack, abrir o sistema e baixar o DANFE de uma nota.

Tempo total de restauração: **a medir na Fase 5**.

## 8. Renovar o token do GHCR na VM

O token somente leitura (`read:packages`) usado pelo usuário `deploy` expira em
`<data de expiração>` (registrar no calendário).

1. Gerar o novo token no GitHub, na conta `<conta com acesso ao pacote>`.
2. Na VM, como `deploy`: `docker login ghcr.io -u <usuario-github>` e colar o
   token no prompt (não passar o token na linha de comando).
3. Testar: `docker pull ghcr.io/andrevinnismacambira/leitor-de-xml-backend:<sha-em-uso>`.
4. Revogar o token antigo e guardar o novo no gerenciador de senhas.

Token vencido faz o `pull` do `deploy.sh` falhar antes de tocar no que está
rodando: o deploy aborta sem derrubar produção.

## 9. Primeira vez (bootstrap)

Só no primeiro deploy, como usuário administrativo. Antes de tudo, depois do
clone do checkout esparso e **como root**, criar o symlink do `.env.prod`, uma
única vez. O `env_file: .env.prod` do compose é relativo ao arquivo do compose
(`/opt/leitorxml/repo/.env.prod`), e o arquivo de verdade fica fora do
checkout, em `/opt/leitorxml/.env.prod` (modo 640, dono `root`, grupo `deploy`):

```bash
ln -s ../.env.prod /opt/leitorxml/repo/.env.prod
```

Depois do primeiro deploy pelo botão (que grava `estado/tag_atual`), fazer o
passo 0 e rodar:

```bash
$DC exec db sh /scripts/criar_usuario_consulta.sh
$DC exec api python -m app.scripts.criar_admin --superadmin --nome "<nome>" --email <email>
```

Volume `nfe_uploads` que já existia com dono root (ex.: staging): corrigir uma
vez com
`$DC run --rm --no-deps --user root api chown -R 10001:10001 /tmp/nfe_uploads`.

## 10. Quem acionar

| Situação | Contato |
|---|---|
| Sistema fora do ar, deploy, infraestrutura | `<responsável técnico>` |
| Dados do escritório, uso do sistema | `<contato no escritório>` |
| Provedor de nuvem (VM, rede) | `<canal de suporte do Magalu Cloud>` |
| Chaves de IA, SMTP, domínio | Painel de cada provedor, credenciais no `<gerenciador de senhas>` |
