# Resposta ao retorno da auditoria da contagem

Data: 20/10/2026

## 1. Contexto

O escritório devolveu o relatório da auditoria da contagem com quatro blocos. O primeiro trouxe a regra para as unidades com dígitos colados, como KG9. O segundo respondeu aos pontos que haviam ficado em aberto. O terceiro pediu uma conferência com os XML reais, item a item, juntando por chave e nItem. O quarto reuniu doze perguntas sobre o comportamento do sistema.

Esta resposta descreve o que foi feito em cada bloco. As mudanças valem para qualquer cliente, porque nenhuma regra ficou escrita para um caso específico, e o item que o sistema não consegue decidir continua fora da conta, com o motivo registrado. Dessa forma, o critério que o escritório pediu para a seção 0 se mantém. Quando o resultado do sistema divergir da Parte C, a divergência será reportada e a regra não será ajustada para chegar ao número esperado.

As respostas das doze perguntas descrevem o comportamento depois destas mudanças, e onde o sistema ainda não trata o assunto isso está dito com essas palavras.

## 2. O que mudou nos pontos 1 e 2

### Unidade com dígitos colados (KG9 e variantes)

Quando a unidade é uma família de quilo seguida apenas de dígitos, vale o quilo. As famílias aceitas são KG, KGS, KGM, QUILO e KILO, de modo que KG9, KG0001 e KG1 passam a ser lidas como quilo. Os dígitos são descartados e nunca viram peso nem quantidade. A letra K sozinha não aceita dígitos, então K12 não é quilo. Foi acrescentado o KGM à lista de quilos.

As embalagens seguem a mesma ideia, com uma diferença. CXA1 e CX1 (embalagem com o número 1) vão para a regra do peso lido na descrição, como qualquer caixa. Uma unidade de família desconhecida, como GFA9, continua fora da conta, assim como CX20 quando a descrição não traz o peso. Grama (G, GR) e litro (L, LT) são apenas normalizados, e não há conversão de grama nem de litro.

### Unidade tributável suspeita

Quando a unidade comercial é uma embalagem, a tributável é quilo e o `qTrib` é igual ao `qCom`, o sistema deixou de confiar no `qTrib`. É o padrão de 50 caixas tributadas como 50 quilos. Nesse caso, o sistema tenta o peso escrito na descrição. Se a descrição não resolve, o item fica fora da conta com o código `utrib_suspeita` e o motivo "uTrib KG com qTrib igual a qCom".

### Evento 410300

O sistema passou a ler a chave da nota referenciadora somente na tag `chNFeRefte`, que o escritório confirmou. Saiu a varredura genérica por tags que começam com `chNFe`, e com ela saiu também o aviso de palpite que havia no código.

### Códigos de evento

Nesse sentido, os códigos informados pelo escritório entraram em um módulo próprio (`app/contagem/eventos.py`). A seção 3 lista cada um com o efeito que tem na contagem.

### Marca NOBRE

A regra atual foi mantida. NOBRE só vale como marca quando aparece como palavra inteira, sem plural, e quando a palavra anterior não é uma de contexto (CORTE, CORTES, CARNE, CARNES, PECA, PECAS, LINHA). Foram incluídos os testes pedidos. "MORTADELA NOBRE" resulta em Nobre. "CORTE NOBRE" e "CARNES NOBRES" ficam com a marca indeterminada. A mortadela Nobre emitida pela Aurora não vira Aurora, porque o emitente nunca decide a marca.

### CFOPs sem categoria

A tabela de CFOP não foi alterada, porque a decisão sobre cada código é do escritório. O que mudou é a visibilidade. Os CFOPs que a tabela não conhece agora têm código próprio de motivo (`cfop_sem_categoria`), separado do `cfop_nao_venda`, e aparecem em uma lista com a quantidade de itens, uma descrição de exemplo e a chave de uma nota de exemplo. A lista está em `GET /api/contagem/cfops-sem-categoria` e em um quadro novo da página Auditoria de contagem. Os CFOPs 5107, 5108, 5125 e 7127 estão nessa situação e, enquanto não houver decisão, seus itens permanecem fora da conta.

### Preço fora da faixa

O item com preço por quilo fora da faixa continua na conta, como o escritório indicou, e segue recebendo o alerta. A diferença é que agora é possível listar só esses itens, pelo filtro "Somente com alerta" da página e pelo parâmetro `com_alerta` da listagem e da exportação.

### Marca pelo GTIN

A dedução da marca pelo GTIN passou a exigir pelo menos duas notas de compra distintas escrevendo a mesma marca. Duas linhas da mesma nota valem uma nota só. Apenas nota de compra alimenta essa dedução, tanto para o mínimo quanto para o conflito. Se duas compras escrevem marcas diferentes para o mesmo GTIN, a dedução continua anulada. Já a nota que não é compra e escreve outra marca não anula nada, ela mantém a marca da própria descrição e recebe um alerta que cita o GTIN, a marca das compras e a marca escrita. Notas com manifestação de operação negada registrada (seção 3) não entram nesse levantamento. A evidência gravada cita o número de notas e alguns exemplos.

O GTIN-14 de caixa (indicador de 1 a 8) agora é equivalente ao GTIN-13 da unidade. O sistema tira o indicador, recalcula o dígito verificador e compara o resultado, de modo que 27893000018772, 17893000018775 e 7893000018778 resolvem para o mesmo código. Assim, "CARRE SUI CONG IWP PVAR SD" recebe a marca Sadia, com a abreviação SD confirmada pelo GTIN, e a evidência diz "equivalente" quando o código é de caixa. O indicador 9 (quantidade variável) não é derivado e só casa com o código exato. As recusas anteriores continuam valendo, ou seja, faixas 2, 02 e 04 e códigos com quatro ou mais zeros à esquerda.

## 3. Eventos acrescentados

| Grupo | Eventos | Efeito na contagem |
|---|---|---|
| Cancelamento | 110111 e 110112 | A nota fica cancelada e seus itens saem da conta. O 110112 já gravado só passa a cancelar depois de rodado o `reprocessar_campos_auditoria` |
| Operação negada | 210240 (operação não realizada) e 210220 (desconhecimento da operação) | Quando o evento está registrado, os itens da nota saem da conta com o código `operacao_negada`. O papel original do item é preservado e a situação da nota não muda |
| Passagem em posto fiscal | 610500, 610510, 610514, 610550, 610552, 610554 e 510630 | Marca a compra como tendo passado por posto fiscal, o que alimenta o alerta de devolução só no papel |
| Evidência de transporte ou entrega | 610600, 610610, 610614, 110130 e 610130 | Vale como transporte na chave da devolução, enquanto não for anulada |
| Anulação da evidência | 610601, 610611, 610615, 110131 e 610131, respectivamente | Anula a evidência do mesmo documento |
| NF-e referenciada | 410300 | Liga a compra à devolução quando esta não traz `refNFe` utilizável |

Um evento só tem efeito quando foi registrado pela SEFAZ em produção, isto é, com `cStat` 135, 136 ou 155 e `tpAmb` igual a 1. Pedido não homologado e evento de homologação não alteram nota nenhuma.

O pareamento entre evidência e anulação é feito pela chave do documento de transporte (`chCTe` ou `chMDFe`), gravada agora na coluna `chave_documento`. Quando o evento não tem essa chave, o pareamento é por contagem dentro do par, de modo que as anulações valem pelas evidências na mesma quantidade. O alerta de devolução só no papel passou a considerar essa evidência. Se a devolução tem transporte registrado na própria nota ou uma evidência não anulada nos eventos da sua chave, o alerta não é gerado, e quando a evidência vem de evento o alerta cita o evento.

## 4. Respostas às doze perguntas

**1. Qual data define o período?** É a data de emissão (`dhEmi`), gravada com o horário local que vem no XML, normalmente com -03:00, sem conversão para UTC. A devolução conta no ano dela. Uma devolução de janeiro de 2022 sobre compra de dezembro de 2021 desconta em 2022.

**2. Como fica a entrada emitida pelo próprio cliente?** Quando o cliente é o emitente de uma nota de entrada (`tpNF` 0) sem finalidade de devolução, os itens ficam fora, com o motivo "nota de entrada emitida pelo próprio cliente sem finalidade de devolução". O sistema ainda não trata esse tipo de nota como compra, e isso vale também para o produtor rural e para a importação. A proposta é o escritório indicar em que situações essas notas devem contar, para que a regra seja escrita com esse critério.

**3. Como ficam transferência, bonificação e remessa?** Os CFOPs 5152 e 6152 são transferência e ficam fora. O 5910 é bonificação e fica fora. Remessa, demonstração, consignação e industrialização (famílias 59xx e 69xx, fora a bonificação) ficam fora como remessa. Quando o CFOP não consta de nenhuma lista, o item também fica fora e passa a aparecer na lista de CFOPs sem categoria.

**4. E as notas complementares e de ajuste?** Com `finNFe` 2 ou 3 e CFOP de venda, a nota conta como compra ou venda comum e o item recebe o alerta "conferir se a quantidade não repete a da original".

**5. O que acontece com a nota cancelada depois de importada?** O cancelamento posterior tira a nota da conta. O evento é aplicado e o fim do lote dispara o recálculo. Depois desta versão, o 110112 também cancela, e os eventos 210240 e 210220 registrados tiram os itens da conta.

**6. Como o sistema trata a mesma chave importada mais de uma vez?** A chave é única no sistema todo. Repetida em outro lote ou no mesmo caso, ela conta uma vez. Com `nfeProc` ou sem ele, a chave é a mesma, então esse caso está tratado. Em outro caso, a chave é recusada como duplicada, e o segundo caso fica sem a nota. Essa é uma limitação conhecida e ainda não tratada, que fica como proposta para decisão do escritório.

**7. Como o sistema trata filiais?** O caso é identificado pelo CNPJ completo. A nota de uma filial com outro CNPJ gera erro no lote. A devolução emitida por filial do fornecedor, com outro CNPJ, não casa com a compra e o motivo registrado é "outro fornecedor". A raiz do CNPJ ainda não é tratada.

**8. A IA decide o produto de algum item?** Não. A IA sugere e pode propor um produto novo, mas o vínculo do item só vale depois da confirmação humana. O item que nunca foi revisado entra em "Sem produto normalizado" e não no total de um produto. A exceção é a devolução descontada, que herda o produto da compra. A consulta em linguagem natural recebe os produtos revisados e é instruída a filtrar por `produto_canonico_id`, e só usa busca por texto quando nenhum produto corresponde. Agrupar as saídas pelo código de produto do cliente (`cProd`), como faz o levantamento da SEFAZ, ainda não é feito. Fica como proposta.

**9. Como funciona o GTIN?** O GTIN-14 de caixa com indicador de 1 a 8 casa com o GTIN-13 da unidade, com o dígito verificador recalculado. O indicador 9 só casa com o código exato. Os prefixos 2, 02 e 04 e os códigos com quatro ou mais zeros à esquerda são recusados. Para a marca, o mínimo é de duas notas de compra distintas. Só nota de compra com marca diferente anula a dedução, e as demais geram alerta.

**10. Como a devolução é ligada à compra?** Quando não há `refNFe`, o sistema usa o evento 410300 se houver. Sem nenhum dos dois, o item fica fora, com o motivo "devolução sem refNFe". Se a devolução cita várias compras, o desconto é feito em sequência, na ordem das chaves citadas, até o limite de cada item. O que passa do que entrou não é descontado e gera alerta.

**11. O que ocorre com a unidade tributável suspeita?** Nesse padrão, o sistema não confia no `qTrib`. Ele tenta o peso escrito na descrição e, se não achar, deixa o item fora com o motivo (seção 2).

**12. Quanto tempo leva o recálculo?** O recálculo roda em segundo plano (Celery), com uma trava por caso. Ele não trava a tela nem a importação, e um pedido que chega durante a execução reagenda uma nova rodada. Ainda não há tempo medido com dados reais. Para medir, cada recálculo passa a registrar no log do worker a duração e o número de itens, e o resultado da tarefa traz `duracao_segundos`. Nenhuma otimização foi feita antes de haver esse número.

## 5. Decisão que o escritório precisa confirmar

Para a embalagem com número colado maior que 1, como CX12, FD6, PCT10 e UN12, o sistema adotou uma decisão conservadora que não vem do texto do escritório. Quando a descrição traz peso, o item fica fora, com o código `embalagem_com_contador`. A razão é que o número pode ser a quantidade de unidades dentro da caixa, de modo parecido com o "C/12" da descrição, e multiplicar o peso nesse caso poderia errar o total. Com o número 1 (CXA1) ou sem número, vale a regra do peso na descrição.

Diante disso, a pergunta ao escritório é se essa leitura está correta ou se, em algum padrão de unidade, o número deve ser desprezado como acontece com o KG9. Enquanto não houver resposta, esses itens aparecem no quadro de itens fora por motivo.

## 6. Como será a conferência com os XML reais

A conferência seguirá estes passos.

1. Subir os XML do cliente em um caso, com as notas de compra, devolução, venda e os eventos.
2. Aplicar a versão nova e rodar o `reprocessar_campos_auditoria`, que preenche a chave dos eventos de transporte e aplica os cancelamentos 110112 já gravados.
3. Revisar a normalização dos produtos que entram na conferência.
4. Recalcular a contagem do caso.
5. Gerar o pacote de conferência com `pacote_conferencia`, informando o caso, os produtos e o período.
6. Enviar os arquivos ao escritório, para a comparação com a Parte C e com o levantamento da SEFAZ.

O pacote tem quatro arquivos CSV. Os itens dos produtos informados no período, incluindo os que ficaram fora da conta. Todos os itens do período, sem filtro de produto, para pegar o item fora que não tem produto normalizado. O resumo por produto e ano. E os itens fora da conta do caso inteiro, ordenados pelo código do motivo. Os arquivos de itens têm as 42 colunas da exportação da tela, entre elas número da nota, papel, fator em quilos por unidade, código do motivo, chave e nItem da compra casada. O resumo traz entradas brutas, devoluções de compra e vendas em colunas separadas, porque a SEFAZ conta a devolução de compra como saída, e o líquido continua sendo as entradas brutas menos as devoluções. As colunas de entrada, devolução e venda da exportação só são preenchidas na linha do respectivo papel, de modo que a soma de cada coluna bate com o resumo.

Se houver uma planilha externa por item (chave, nItem e quantidade), o script `conferir_contagem` lista os itens que só um dos lados contou e os que divergem na quantidade.

Quando o resultado divergir da Parte C, a divergência será reportada ao escritório com o item e o motivo. A regra não será ajustada para chegar ao número esperado, porque isso esconderia justamente o erro que a conferência existe para achar.

## 7. Pontos que só os XML reais resolvem

Alguns pontos dependem de ver o formato real dos eventos e das notas, e por isso ficaram como hipótese no código.
- A ordem das chaves `chCTe` e `chMDFe` nos eventos 610614 e 610615. O sistema usa a primeira de 44 dígitos que encontra no `detEvento`.
- O caso de um 210240 seguido de um 210200 (confirmação da operação). Hoje a nota fica fora da conta, e o comportamento correto precisa ser decidido a partir dos casos reais.
- Se a passagem em posto fiscal e o transporte devem exigir que o evento esteja registrado. Hoje o alerta de devolução só no papel usa os eventos gravados, sem essa exigência.

## 8. Fase 2: configuração editável

Por fim, a segunda fase é a configuração editável pelo escritório, e começa depois da primeira conferência com os XML reais, para que a configuração parta do que os dados mostrarem. O plano prevê três conjuntos de dados, todos com escopo geral ou por caso, com o caso prevalecendo sobre o geral e o geral sobre o padrão do código. O primeiro é o catálogo de marcas, com aliases e a indicação de palavra comum. O segundo é a categoria de cada CFOP, que sobrepõe a tabela nacional. O terceiro reúne os parâmetros, como a faixa de preço, o mínimo de notas para a marca pelo GTIN e as palavras de contexto da marca comum. A lista de CFOPs sem categoria ganhará um atalho para definir a categoria. Nenhum prazo foi fixado.

## 9. Arquivos principais

| Área | Arquivos |
|---|---|
| Regras da contagem | `app/contagem/conversao.py`, `gtin.py`, `marca.py`, `sentido.py`, `motor.py`, `eventos.py`, `motivos.py` |
| Leitura de eventos | `app/parsers/evento_parser.py`, `app/workers/tasks.py` |
| Banco | `migrations/versions/c7e3a9d1f5b2_papel_motivo_codigo_fator_e_chave_documento.py` |
| API e exportação | `app/api/routes_contagem.py`, `app/relatorios/exportacao_itens.py`, `app/relatorios/resumo_contagem.py` |
| Scripts | `app/scripts/pacote_conferencia.py`, `reprocessar_campos_auditoria.py`, `conferir_contagem.py` |
| Tela | `web/src/paginas/AuditoriaContagem/` |
