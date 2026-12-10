# R0: contratos

Atualizado em 10/12/2026. Responsável: André. Revisada por todos antes de entrar em
`feat/agente-normalizacao`. A fonte de verdade sobre o comportamento é o [`escopo.md`](../escopo.md), e este
plano fixa os nomes, os tipos e as assinaturas que as quatro frentes compartilham.

A R0 não implementa o agente. A única parte que já funciona é o registro do ciclo (seção 4.6). Ao final dela, o sistema com `AGENTE_MODO=desligado` se comporta como hoje.

## 0. Antes do primeiro `docker compose up`

Já feito, antes da R0: o `Projeto/docker-compose.yml` usa `name: fiscalis-agente` e a sub-rede
`172.28.70.0/24`. O clone tem volumes de banco e de uploads e rede próprios, e o banco dele nasce vazio.

- Não subir o clone com `-p` nem com `COMPOSE_PROJECT_NAME` apontando para o nome do projeto original.
- Os dois ambientes publicam as mesmas portas, então não sobem ao mesmo tempo sem remapeamento.
- Cada pessoa cria o próprio `.env`, com chaves de IA do trabalho. Nenhum segredo de produção entra no clone,
  e um `.env.prod` herdado da cópia deve ser removido da pasta pelo dono.

## 1. Migration

Arquivo `migrations/versions/b7f2a9c4d1e8_agente_de_normalizacao.py`, com `down_revision = 'a6d1c8e4f2b9'`.
É a única migration do agente. Textos curtos são `VARCHAR`, sem enum do MySQL, e JSON é serializado em `TEXT`,
como no resto do projeto.

### 1.1 `ciclos_agente` (criada primeiro, porque a sugestão aponta para ela)

| Coluna | Tipo MySQL | Nulo | `server_default` |
|---|---|---|---|
| `id` | `INT AUTO_INCREMENT` (PK) | não | |
| `cliente_caso_id` | `INT`, FK `clientes_casos.id` | não | |
| `modo` | `VARCHAR(10)` (`sombra`, `ativo`) | não | |
| `disparo` | `VARCHAR(10)` (`automatico`, `manual`) | não | |
| `iniciado_em` | `DATETIME` | não | |
| `encerrado_em` | `DATETIME` | sim | |
| `status` | `VARCHAR(30)` | não | `'em_andamento'` |
| `chaves_pendentes`, `itens_pendentes` | `INT` | não | `0` |
| `resolvidas_sim_exato`, `resolvidas_vocabulario` | `INT` (chaves) | não | `0` |
| `sugestoes_regra` | `INT` (itens) | não | `0` |
| `enviadas_ia` | `INT` (chaves) | não | `0` |
| `sugestoes_ia` | `INT` (itens) | não | `0` |
| `chamadas_ia` | `INT` | não | `0` |
| `tokens_entrada`, `tokens_saida` | `INT` | não | `0` |
| `tokens_cache_criacao`, `tokens_cache_leitura` | `INT` | não | `0` |
| `task_id` | `VARCHAR(155)` | sim | |

Valores de `status`: `em_andamento`, `ok`, `vazio`, `falha_lote`, `falha_filtro`, `erro_inesperado`,
`interrompida`. Índice `ix_ciclos_agente_caso_inicio (cliente_caso_id, iniciado_em)`.

### 1.2 `regras_vocabulario`

| Coluna | Tipo MySQL | Nulo | `server_default` |
|---|---|---|---|
| `id` | `INT AUTO_INCREMENT` (PK) | não | |
| `cliente_caso_id` | `INT`, FK `clientes_casos.id` | não | |
| `termo_origem`, `termo_destino` | `VARCHAR(120)` | não | |
| `status` | `VARCHAR(12)` | não | `'proposta'` |
| `sugestao_origem_id` | `INT`, FK `sugestoes_normalizacao.id` `ON DELETE SET NULL` | sim | |
| `previa` | `TEXT` | sim | |
| `motivo_rejeicao` | `VARCHAR(500)` | sim | |
| `substitui_regra_id` | `INT`, FK `regras_vocabulario.id` | sim | |
| `criado_por_usuario_id` | `INT`, FK `usuarios.id` | sim | |
| `revisado_por_usuario_id` | `INT`, FK `usuarios.id` | sim | |
| `revisado_em` | `DATETIME` | sim | |
| `vezes_usada` | `INT` | não | `0` |
| `criado_em` | `DATETIME` | não | |

Índices `ix_regras_vocabulario_caso_status (cliente_caso_id, status)` e
`ix_regras_vocabulario_caso_origem (cliente_caso_id, termo_origem)`.

### 1.3 Colunas novas em `sugestoes_normalizacao`

| Coluna | Tipo MySQL | Nulo | `server_default` |
|---|---|---|---|
| `origem` | `VARCHAR(5)` (`ia`, `regra`) | não | `'ia'` |
| `classe_triagem` | `VARCHAR(12)` | sim | |
| `motivo_triagem` | `VARCHAR(500)` | sim | |
| `canonico_previsto_id` | `INT`, FK `produtos_canonicos.id` | sim | |
| `regras_aplicadas` | `TEXT` (lista de ids) | sim | |
| `mapeamentos_ia` | `TEXT` (lista `{de, para}`) | sim | |
| `primeira_revisao_status` | `VARCHAR(10)` | sim | |
| `primeira_revisao_canonico_id` | `INT`, FK `produtos_canonicos.id` | sim | |
| `primeira_revisao_em` | `DATETIME` | sim | |
| `ciclo_id` | `INT`, FK `ciclos_agente.id` `ON DELETE SET NULL` | sim | |

FKs com nome explícito (`fk_sugestoes_canonico_previsto`, `fk_sugestoes_primeira_revisao_canonico`,
`fk_sugestoes_ciclo`) e índice `ix_sugestoes_normalizacao_ciclo_id`. Tudo é compatível com o código anterior,
que ignora as colunas e insere sem elas.

### 1.4 Downgrade

1. Recusa com `RuntimeError` se existir sugestão com `origem = 'regra'`, porque o código anterior a trataria
   como sugestão da IA.
2. `DROP TABLE regras_vocabulario` (ela aponta para a sugestão).
3. Em `sugestoes_normalizacao`, remove as três FKs, depois o índice de `ciclo_id`, depois as dez colunas. O
   MySQL recusa remover índice que ainda sustenta FK (erro 1553).
4. `DROP TABLE ciclos_agente`.

## 2. Modelos (`app/models/models.py`)

Classes novas `CicloAgente` e `RegraVocabulario`, e as dez colunas em `SugestaoNormalizacao`, com `default` e
`server_default` iguais aos da migration e os índices declarados em `__table_args__` (para o
`alembic revision --autogenerate` sair vazio).

## 3. Configurações (`app/core/config.py`)

```python
agente_modo: Literal["desligado", "sombra", "ativo"] = "desligado"
agente_disparo: Literal["automatico", "manual"] = "manual"
agente_janela_segundos: int = Field(default=60, ge=1, le=900)
```

O teto de 900 s fica abaixo do `visibility_timeout` do Celery (1800 s). As três variáveis entram no
`.env.example` com os valores padrão. No `.env` do clone: `ativo`, `automatico`, `60`.

`tests/conftest.py` passa a definir `AGENTE_MODO=desligado` e `AGENTE_DISPARO=manual` em `os.environ` antes
de importar `app`, como já faz com `EXPOR_DOCS_API`. Sem isso, o `.env` de quem desenvolve mudaria o
resultado dos testes.

## 4. Pacote `app/agente/`

Todas as dataclasses são `frozen=True`. Função sem corpo na R0 levanta `NotImplementedError`. A coluna
"Frente" diz quem implementa.

### 4.1 `config.py` (implementado na R0)

```python
Modo = Literal["desligado", "sombra", "ativo"]
Disparo = Literal["automatico", "manual"]

def modo() -> Modo
def disparo() -> Disparo
def janela_segundos() -> int
```

### 4.2 `percepcoes.py` (tipos prontos na R0)

```python
class UploadConcluido:  cliente_caso_id: int; lote_id: str
class JanelaExpirou:    cliente_caso_id: int; marca: str
class LoteTriado:       cliente_caso_id: int; ciclo_id: int | None; chaves_pendentes: int
                        itens_pendentes: int; resolvidas_sim_exato: int
                        resolvidas_vocabulario: int; chaves_para_ia: int
class RespostaIA:       cliente_caso_id: int; ciclo_id: int | None; status: str
                        sugestoes_ia: int; chamadas_ia: int; tokens_entrada: int
                        tokens_saida: int; tokens_cache_criacao: int; tokens_cache_leitura: int
class DecisaoSugestao:  cliente_caso_id: int; sugestao_id: int; origem: Literal["ia", "regra"]
                        decisao: Literal["confirmada", "rejeitada", "corrigida"]
                        canonico_sugerido_id: int; canonico_escolhido_id: int | None
                        descricao_original: str; nome_canonico_sugerido: str
                        mapeamentos: tuple[Mapeamento, ...]; usuario_id: int
class DecisaoRegra:     cliente_caso_id: int; regra_id: int
                        decisao: Literal["ativar", "rejeitar", "desativar"]
                        usuario_id: int; motivo: str | None = None

Percepcao = UploadConcluido | JanelaExpirou | LoteTriado | RespostaIA | DecisaoSugestao | DecisaoRegra
```

"Corrigir" escolhendo o próprio canônico sugerido conta como `confirmada`.

### 4.3 `acoes.py` (tipos prontos na R0)

```python
class Esperar:          cliente_caso_id: int; segundos: int; marca: str
class FecharLote:       cliente_caso_id: int; marca: str
class SugerirPorRegra:  item_ids: tuple[int, ...]; canonico_id: int; confianca: Decimal
                        classe: str; motivo: str; regras_aplicadas: tuple[int, ...] = ()
                        ciclo_id: int | None = None
class EnviarIA:         itens_por_chave: Mapping[str, tuple[int, ...]]
class ProporRegra:      cliente_caso_id: int; termo_origem: str; termo_destino: str
                        sugestao_origem_id: int
class AtivarRegra:      regra_id: int; usuario_id: int
class RejeitarRegra:    regra_id: int; usuario_id: int; motivo: str
class DesativarRegra:   regra_id: int; usuario_id: int
class Registrar:        cliente_caso_id: int; evento: str; dados: Mapping[str, object]

Acao = (as nove acima)
```

### 4.4 `estado.py` (tipos prontos na R0, carga na Frente 1)

```python
class RegraVocab:   id: int; termo_origem: str; termo_destino: str
class CicloAtual:   id: int; task_id: str | None; iniciado_em: datetime
class EstadoAgente: cliente_caso_id: int; modo: Modo; disparo: Disparo; janela_segundos: int
                    marca_janela: str | None = None
                    uploads_em_andamento: bool = False
                    normalizacao_em_andamento: bool = False
                    ciclo_atual: CicloAtual | None = None
                    vocabulario_ativo: tuple[RegraVocab, ...] = ()
                    pares_conhecidos: frozenset[tuple[str, str]] = frozenset()

def carregar_estado(db, cliente_caso_id: int) -> EstadoAgente
```

### 4.5 Componentes

| Arquivo | Assinaturas | Frente |
|---|---|---|
| `janela.py` | `registrar(cliente_caso_id: int) -> str` (grava e devolve a marca) · `marca_atual(cliente_caso_id: int) -> str \| None` | 1 |
| `agente.py` | `class AgenteNormalizacao: __init__(self, estado: EstadoAgente)` · `passo(self, percepcao: Percepcao) -> list[Acao]` (sem I/O) | 1 |
| `atuadores.py` | `executar(db, acoes: Sequence[Acao]) -> None` (não faz commit; o que vai para o Celery é enfileirado depois do commit de quem chama) | 1 |
| `vocabulario.py` | `aplicar_vocabulario(descricao: str, regras: Sequence[RegraVocab]) -> tuple[str, tuple[int, ...]]` (puro, preserva o texto não substituído) | 2 |
| `desempenho.py` | `class DecisaoItem: item_id: int; classe: str; canonico_id: int \| None; motivo: str; confianca: Decimal \| None; resolvido_por: Literal["sim_exato", "vocabulario"] \| None; regras_aplicadas: tuple[int, ...]` · `avaliar(itens: Sequence[ItemTriagem], contexto: ContextoTriagem, regras: Sequence[RegraVocab]) -> dict[int, DecisaoItem]` (puro) | 2 |
| `gerador.py` | `selecionar_para_ia(itens_por_chave: Mapping[str, Sequence[int]], decisoes: Mapping[int, DecisaoItem], modo: Modo) -> dict[str, list[int]]` (em `sombra` devolve tudo) | 2 |
| `aprendizagem.py` | `class Mapeamento: de: str; para: str` · `class RegraCandidata: termo_origem: str; termo_destino: str` · `class ItemPrevia: item: ItemTriagem; canonico_vinculado_id: int \| None` · `class ResultadoPrevia: itens_tocados: int; conflitos: int; pendentes_resolvidos: int; itens_em_conflito: tuple[int, ...]` · `filtrar_candidatas(mapeamentos, descricao_original: str, nome_canonico: str, pares_conhecidos, termos_de_marca) -> list[RegraCandidata]` · `calcular_previa(candidata: RegraCandidata, regras_ativas, itens: Sequence[ItemPrevia], contexto: ContextoTriagem) -> ResultadoPrevia` (as duas puras) | 3 |
| `critico.py` | `congelar_primeira_revisao(sugestao, canonico_id: int \| None, quando: datetime) -> None` · `acertou(sugerido_id: int, primeira_canonico_id: int \| None) -> bool` · `metricas(db, cliente_caso_id: int) -> dict` (formato de `MetricasAgente`, seção 6) | 1 |

`ItemTriagem` e `ContextoTriagem` vêm de `app/contagem/triagem_nucleo.py`, que não é editado.

### 4.6 `ganchos.py` e os pontos de ligação

Único arquivo do agente que o código existente importa. Na R0 cada gancho **não faz nada** e devolve o valor
neutro, com exceção de `iniciar_ciclo` e `encerrar_ciclo`, que já são implementados. Em `desligado` todos
são neutros para sempre. Fora de `desligado`, uma exceção dentro do gancho é
registrada no log e engolida (fail-open), exceto no congelamento da primeira revisão, que é parte da
transação da revisão.

| Gancho | Chamado em | Neutro | Frente |
|---|---|---|---|
| `ao_concluir_upload(cliente_caso_id, lote_id)` | `tasks._disparar_varredura_se_lote_terminou` | `None` | 1 |
| `iniciar_ciclo(cliente_caso_id, task_id, disparo) -> int \| None` | início de `_normalizar_produtos_pendentes` | `None` | R0 |
| `encerrar_ciclo(ciclo_id, resultado: dict)` | `finally` de `_normalizar_produtos_pendentes`, depois de `consumo` entrar no resultado | `None` | R0 |
| `triar_pendentes(db, cliente_caso_id, ciclo_id, itens_por_chave, dados_por_chave, verificar_trava) -> ResultadoGanchoTriagem` | depois da deduplicação e do filtro por nome, antes de carregar o catálogo | os mesmos `itens_por_chave`, sem campos | 2 |
| `campos_da_resposta(sugestao_ia) -> dict` | criação da `SugestaoNormalizacao` em `_processar_lote_normalizacao` | `{}` | 3 |
| `ao_primeira_revisao(sugestao, canonico_id)` | dentro de `routes_produtos._revisar` | `None` | 1 |
| `ao_revisar(sugestao_ids, usuario_id)` | rotas de revisão, depois do commit | `None` | 3 |

```python
class ResultadoGanchoTriagem:
    itens_por_chave: dict[str, list[int]]          # o que segue para a IA
    campos_por_item: dict[int, dict[str, object]]  # colunas extras da sugestão (previsão em sombra, ciclo_id)
    contadores: dict[str, int]                     # resolvidas_*, sugestoes_regra e enviadas_ia
```

Se a triagem falhar, `triar_pendentes` ainda devolve o `ciclo_id` de cada item, para o ciclo não perder as
sugestões da IA. Quem grava dentro de `triar_pendentes` commita ali mesmo e chama `verificar_trava()` antes
do commit (é a mesma conferência dos lotes da IA, que levanta quando a trava do caso foi perdida). `_processar_lote_normalizacao` ganha o parâmetro opcional `campos_por_item`. Quem precisar de outro ponto de
ligação combina com a equipe antes de editar `tasks.py`.

**Regras fixadas na implementação**, que as frentes seguem sem editar `tasks.py`:

- `triar_pendentes` é implementado em `ganchos._triar` (F2). A casca já faz o rollback, deixa passar a trava
  perdida e, em falha, devolve o `ciclo_id` de cada item. A R0 já preenche o `ciclo_id` nas sugestões da IA.
- `dados_por_chave` traz só o primeiro item de cada chave. A F2 relê o NCM de cada item.
- O que os ganchos acrescentam à sugestão da IA passa por `ganchos.campos_validos`: só `classe_triagem`,
  `motivo_triagem`, `canonico_previsto_id`, `regras_aplicadas`, `mapeamentos_ia` e `ciclo_id`.
- Uma chave conta em `resolvidas_*` quando todos os itens dela foram resolvidos. `enviadas_ia` é contado pelo
  worker.
- `ao_primeira_revisao` só é chamado quando a sugestão estava pendente.
- Com filtro por nome, o ciclo conta só os itens aprovados. Ele não marca que houve filtro: quem precisar
  separar usa o `ciclo_id` do log `normalizacao_execucao`.
- Um worker morto deixa o ciclo em `em_andamento`. Ninguém deduz "normalização em andamento" desta tabela (a
  fonte é a trava), e a R2-F1 trata ciclo antigo sem trava como `interrompida`.
- A task `agente_janela_expirou` (F1) fica em `app/workers/tasks.py`, que é o módulo que o worker registra.
- A mensagem de fim da tela de Produtos conta só `sugestoes_criadas` (IA). A F4 soma `sugestoes_regra`.

**Registro do ciclo.** `normalizar_produtos_pendentes` ganha o argumento nomeado `disparo`, com padrão
`manual` (só o disparo automático da Frente 1 passa `automatico`). `iniciar_ciclo` cria a linha em sessão
própria. `encerrar_ciclo` grava `encerrado_em`, o status (`vazio` quando não há item pendente), os totais
do resultado, os contadores da triagem e o `consumo` (`chamadas_ia` = `tentativas_claude`, mais os quatro
tipos de token). Os mesmos números entram no `LogAuditoria` `normalizacao_execucao`. Uma falha no registro
não muda o resultado da normalização. O módulo abre `SessionLocal`, então o `conftest.py` o repatcha.

## 5. Ajustes obrigatórios no código existente

São consequência da migration e precisam entrar junto com ela.

- `routes_casos.excluir_caso`: apagar `regras_vocabulario` do caso (soltando `substitui_regra_id` antes) antes
  das sugestões, e `ciclos_agente` depois delas.
- `routes_produtos.transferir_canonico`: reapontar `canonico_previsto_id` e `primeira_revisao_canonico_id`
  junto com `produto_canonico_sugerido_id`.
- `GET /api/produtos/sugestoes`: devolver `origem` e `motivo_triagem` e aceitar o filtro `origem` (valor fora
  de `ia`/`regra` dá 400, como o filtro de status).

## 6. Tipos TypeScript (`web/src/api/tipos.ts`)

```ts
export type OrigemSugestao = "ia" | "regra";
export type ModoAgente = "desligado" | "sombra" | "ativo";
export type StatusRegraVocabulario = "proposta" | "ativa" | "rejeitada" | "desativada";

// SugestaoNormalizacao ganha:
//   origem: OrigemSugestao;
//   motivo_triagem: string | null;

export interface PreviaRegraVocabulario {
  itens_tocados: number;
  conflitos: number;
  pendentes_resolvidos: number;
  itens_em_conflito: number[];
}

export interface RegraVocabulario {
  id: number;
  termo_origem: string;
  termo_destino: string;
  status: StatusRegraVocabulario;
  sugestao_origem_id: number | null;
  descricao_origem: string | null;
  nome_canonico_origem: string | null;
  previa: PreviaRegraVocabulario | null;
  motivo_rejeicao: string | null;
  substitui_regra_id: number | null;
  vezes_usada: number;
  revisado_em: string | null;
  criado_em: string;
}

export interface ListaRegrasVocabulario {
  itens: RegraVocabulario[];
  total: number;
}

export interface CicloAgente {
  id: number;
  modo: ModoAgente;
  disparo: "automatico" | "manual";
  status: string;
  iniciado_em: string;
  encerrado_em: string | null;
  chaves_pendentes: number;
  itens_pendentes: number;
  resolvidas_sim_exato: number;
  resolvidas_vocabulario: number;
  sugestoes_regra: number;
  enviadas_ia: number;
  sugestoes_ia: number;
  chamadas_ia: number;
  tokens_entrada: number;
  tokens_saida: number;
  tokens_cache_criacao: number;
  tokens_cache_leitura: number;
}

export interface AcertoPorOrigem {
  revisadas: number;
  acertos: number;
}

export interface MetricasAgente {
  modo: ModoAgente;
  disparo: "automatico" | "manual";
  ciclos: CicloAgente[];
  acerto: Record<OrigemSugestao, AcertoPorOrigem>;
  regras: Record<StatusRegraVocabulario, number>;
}
```

## 7. Testes de contrato

Arquivo `tests/test_agente_contratos.py`.

- Todos os módulos de `app/agente/` importam, e cada assinatura da seção 4 confere por `inspect.signature`.
- As dataclasses são imutáveis e cada função ainda sem corpo levanta `NotImplementedError`.
- Configurações: padrões, valor inválido recusado e limites da janela.
- Ganchos em `desligado` devolvem o valor neutro sem tocar no banco nem no Redis.
- Modelos: sugestão inserida sem `origem` nasce `ia`, e ciclo nasce com contadores em zero.
- Excluir um caso com regra e ciclo, e transferir um canônico citado na previsão e na primeira revisão. O
  teste liga `PRAGMA foreign_keys=ON`, porque o SQLite não cobra FK por padrão.
- `GET /api/produtos/sugestoes` devolve os campos novos e filtra por origem.
- Ciclo: em `sombra` e `ativo` a execução grava uma linha com status, contadores e tokens, inclusive quando
  falha ou não há pendente. Em `desligado` não grava nada.

## 8. Critérios de pronto

- [x] `name:` e sub-rede do compose próprios do clone.
- [x] `pytest -v` verde, sem alterar teste existente além do `conftest.py`.
- [x] `npx tsc --noEmit` e `npm run build` verdes em `web/`.
- [x] Em MySQL de verdade (o do compose do clone, ou um container `mysql:8.0` descartável): `alembic upgrade head`, `downgrade -1` e `upgrade head`. Os
      workflows estão em `Projeto/.github/`, fora da raiz do repositório, então o GitHub não os executa e essa
      conferência é manual.
- [x] `alembic revision --autogenerate` (ou `alembic check`) não encontra diferença da R0. Sobra uma anterior a ela,
      em `eventos_nfe.protocolo` (nulo no modelo, `NOT NULL` no banco), que não deve entrar em migration do agente.
- [x] `triagem_nucleo.py` sem alteração (`tests/test_triagem_nucleo.py` verde).
- [ ] Com `AGENTE_MODO=desligado`, um upload seguido de "Normalizar" se comporta como antes.
- [ ] Plano revisado pelas quatro frentes e responsáveis anotados em `divisao-do-trabalho.md`.

## 9. Primeira rodada de cada frente

Todas dependem só da R0 e podem andar em paralelo. Cada uma escreve o próprio plano nesta pasta antes de
codificar.

**R1-F1, política, janela e crítico** (Myllena, `feat/agente-f1-janela`). Implementa `carregar_estado`,
`AgenteNormalizacao.passo` para `UploadConcluido` e `JanelaExpirou`, `janela.py`, a task
`agente_janela_expirou`, os atuadores de `Esperar` e `FecharLote`, o gancho de upload,
`congelar_primeira_revisao`, `acertou` e `ao_primeira_revisao`. Os testes cobrem a tabela percepção → ações
sem banco, a janela com Redis simulado (marca velha, envio ainda processando, trava ocupada) e o congelamento
da primeira revisão. Não depende das outras frentes. As métricas, a rota e o script ficam para a R2-F1.

**R1-F2, elemento de desempenho puro** (André, `feat/agente-f2-triagem`). Implementa `aplicar_vocabulario`,
`desempenho.avaliar`, `gerador.selecionar_para_ia` e a exclusão de D6 em `triagem.carregar_contexto`, ainda
sem ligar nada ao worker. Os testes cobrem a sequência mais longa primeiro, a ausência de encadeamento, a
preservação do texto original, `T1 KG`, as travas 4 a 6 e a recusa pela descrição original. A ligação ao
worker fica para a R2-F2, que só depende desta rodada. A F3 também depende dela para calcular a prévia.

**R1-F3, o que a IA ensina** (Wellington, `feat/agente-f3-aprendizagem`). Implementa o campo `mapeamentos` na
tool e no system prompt (com `_MAX_TOKENS` revisto e leitura tolerante), `campos_da_resposta` e
`filtrar_candidatas`. Todas as peças saem sem depender das outras frentes. A prévia, as rotas do vocabulário
e os ramos de decisão do agente ficam para a R2-F3, que usa o `aplicar_vocabulario` da R1-F2 e o `passo` da
R1-F1.

**R1-F4, telas com dados simulados e base de avaliação** (Rafael, `feat/agente-f4-telas`). Faz o selo, o
motivo e o filtro de origem na aba Sugestões (já com dados reais, entregues pela R0), e a aba Vocabulário e o
card do agente com dados simulados nos tipos da seção 6. Em paralelo, prepara a amostra anonimizada dividida
por período e o roteiro de avaliação, inclusive o segundo ambiente da linha de base. A troca dos dados
simulados pelas rotas reais depende da R2-F1 (métricas) e da R2-F3 (vocabulário).

```mermaid
flowchart LR
    R0 --> F1[R1-F1] --> G1[R2-F1<br/>métricas, rota, script]
    R0 --> F2[R1-F2] --> G2[R2-F2<br/>triagem no worker]
    R0 --> F3[R1-F3] --> G3[R2-F3<br/>prévia e rotas]
    F2 --> G3
    F1 --> G3
    R0 --> F4[R1-F4] --> G4[R2-F4<br/>rotas reais na tela]
    G1 --> G4
    G3 --> G4
    G2 --> INT[Integração]
    G4 --> INT
```
