# 💸 Relatório: Redução do Custo das Chamadas ao Claude

Data: 24/10/2026

## 1. Contexto e objetivo

O gasto com a chave de API da Anthropic ficou acima do esperado. Como não houve vazamento da chave, a suspeita recaiu sobre o próprio sistema, e a investigação foi feita no código das duas funções que chamam o Claude: a normalização de produtos e a consulta em linguagem natural (NL→SQL).

Nenhum laço disparava chamadas a mais. O problema estava no volume de tokens que cada chamada carregava e em situações em que o sistema pagava de novo por um trabalho já feito.

O objetivo foi cortar esse desperdício sem mexer em nenhuma regra de negócio. A IA continua apenas sugerindo, a marca segue decidida por regra determinística e toda sugestão ainda passa por revisão humana.

## 2. O que encarecia as chamadas

Foram encontradas quatro causas.

A primeira era a ausência de cache de prompt. Nas duas funções, o prompt de sistema, a definição da ferramenta e a lista de produtos canônicos eram reenviados e cobrados pelo preço cheio em toda chamada, mesmo sendo idênticos de uma chamada para a outra. Na normalização, um caso com muitos itens é processado em lotes de 50 descrições, e cada lote repetia o mesmo conteúdo fixo. Além disso, o sistema não registrava em lugar nenhum quantos tokens cada chamada consumia, de modo que o gasto só aparecia na fatura.

A segunda estava na consulta em linguagem natural. Cada pergunta levava ao modelo o catálogo inteiro de produtos canônicos do caso, sem nenhum filtro. Num caso grande, isso pode significar dezenas de milhares de tokens por pergunta, e o custo cresce com o tamanho do caso, não com o uso.

A terceira afetava a normalização. Quando a IA não conseguia sugerir um produto para um item, ou quando a sugestão era descartada pela regra de marca, nada era gravado. Esse item continuava "pendente" e voltava a ser enviado ao Claude em todo clique no botão "Normalizar", indefinidamente.

A quarta também era da normalização. Se um lote falhasse depois de a resposta do Claude já ter chegado (por exemplo, numa falha ao gerar o embedding no Gemini ou num erro de banco), a nova tentativa chamava o Claude outra vez e pagava de novo pela mesma resposta. O formato de resposta pedido ao modelo também incluía o eco da descrição de cada item, que o sistema não usava e que era cobrado como token de saída, a parte mais cara.

## 3. O que foi implementado

### 3.1. Registro de uso e cache de prompt

Toda chamada ao Claude passou a registrar no log o modelo usado, o motivo de parada e a contagem de tokens de entrada, de saída, de escrita em cache e de leitura em cache. Com isso, o consumo pode ser acompanhado sem depender da fatura. Quando a resposta é cortada por falta de espaço, o log avisa.

As duas funções passaram a usar cache de prompt. O prompt de sistema e a lista de canônicos vão marcados para cache, e a parte que muda (os itens do lote ou a pergunta do usuário) vai separada, depois deles. A leitura de um conteúdo já em cache é cobrada a uma fração do preço normal de entrada. Na normalização, a lista enviada em cache é a do início da execução, em ordem fixa, e os canônicos criados durante a própria execução vão num bloco à parte. Assim o conteúdo em cache não muda de um lote para o outro.

### 3.2. Filtro de canônicos na consulta

Nos casos com mais de 300 canônicos, a consulta deixou de mandar o catálogo inteiro. O sistema gera o embedding da pergunta e envia ao modelo os 80 canônicos mais parecidos, mais os grupos de canônicos equivalentes completos e todos os canônicos que ainda não têm embedding. Abaixo desse limite, nada mudou, e o catálogo completo vai com cache.

Esse filtro exigiu cuidado, porque uma pergunta ampla ("quanto entrou de frango em 2023") poderia acabar somando só parte dos produtos. Por isso, quando o filtro está ativo, o modelo é avisado de que a lista é parcial e orientado a buscar pelo nome nas perguntas amplas, e a tela de Consulta mostra um aviso ao usuário. Se o embedding falhar ou demorar mais de 5 segundos, o catálogo completo é enviado como antes. Os avisos e as verificações da consulta continuam usando o catálogo inteiro.

### 3.3. Itens sem sugestão não voltam mais sozinhos

O item que fica sem sugestão agora é marcado no banco, com a data e o motivo (sem resposta da IA, nenhum canônico possível, conflito de marca, entre outros). O botão "Normalizar" ignora os itens marcados, e a tela de Produtos ganhou o botão "Tentar de novo os itens sem sugestão", que mostra quantos são e só reenvia esses itens quando alguém pede.

A marcação é removida quando o item é ligado a um produto à mão e também quando a marca do item muda num recálculo, já que a decisão anterior tinha sido tomada com outra marca. Uma resposta cortada pelo limite de tamanho não marca nenhum item, para que um item que a IA nem chegou a avaliar não fique de fora.

### 3.4. Resposta já paga não é paga de novo

Quando um lote falha depois de receber a resposta, a tentativa seguinte reaproveita essa resposta, desde que o lote e os candidatos enviados sejam exatamente os mesmos. Se algo mudou, ou se a falha foi na própria chamada ou na leitura da resposta, o Claude é chamado de novo, como antes. O eco da descrição saiu do formato pedido ao modelo.

## 4. Revisão

A mudança passou por duas revisões independentes, uma geral e outra focada nos pontos de maior risco (o reaproveitamento da resposta entre tentativas e a alteração no banco). Nenhuma encontrou problema crítico, e os achados foram corrigidos num único ciclo. Os principais foram estes:

- o filtro da consulta subcontava sem aviso, o que levou ao limite mais alto, à inclusão dos canônicos sem embedding, ao aviso de lista parcial e ao tempo-limite de 5 segundos descritos acima;
- uma resposta com valor longo demais para o banco seria reaproveitada três vezes, falhando sempre do mesmo jeito. Agora esse valor é recusado já na leitura da resposta;
- a marcação dos itens passou a ser gravada de uma vez no fim do lote, para não prender linhas do banco enquanto o lote ainda chama o Gemini;
- o disparo da normalização foi ajustado para não falhar durante a troca de versão no deploy.

## 5. Banco de dados

Foi criada uma migração (`e4b8d2f6a1c3`) que acrescenta duas colunas opcionais em `itens_nota`: `ia_sem_sugestao_em` e `ia_sem_sugestao_motivo`. As colunas aceitam nulo, então a versão anterior do sistema continua funcionando com o banco já migrado, conforme a política de migrações do projeto.

A migração foi aplicada no ambiente de desenvolvimento, e a reversão e a reaplicação também foram testadas lá, sem erro.

## 6. Verificação e pendências

A suíte de testes automatizados passou inteira (1697 testes), incluindo os testes novos que cobrem o cache, o filtro, a marcação dos itens e o reaproveitamento da resposta. A checagem de tipos e o build da interface também passaram.

Ainda não há medição da economia. Nada foi executado ponta a ponta com chamadas reais, e a mudança, até a data deste relatório, não foi para produção. Depois do deploy, o acompanhamento recomendado é este:

1. conferir nos logs que a leitura de cache aparece a partir do segundo lote de uma normalização e da segunda pergunta feita em seguida na consulta;
2. comparar, depois de alguns dias, o gasto no Console da Anthropic com os totais registrados nos logs;
3. rodar o script `backfill_embeddings` se houver canônicos antigos sem embedding, porque, nos casos grandes, eles sempre entram na lista enviada à consulta e aumentam o tamanho da chamada.

## 7. Depois deste relatório: filtro por nome

Na branch `feat/filtro-normalizacao-por-nome`, o botão "Normalizar produtos pendentes" passou a abrir um modal em que o usuário digita os nomes dos produtos que está investigando. Com nomes, só os itens pendentes parecidos com algum deles vão para o Claude, e os demais continuam pendentes para uma execução futura. A comparação é determinística (`app/contagem/filtro_nomes.py`) e não chama nenhuma IA. Com "Normalizar todos os produtos", o envio é o mesmo de antes. Os totais de itens aprovados e retidos entram no log `normalizacao_execucao`, ao lado do consumo de tokens, o que permite medir quanto o filtro economiza em cada execução. Os detalhes estão em [Filtro por nome](../normalizacao/filtro-por-nome.md).
