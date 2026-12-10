# Decisões em aberto e pendências

Nada aqui trava o deploy 1. A primeira decisão precisa estar tomada antes da R5b.

## Decisões do Manoel

### SIM com histórico de um item só

Achado médio da revisão da R3b. Hoje um único vínculo humano basta para o SIM. Com uma descrição genérica que
não está na lista (ex.: "MERCADORIA DIVERSA"), isso dá SIM com confiança 0,99. Com o SIM ativo e a aprovação
em lote, o histórico passaria a se reforçar sozinho.

Opções:

1. Exigir pelo menos 2 itens no histórico, de origens distintas.
2. Tirar do histórico os itens confirmados a partir de sugestão da regra (usa a coluna de origem da R4).
3. Ampliar a lista de palavras genéricas (muda o núcleo, com versão nova e sincronia com o notas-sefaz).

O `estimar` de hoje não separa quantas chaves SIM vêm de um item só. Se esse número ajudar a decidir, é um
ajuste pequeno no script.

### Vocabulário da Etapa 2

Três perguntas em `planos/normalizacao-regex/PARECER-VOCABULARIO.md`: quem aprova o termo, se ele vale para
outros casos do mesmo cliente e se a IA pode propor em lote.

### PLAN C (devolução de filial)

Pausado, esperando a escolha entre os três caminhos do C2. Estado em `planos/plano-c/LEIA-ME.md`.

## Pendências técnicas

- **Antes da R7:** uma rodada pequena com as 6 lacunas de teste e os 10 baixos de higiene da R3b
  (`planos/normalizacao-regex/PENDENCIAS-R3b.md`). Acrescentar caso ao gerador muda só o json, não o núcleo.
- **Na R5b:** a revalidação da confirmação precisa de leitura com trava sob REPEATABLE READ, ou a limitação
  escrita no plano.
- **Fora da feature:** o `\bcancel` que pega nome próprio (falha para o lado seguro) e o `RecursionError` no
  parse aninhado.

## Normalização de quantidade por regras

Pontos em aberto da feature da branch `feat/normalizacao-quantidade`, descrita em
[`regras-de-negocio.md`](../contagem/regras-de-negocio.md), seção "Conversão de unidade". Nenhum deles impede o
uso da fila e das regras, mas as decisões do escritório mudam o comportamento padrão.

### Decisões do escritório

- **Leitura padrão de FD10 com "1KG".** Com o número colado maior que 1 e um peso na descrição, o sistema não
  escolhe sozinho entre n vezes o peso (10 unidades de 1 kg por fardo) e o peso como total do fardo (1 kg). O item fica
  fora da conta, na fila, com as duas hipóteses e o desempate por preço quando há referência. Uma regra criada
  por uma pessoa resolve cada caso. Falta o escritório dizer qual leitura vale como padrão.
- **Regra de caso sobrepondo a conversão automática.** Hoje a regra `caso_unidade` só vale para o que a
  conversão automática deixa fora. O escritório precisa dizer se ela deve poder sobrepor também uma conversão
  automática.
- **Faixa da hipótese "clara" no desempate por preço.** Hoje é a mesma do alerta de preço, de um terço a três
  vezes a mediana. Uma faixa mais estreita deixaria o desempate mais exigente e mais itens ficariam com
  confiança baixa.
- **Escopo geral para as regras.** As regras valem só para o caso em que foram criadas. Falta decidir se
  devem valer para todos os casos do cliente.

### Pendências técnicas

- **Concorrência das travas só testada em SQLite.** As escritas travam o caso, depois a regra, depois o
  canônico, nessa ordem, para não formar ciclo com as travas de chave estrangeira do recálculo. Os testes
  rodam em SQLite, que não exercita `SELECT ... FOR UPDATE`. Falta exercitar a ordem em MySQL.
- **A tela não foi exercitada no navegador.** A tela de normalização de quantidade ainda não foi usada de ponta
  a ponta num navegador.
- **Confirmar em lote vale só para a página atual.** O botão envia os grupos de confiança média da página
  (20 grupos por página). Os grupos de outras páginas precisam de outra confirmação.
- **Recálculo enfileirado e ainda não iniciado não aparece no aviso da prévia.** O aviso lê a trava e a marca
  de recálculo pendente. Uma tarefa que está só na fila do Celery, sem ter tomado a trava, não é vista.
- **A prévia compara com a contagem gravada.** Se a contagem estiver desatualizada (recálculo em andamento ou
  falha anterior), a comparação também está, e só o aviso aponta isso.
