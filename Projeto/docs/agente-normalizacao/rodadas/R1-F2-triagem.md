# R1-F2: elemento de desempenho puro

Atualizado em 10/12/2026. Responsável: André. Depende só da [R0](R0-contratos.md). A R2-F2 (ligação ao
worker) e a prévia da Frente 3 dependem desta.

## Passos

1. `vocabulario.aplicar_vocabulario`: uma passada, da esquerda para a direita, a sequência mais longa primeiro,
   sem encadear. Compara palavras normalizadas e preserva o restante do texto. Origem repetida: menor id.
2. `desempenho.avaliar`: SIM na descrição original (0,99) ou, sem conflito humano (travas 4 a 6) e com ao menos
   uma regra usada, SIM ou TALVEZ_SIM na reescrita (0,95). A recusa da descrição original vale para a reescrita.
3. `gerador.selecionar_para_ia`: só em `ativo` o item resolvido sai do envio.
4. `triagem.carregar_contexto` deixa de contar o vínculo que veio da confirmação sem troca de uma sugestão de
   origem `regra` (D6 do escopo).

## `T1 KG`

`T1 KG` reescrito como `TIPO 1 KG` faria o núcleo ler `1 KG` como embalagem. A chave viraria `ARROZ TIPO`, a
mesma de um histórico `ARROZ TIPO 2 KG`, e a regra poderia sugerir o produto errado. Por isso, quando o destino
termina em número e há texto depois, a reescrita põe um `;` (`TIPO 1; KG`).

O mesmo vale para o número que já vinha no texto depois de `TIPO` ou `CLASSE` (`TP 1 KG`). Além disso, a
regra não casa com parte de um decimal (`T 1` em `T 1,5KG`).

## Mais restrito que a D5

Se a mesma descrição (com qualquer NCM) já tem vínculo em outro canônico, o vocabulário não resolve e o item vai
para a IA. O núcleo nem sempre chega a esse histórico: a descrição genérica para antes dele, e outro NCM não é
precedente exato.

## Pendências para a Frente 3

- Regra cujo destino a limpeza do nome apaga (`INT → INTEIRO`) faz `ARROZ INT` virar `ARROZ`. O filtro de
  candidatas e a criação manual precisam recusar esse par.
- A prévia deve usar `desempenho.avaliar`, para mostrar o mesmo resultado do lote.

## Critérios de pronto

- [x] `pytest -v` verde, com as três funções fora de `NAO_IMPLEMENTADAS`.
- [x] Testes: sequência mais longa, sem encadeamento, texto preservado, `T1 KG`, travas 4 a 6, recusa pela
      descrição original, NCM de outro grupo, `sombra` × `ativo` e D6.
- [x] `triagem_nucleo.py` sem alteração.
