# R1-F1: política, janela e crítico

Atualizado em 10/12/2026. Responsável: Myllena. Branch `feat/agente-f1-janela`, criada a partir de
`feat/agente-normalizacao` já com a R0. O comportamento vem do [`escopo.md`](../escopo.md) e os tipos, da
[R0](R0-contratos.md).

## Objetivo

Com `AGENTE_DISPARO=automatico`, o agente fecha o lote sozinho depois da janela sem upload novo. Fora de
`desligado`, a primeira revisão humana de cada sugestão fica congelada.

Fora desta rodada: métricas, rota e script ([R2-F1](R2-F1-metricas.md)), triagem (F2) e regras de
vocabulário (F3). Não há migration.

## Fluxo

```
fim do envio  -> ganchos.ao_concluir_upload -> passo(UploadConcluido) -> Esperar -> janela.gravar
countdown     -> task agente_janela_expirou -> ganchos.ao_expirar_janela -> passo(JanelaExpirou)
                 -> nada | Esperar | FecharLote
FecharLote    -> adquire a trava -> normalizar_produtos_pendentes(disparo="automatico")
```

## Passos, na ordem

Cada passo termina com os testes dele verdes.

### 1. Crítico (`critico.py` e `ganchos.ao_primeira_revisao`)

Não depende de nada, então é o melhor começo.

- `congelar_primeira_revisao(sugestao, canonico_id, quando)`: se `primeira_revisao_em` já está preenchido,
  não faz nada. Senão grava `primeira_revisao_canonico_id`, `primeira_revisao_em` e
  `primeira_revisao_status`: `rejeitada` (canônico `None`), `confirmada` (igual ao sugerido) ou `corrigida`.
  A coluna tem 10 caracteres e os três valores cabem.
- `acertou(sugerido_id, primeira_canonico_id)`: verdadeiro só quando os dois são iguais.
- `ao_primeira_revisao`: depois do retorno de `desligado`, chama o congelamento com `datetime.utcnow()`. Sem
  `try`, porque faz parte da transação da revisão.

### 2. Janela (`janela.py`)

- Chave `agente:janela:{cliente_caso_id}`, com TTL de 24 h.
- `nova_marca` gera um `uuid4().hex`, `gravar` o torna o atual, `registrar` faz os dois e `marca_atual` lê.
- Cliente Redis no mesmo padrão de `app/core/trava_normalizacao.py`.
- Em `tests/conftest.py`, uma fixture `autouse` troca as duas funções por um dicionário.

### 3. Estado (`estado.carregar_estado`)

| Campo | De onde vem |
|---|---|
| `modo`, `disparo`, `janela_segundos` | `agente.config` |
| `marca_janela` | `janela.marca_atual` |
| `uploads_em_andamento` | `ArquivoLote` `PENDENTE` ou `PROCESSANDO`, em `Lote` do caso criado nas últimas 24 h |
| `normalizacao_em_andamento` | `trava_normalizacao.task_em_andamento` diferente de `None` (nunca a tabela de ciclos) |
| `ciclo_atual` | ciclo `em_andamento` cujo `task_id` é o dono da trava |
| `vocabulario_ativo` | `regras_vocabulario` do caso com status `ativa` |
| `pares_conhecidos` | pares do caso com status `ativa`, `proposta` ou `rejeitada` |

Os dois últimos são usados pelas frentes 2 e 3.

### 4. Política (`agente.passo`)

Sem I/O. Com `modo == "desligado"` ou `disparo == "manual"`, as duas percepções abaixo devolvem `[]`. Para
`JanelaExpirou`, a primeira linha que casar vence.

| Percepção | Condição | Ações |
|---|---|---|
| `UploadConcluido` | há `marca_janela` | `Esperar(caso, janela_segundos, marca_janela)` |
| `JanelaExpirou` | marca diferente da atual | `[]` |
| `JanelaExpirou` | `uploads_em_andamento` | `[]` (o fim daquele envio abre outra janela) |
| `JanelaExpirou` | `normalizacao_em_andamento` | `Esperar(caso, janela_segundos, marca)` |
| `JanelaExpirou` | nenhuma das anteriores | `FecharLote(caso, marca)` |
| demais | | `[]` (os ramos de decisão são da R2-F3) |

### 5. Atuadores (`atuadores.executar`)

- `Esperar`: `agente_janela_expirou.apply_async(args=[caso, marca], countdown=segundos)`.
- `FecharLote`: gera o `task_id`, adquire a trava e enfileira
  `normalizar_produtos_pendentes.apply_async(args=[caso], kwargs={"disparo": "automatico"}, task_id=task_id)`.
  Se o enfileiramento falhar, libera a trava. Se a trava já tiver dono (outro disparo entrou entre a leitura
  do estado e este ponto), reagenda com a marca que expirou, que a ação carrega. Reagendar com a atual
  criaria duas esperas para a mesma janela.
- Ação que ainda não tem atuador levanta `NotImplementedError`, para não sumir em silêncio.
- `app.workers.tasks` é importado **dentro** da função, porque `tasks` importa `ganchos`.

Sobre a regra "enfileirar depois do commit de quem chama": `Esperar` e `FecharLote` não escrevem no banco,
então são enfileiradas na hora. Quem acrescentar ação com escrita e fila (R2-F3) combina como adiar.

### 6. Ganchos e task

- `ganchos.ao_concluir_upload`: sai logo se o disparo for `manual` (sem tocar no Redis). Senão gera a
  marca, carrega o estado, aplica essa marca no estado com `dataclasses.replace`, executa o `passo` e os
  atuadores e **só então** grava a marca. Uma falha no meio deixa a janela anterior valendo.
- `ganchos.ao_expirar_janela(cliente_caso_id, marca)`: gancho **novo**, com o mesmo decorador, que monta o
  estado em sessão própria, executa `passo(JanelaExpirou(...))` e os atuadores.
- Em `app/workers/tasks.py`, só a task `agente_janela_expirou`, de uma linha, chamando o gancho. É a única
  edição fora de `app/agente/`.

O gancho de upload é fail-open. Com o Redis fora, a janela se perde e o botão "Normalizar" continua
funcionando.

### 7. Testes

Em `tests/test_agente_contratos.py`, remover de `NAO_IMPLEMENTADAS` apenas as entradas desta rodada
(`estado`, `janela`, `agente`, `atuadores`, `congelar_primeira_revisao`, `acertou`). `critico.metricas` fica.
As outras frentes editam a mesma lista, então o conflito de merge se resolve mantendo as duas remoções.

Arquivo novo `tests/test_agente_f1.py`:

- política: a tabela percepção → ações, montando `EstadoAgente` na mão;
- janela: marca velha, outro envio processando, envio antigo (mais de 24 h) que não bloqueia, trava ocupada;
- atuadores: `disparo="automatico"` na chamada e trava liberada quando o enfileiramento falha;
- upload em `manual` ou `desligado` não grava marca nem agenda nada;
- dois fins de envio seguidos: só a última marca fecha o lote;
- crítico: os três status, a segunda revisão não sobrescreve, e `desligado` não congela.

## Critérios de pronto

- [ ] `pytest -v` verde.
- [ ] `test_triagem_nucleo.py` verde e `triagem_nucleo.py` sem alteração.
- [ ] No compose do clone, com `ativo` e `automatico`: dois uploads com menos de 60 s entre eles geram **um**
      ciclo com `disparo = automatico`, e a tela de Produtos mostra o progresso ao ser aberta.
- [ ] Com `desligado`, upload e botão se comportam como antes.
- [ ] Um commit, integrado em `feat/agente-normalizacao`.

## Cuidados

- O disparo automático gasta IA sem clique de ninguém, inclusive em `sombra`. Testar com amostra pequena.
- Ele envia todos os pendentes do caso, inclusive os que um filtro por nome anterior deixou de fora.
- Um arquivo preso por queda do worker segura o disparo daquele caso. Depois de 24 h ele deixa de contar, mas
  só um upload novo reabre a janela.
