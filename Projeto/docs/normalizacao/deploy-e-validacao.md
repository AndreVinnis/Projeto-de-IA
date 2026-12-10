# Deploy 1 e validação no servidor

As rodadas do deploy 1 não têm migration própria. A branch, porém, recebeu o `main` com o PR #59 (redução de
custo da IA), e o `main` → `prod` leva junto a migration `e4b8d2f6a1c3` (`ia_sem_sugestao_em`/`motivo` em
`itens_nota`). O `alembic upgrade head` roda no deploy como de costume. Depois dele, os três comandos abaixo
dizem se o P1 passou e se o cache do prompt está funcionando.

## Como subir

1. O PR de `feat/normalizacao-regex` já entrou no `main` (PR #62).
2. Fazer `main` → `prod`, como no PR #57. O `main` ainda não foi para `prod`.

## O que rodar

No servidor, para cada caso (troque `N` pelo `cliente_caso_id`). O `-f` segue o compose de produção do
repositório. Ajuste se o servidor usar outro arquivo.

```bash
docker compose -f docker-compose.prod.yml exec api python -m app.scripts.medir_normalizacao estimar --cliente-caso-id N
docker compose -f docker-compose.prod.yml exec api python -m app.scripts.medir_normalizacao consistencia --cliente-caso-id N
docker compose -f docker-compose.prod.yml exec api python -m app.scripts.medir_normalizacao consumo --cliente-caso-id N --desde AAAA-MM-DD
```

Os três só leem o banco e não chamam a IA. Sem `--detalhes`, a saída não mostra descrição, nome de produto
nem motivo, então pode ser colada na conversa. Use a data do deploy no `--desde` do `consumo` (a data é em
UTC e o limite é inclusivo).

## O que olhar

| Comando | Campo | Critério |
|---|---|---|
| `estimar` | `p1_cobertura_chaves` | **P1:** pelo menos `0.2000`. |
| `consistencia` | `p1_consistencia` | **P1:** pelo menos `0.9900`. |
| `estimar` | `cobertura_chaves_sim_ou_talvez_sim` | Se o P1 falhar, este número decide se vale planejar a Etapa 2. |
| `estimar` | `chamadas_estimadas_atual` e `chamadas_estimadas_com_sim` | Economia estimada de chamadas à IA. |
| `estimar` | `itens_por_trava` | Onde os itens param. As travas estão em [`regra-sim-exato.md`](regra-sim-exato.md). |
| `consistencia` | `consistencia_multiplas_origens` | Leitura de apoio. Caso com muita revisão manual infla os grupos de várias origens. |
| `consumo` | `tokens_cache_leitura` | Maior que zero depois de uma normalização feita após o deploy. É a ressalva da R2b: o prefixo do prompt fica rente ao mínimo de 1024 tokens do cache. |

O `consumo` só mostra o efeito do cache depois que alguma normalização rodar com o código novo. Se não houver
execução depois do deploy, `execucoes_comparaveis` volta zero, e isso não é erro.

## Como decidir

- **P1 passou nos casos medidos:** segue o deploy 2 (R4 + R5a).
- **P1 não passou:** a cobertura do TALVEZ SIM decide a Etapa 2.

Antes de decidir, vale conferir também a [decisão do SIM com histórico de um item só](pendencias.md#sim-com-histórico-de-um-item-só).
