# Filtro por nome antes da normalização

Atualizado em 31/10/2026. Branch `feat/filtro-normalizacao-por-nome`.

## O que faz

Na tela de Produtos, o botão "Normalizar produtos pendentes" abre um modal (protótipo aprovado no Figma,
telas 04f a 04j). O usuário digita os nomes dos produtos que está investigando ou marca "Normalizar todos
os produtos". Com nomes, só os itens pendentes parecidos com algum deles seguem para a IA. Os demais ficam
retidos e continuam pendentes, sem nenhuma escrita do filtro nem da IA. A marca determinística
(`atribuir_marcas`) continua sendo atribuída no caso inteiro antes do filtro, como sempre. Com "todos", o
comportamento é o de antes.

Este filtro é diferente da triagem por regra das outras páginas desta pasta. A triagem decide **qual
canônico** sugerir a partir dos vínculos humanos. O filtro por nome só decide **quais itens** vão para a
IA nesta execução. Os dois são determinísticos e nenhum grava vínculo.

## Como a nota é calculada

O código fica em `app/contagem/filtro_nomes.py` (lógica pura, sem banco, sem IA, usa `rapidfuzz`).

1. Nome digitado e descrição passam pela mesma normalização: sem acento, maiúsculas, sem pontuação,
   decimal com ponto (`2,5` vira `2.5`), número colado na unidade (`10 mm` vira `10MM`), sinônimos de
   unidade (`MILIMETROS` vira `MM`) e sem as palavras vazias (`DE`, `COM`...).
2. Cada palavra do nome procura a melhor palavra na descrição: igual vale 1, abreviação na descrição
   (`PARAF` ou `SEXT` para `PARAFUSO`/`SEXTAVADO`, mínimo de 4 letras) vale 0,9, nome digitado que é começo
   de uma palavra da descrição vale 0,9 só se cobrir ao menos 75% dela (`CABO`/`CABOS` passa,
   `ARROZ`/`ARROZEIRA` não), palavra colada no meio de outra vale 0,9, grafia parecida vale o `fuzz.ratio`
   a partir de 70% (80% em palavra de até 5 letras, para `CABO` não casar com `CANO`). Número e medida só
   valem iguais.
3. A nota é a média dessas notas, ponderada pelo tamanho de cada palavra. Se o nome inteiro sem espaços
   (com 6 ou mais caracteres) estiver dentro da descrição sem espaços, começando e terminando em fronteira
   de palavra, a nota é 1 (cobre "PARAFUSOSEXTAVADO" sem deixar `CABO 10` casar com `CABO 100MM`).
4. A nota do item é a melhor entre todos os nomes digitados. Passa quem chega ao limite
   `NORMALIZACAO_FILTRO_LIMIAR` (padrão `0.65`).

Medida diferente não reprova o item, só reduz a nota (decisão do escritório): "Cabo Flexível 2,5mm" contra
"CABO FLEXIVEL 4MM" dá cerca de 0,71 e passa. A ordem das palavras não importa, e descrição mais longa que
o nome não perde ponto.

A nota é calculada uma vez por descrição distinta (chave de deduplicação da normalização). As palavras dos
nomes são comparadas com o vocabulário das descrições de forma vetorizada, uma vez por execução.

## Onde entra no fluxo

`_normalizar_produtos_pendentes` (`app/workers/tasks.py`), logo depois de buscar os pendentes e
deduplicar, antes de montar os lotes. Só a lista de descrições enviadas encolhe. Releituras, trava por
caso, catálogo e embeddings não mudam. A rota `POST /api/produtos/normalizar` aceita `nomes` (até 50, cada
um com até 200 caracteres, deduplicados pela forma normalizada) e só passa `kwargs` à task quando há
nomes, para a chamada sem filtro continuar idêntica (compatível com worker antigo durante o deploy).

## Auditoria

Cada execução filtrada grava, antes do primeiro lote e num commit próprio:

- um `LogAuditoria` com `acao="normalizacao_filtro"`, o usuário que disparou e um resumo com nomes, limite,
  `versao_filtro` e totais (pendentes, aprovados, retidos);
- uma linha em `aprovacoes_filtro_normalizacao` por item aprovado: item, cópia da descrição, nome que gerou
  a correspondência, similaridade (4 casas) e data.

Se essa gravação falhar, a execução termina com `status="falha_filtro"` e nada vai para a IA. A tela
"Logs de Auditoria" mostra o resumo e a lista paginada dos aprovados
(`GET /api/logs-auditoria/{id}/aprovacoes-filtro`, só admin). Item e caso apagados viram NULL na tabela,
e a descrição copiada mantém a história.
