# ⚖️ Regras de Negócio

Esta página reúne as regras determinísticas do sistema e tem duas partes:
- **contagem de produtos para auditoria** (implementada): transforma cada item de NF-e na unidade de contagem do produto (quilos por padrão), com origem rastreável;
- **motor de reconciliação** (ainda não implementado): vai consumir essa contagem.

Nenhuma das duas é decidida por IA.

---

# 🧾 Parte 1. Contagem de produtos para auditoria

O objetivo é que o total de cada produto possa ser conferido item a item contra uma contagem feita por fora. Para isso, cada item de nota recebe uma linha em `contagem_itens` com:
- a situação na conta e o papel do item;
- a quantidade convertida e o fator usado, em texto e em número (unidade final por unidade comercial, quilos por unidade comercial quando a contagem é em KG);
- o motivo, quando fica fora, e o código estável do motivo;
- os alertas.

O código fica em `Projeto/app/contagem/`. O cálculo é refeito por caso (`recalcular_contagem`), sempre a partir dos dados brutos do XML.

## Quando a contagem é recalculada

| Gatilho | Onde |
|---|---|
| Fim do processamento de um lote | depois de `aplicar_eventos_pendentes` (`app/workers/tasks.py`) |
| Revisão de normalização (confirmar, rejeitar, corrigir, reatribuir item, transferir canônico) | `app/api/routes_produtos.py` |
| Botão "Recalcular" da página Auditoria de contagem | `POST /api/contagem/recalcular` |
| Script de reprocessamento dos XML antigos | `app/scripts/reprocessar_campos_auditoria.py` |
| Criar, alterar ou desativar uma regra de conversão, confirmar sugestões em lote, mudar a unidade de contagem de um produto | `app/api/routes_quantidade.py` e `app/api/routes_produtos.py`, depois do commit |
| Depois do deploy que introduziu a normalização de quantidade | registro de reprocessamento `recontagem_normalizacao_quantidade_2026_11`, que enfileira o recálculo de todos os casos |

O recálculo é idempotente: apaga e regrava as linhas do caso numa transação. Ele também não depende da ordem de importação, porque a devolução pode chegar antes da compra. Cada recálculo registra no log do worker a duração e o número de itens, e o resultado da tarefa traz `duracao_segundos`.

Uma trava Redis por caso impede duas execuções ao mesmo tempo. Um pedido que chega durante uma execução marca o caso para rodar de novo. Uma falha fica registrada e aparece no resumo (`ultima_falha`).

## Sentido da nota e papel de cada item

A SEFAZ entrega como "entrada" toda nota em que o cliente é destinatário. O sentido real da mercadoria é dado pelo `tpNF`, do ponto de vista de quem emitiu: 0 é entrada no emitente, 1 é saída do emitente. O `finNFe` 4 indica devolução. A classificação (`app/contagem/sentido.py`) combina esses campos com o CFOP do item.

| Nota | Condição | Papel | Na conta de compras |
|---|---|---|---|
| Qualquer | cancelada | fora | não entra |
| Qualquer | destinatário registrou operação não realizada (210240) ou desconhecimento da operação (210220) | fora, com o papel original preservado | não entra, código `operacao_negada` |
| Cliente destinatário | tpNF 1, CFOP de venda | compra | entra (bruto) |
| Cliente destinatário | tpNF 0, finNFe 4 (o fornecedor documenta a mercadoria voltando) | devolução ao fornecedor | desconta da compra citada |
| Cliente destinatário | tpNF 1, finNFe 4 (emitida por um comprador do cliente) | devolução de cliente do cliente | não entra (desfaz uma venda, não uma compra) |
| Cliente destinatário | tpNF 1 com CFOP de bonificação, transferência ou remessa | fora | não entra, com o motivo |
| Cliente destinatário | tpNF 0 sem finalidade de devolução | fora | não entra, com o motivo |
| Cliente emitente | tpNF 1, finNFe 4 (devolução emitida pelo próprio cliente) | devolução ao fornecedor | desconta da compra citada |
| Cliente emitente | tpNF 0, finNFe 4 | devolução de venda | não entra |
| Cliente emitente | tpNF 1, CFOP de venda | venda | registrada como "saiu" |

Notas importadas antes desses campos existirem têm `tpNF` e `finNFe` derivados do CFOP e recebem o alerta "derivados do CFOP". A regra de derivação é:
- 1º dígito 1, 2 ou 3: entrada;
- 1º dígito 5, 6 ou 7: saída;
- CFOP de devolução: finNFe 4.

Rodar o script de reprocessamento resolve. Nota complementar ou de ajuste (finNFe 2 ou 3) com CFOP de venda continua contando, mas recebe alerta para conferir se a quantidade não repete a da nota original.

A nota de entrada emitida pelo próprio cliente sem finalidade de devolução fica fora. Produtor rural e importação ainda não são tratados como compra.

Cada linha de `contagem_itens` grava o papel do item (compra, devolução ao fornecedor, devolução de venda, venda ou fora). Na nota tirada da conta por operação negada, o papel gravado é o que o item teria sem a manifestação, e só a situação passa a "fora".

### Tabela de CFOP

Fica em `app/contagem/cfop.py` e **deve ser revisada pelo escritório**. Um CFOP fora de todas as listas nunca entra por omissão. Ele fica fora da conta, com o motivo.

| Categoria | CFOPs |
|---|---|
| Venda | 5101-5106, 5109-5124, 5401-5405, 6101-6125, 6401-6405, 7101-7106 |
| Devolução | 1201-1210, 1410-1411, 1553, 1660-1662, 2201-2210, 2410-2411, 5201-5210, 5410-5413, 5553, 5556, 5660-5662, 6201-6210, 6410-6413, 6553, 6556, 6660-6662 |
| Bonificação | 1910, 2910, 5910, 6910 |
| Transferência | 1151-1154, 2151-2154, 5151-5156, 6151-6156 |
| Remessa | demais 19xx, 29xx, 59xx e 69xx |

Ponto em aberto: 5107, 5108, 5125 e 7127 não foram classificados e hoje ficam fora. Todo CFOP fora das listas recebe o código de motivo `cfop_sem_categoria`, separado do `cfop_nao_venda`, e aparece em `GET /api/contagem/cfops-sem-categoria` (CFOP, número de itens, descrição e chave de exemplo) e no quadro "CFOPs sem categoria" da página Auditoria de contagem. A lista só informa, e a decisão sobre cada código é do escritório.

## Eventos que afetam a contagem

Os conjuntos de códigos ficam em `app/contagem/eventos.py` e são nacionais, sem nada específico de cliente. Um evento só tem efeito quando foi registrado pela SEFAZ em produção, ou seja, com `cStat` 135, 136 ou 155 e `tpAmb` igual a 1.

| Grupo | Eventos | Efeito |
|---|---|---|
| Cancelamento | 110111 e 110112 | A nota fica cancelada e sai da conta. O 110112 já gravado antes desta regra só passa a cancelar depois do `reprocessar_campos_auditoria` |
| Operação negada | 210240 e 210220 | Os itens saem da conta (`operacao_negada`), com a situação da nota inalterada |
| Passagem em posto fiscal | 610500, 610510, 610514, 610550, 610552, 610554 e 510630 | Marca a compra como tendo passado por posto fiscal |
| Evidência de transporte ou entrega | 610600, 610610, 610614, 110130 e 610130 | Conta como transporte da chave, enquanto não for anulada |
| Anulação da evidência | 610601, 610611, 610615, 110131 e 610131 | Anula a evidência do par: 610600 pelo 610601, 610610 pelo 610611, 610614 pelo 610615, 110130 pelo 110131 e 610130 pelo 610131 |
| NF-e referenciada | 410300 | Liga a compra à devolução, pela tag `chNFeRefte` |

A anulação cancela a evidência do mesmo documento de transporte, comparando a chave `chCTe` ou `chMDFe` gravada em `eventos_nfe.chave_documento`. Para o evento sem essa chave, o pareamento é por contagem dentro do par, e as anulações valem pelas evidências na mesma quantidade. Uma anulação com chave que não casa com nenhuma evidência com chave só pode parear com evidência sem chave.

Pontos que só os XML reais resolvem: a ordem de `chCTe` e `chMDFe` nos eventos 610614 e 610615, o caso de um 210240 seguido de um 210200 (hoje a nota fica fora) e se a passagem e o transporte devem exigir evento registrado (hoje não exigem).

## Devoluções

Uma devolução só é descontada quando cita em `refNFe` uma compra do cliente que entrou na conta, emitida pelo **mesmo fornecedor**. Sem `refNFe` utilizável, vale o evento "NF-e Referenciada" (410300) registrado na compra cuja chave referenciadora (tag `chNFeRefte`) é a da devolução. Sem nenhum dos dois, o item fica fora com o motivo "devolução sem refNFe" (`devolucao_sem_refnfe`).

Dentro da compra, o item devolvido é casado pelo primeiro critério que encontrar, nesta ordem:
1. produto normalizado;
2. GTIN válido;
3. código do produto, só quando a devolução foi emitida pelo fornecedor (que usa a mesma tabela de códigos);
4. descrição normalizada.

Se os dois itens já têm produto normalizado e eles são diferentes, não há casamento: a revisão humana prevalece. Para o GTIN valem as regras da seção "Marca", de modo que o GTIN-14 de caixa (indicador 1 a 8) casa com o GTIN-13 da unidade.

Quando a devolução cita várias compras, o desconto é feito em sequência, na ordem das chaves citadas, até o limite de cada item. O desconto acumulado de um item de compra nunca passa do que entrou por ele, e o excedente fica registrado em alerta, sem ser descontado. A devolução conta **na data dela**: uma devolução de 2022 sobre compra de 2021 aparece no ano de 2022. No resumo, o devolvido é atribuído ao produto da compra, mesmo que a devolução ainda não tenha sido normalizada.

Uma devolução sem compra correspondente fica fora (`devolucao_sem_compra`), e o motivo distingue três casos:
- compra citada não importada;
- compra importada, mas fora da conta;
- compra de outro fornecedor.

Quando a compra existe e nenhum item dela corresponde, o código é `devolucao_sem_item`, ou `devolucao_canonico_diferente` se a causa for o produto normalizado diferente.

Se a compra devolvida passou por posto fiscal (eventos de passagem da seção "Eventos que afetam a contagem") e a devolução não tem transporte, o item recebe o alerta "possível devolução só no papel". Há transporte quando a nota da devolução o registra (`tem_transporte`) ou quando existe, na chave da devolução, uma passagem ou uma evidência de transporte ou entrega que não foi anulada. Se a evidência vem de evento, o alerta cita o evento.

No resumo e na exportação, a devolução de compra é mostrada em coluna própria, separada das entradas brutas e das vendas, porque o levantamento da SEFAZ conta a devolução de compra como saída. O líquido continua sendo as entradas brutas menos as devoluções de compra.

## Conversão de unidade

Unidades diferentes nunca são somadas. Cada produto normalizado tem uma **unidade de contagem** (KG, PCT, UN ou CX, sendo KG o padrão) e cada item é convertido para ela por uma regra explícita e rastreável (`app/contagem/conversao.py`, função `converter_item`). A unidade resultante fica em `unidade_final`, e o fator passa a ser "unidade final por unidade comercial": quilos por unidade comercial quando a contagem é em KG, pacotes por unidade comercial quando é em PCT, e assim por diante. Item sem produto normalizado conta em KG.

### Conversão automática

Com a unidade de contagem em KG, o item vira quilos pela primeira regra que servir, nesta ordem:

1. `uCom` já é quilo: usa `qCom`.
2. `uTrib` é quilo e `qTrib` é positivo: usa `qTrib`. Exceção, a **tributável suspeita**: `uCom` é embalagem, `uTrib` é quilo e `qTrib` é igual a `qCom` (por exemplo, 50 caixas tributadas como 50 quilos). Nesse padrão o sistema não confia no `qTrib` e passa para a regra 3.
3. `uCom` é embalagem (caixa, pacote, fardo, unidade, saco, balde) e a descrição traz o peso: `qCom` vezes o peso. Exemplos:
   - "CX C/20 KG" e "CX.15KG";
   - "CX 4PCT 18KG": 18 kg por caixa, ou 4,5 kg por pacote se `uCom` for pacote;
   - "6X1KG" e "500G".
4. Nenhuma das anteriores: o item fica **fora da conta** e entra na fila de normalização de quantidade (seção adiante), com o motivo. Nunca é somado como se fosse quilo. Na tributável suspeita sem peso na descrição, o código original da conversão é `utrib_suspeita`.

Descrições ambíguas também ficam fora: pesos conflitantes, ou "CX C/4" (quatro peças de peso desconhecido). O fator usado fica registrado em texto legível, como "50 CX x 20 kg, peso da caixa na descrição", e também em número. A coluna `origem_fator` diz de onde ele veio: `uCom`, `uTrib`, `descricao`, `regra` ou `unidade_igual`.

Quando a unidade de contagem do produto é PCT, UN ou CX, a conversão automática é mais estreita. Só vale a `uCom` da mesma família da unidade de contagem, sem número colado maior que 1, com fator 1 e origem `unidade_igual`. As famílias são PCT, PC, PCTE e PACOTE para PCT, UN, UND, UNID e UNIDADE para UN, e CX, CXA e CAIXA para CX. Qualquer outra unidade, inclusive um item em KG de um produto contado em PCT, fica fora com o código original `unidade_diferente_da_contagem`.

### Unidade com dígitos colados

Quando a unidade é uma família conhecida seguida só de dígitos, vale a família, e os dígitos são descartados. Eles nunca viram peso nem quantidade.

| Unidade | Tratamento |
|---|---|
| KG, KGS, KGM, QUILO ou KILO mais dígitos (KG9, KG0001, KG1) | quilo |
| K mais dígitos (K12) | não é quilo |
| Embalagem com o número 1 (CXA1, CX1) ou sem número | regra 3, com o peso da descrição |
| Embalagem com número maior que 1 (CX12, FD6, PCT10, UN12) e peso na descrição | fora, na fila, com código original `embalagem_com_contador` |
| Família desconhecida (GFA9) | fora, na fila, com código original `unidade_sem_conversao` |
| CX20 sem peso na descrição | fora, na fila, com código original `unidade_sem_conversao` |
| G, GR, L e LT (com ou sem dígitos) | só normalizadas, sem conversão de grama nem de litro |

Duas decisões convivem aqui, e o escritório ainda precisa se pronunciar sobre a primeira.

A primeira é o **número colado maior que 1 com peso na descrição** (FD10 com "1KG", por exemplo). O número colado pode ser a quantidade de unidades por fardo, como o "C/12" de uma descrição, e multiplicar o peso nesse caso poderia errar o total, de modo que o item continua fora da conta, como antes. A diferença é que agora ele vai para a fila com uma sugestão, e uma regra criada por uma pessoa o resolve. A leitura padrão (n vezes o peso, ou o peso como total do fardo) não é automática e está em aberto, como se vê em [`pendencias.md`](../normalizacao/pendencias.md).

A segunda é a **embalagem sem número colado com peso único na descrição** (FD ou CX com "1KG"). Esse caso mantém o comportamento anterior e converte automaticamente, por decisão do escritório.

### Unidade de contagem por produto

A unidade de contagem é escolhida por produto, na aba de produtos canônicos da tela de Produtos, e só um administrador a altera (`PATCH /api/produtos/canonicos/{id}`, 403 para os demais). Cada mudança grava o log `unidade_contagem_alterada` e dispara o recálculo do caso. A mudança é recusada com 409 enquanto o produto tiver regra ativa de produto cujo alvo seja outra unidade, que precisa ser desativada ou alterada antes.

Um macarrão vendido em fardos de dez pacotes, por exemplo, pode ser contado em PCT. Nesse caso uma regra de produto para a família FD, com dez unidades por embalagem e alvo PCT, converte cada fardo em dez pacotes, e o item já em PCT entra com fator 1.

### Regras de conversão criadas por pessoas

Quando a conversão automática não resolve, ou resolve de um jeito que o escritório não aceita, uma pessoa cria uma **regra de conversão** (tabela `regras_conversao`). A regra é entrada do recálculo, como o vínculo humano de produto, e a contagem continua derivada. Nenhum dado do XML é alterado. A regra só é criada por uma pessoa, nunca pela IA nem por sinal automático.

Há três níveis, conforme o alcance:

| Escopo | Vale para | Chave de casamento |
|---|---|---|
| `item` | um item específico | o próprio item |
| `produto_unidade` | os itens de um produto normalizado | produto, família da `uCom` (FD, CX, PCT, KG...) e contador compatível |
| `caso_unidade` | os itens do caso | família da `uCom` e contador compatível, só para o que a conversão automática deixa fora |

A precedência, por item, é esta:

1. regra ativa de escopo `item` do próprio item;
2. regra ativa `produto_unidade` do produto do item (entre as compatíveis, a de contador exato vence a de contador qualquer ou sem contador, e o empate vai para o maior id, a mais recente);
3. conversão automática;
4. regra ativa `caso_unidade`, consultada só se a conversão automática deixou o item fora, de modo que nunca sobrepõe uma conversão automática. Ela não vale para `campos_trib_ausentes`, que pede o reprocessamento dos campos de auditoria e não a fila. Só concorrem as regras de caso cujo alvo é a unidade de contagem do item;
5. fora da conta, na fila.

Uma regra de item ou de produto que casa com o item mas não consegue calcular, ou cujo alvo difere da unidade de contagem do produto, deixa o item fora com o código `regra_nao_aplicavel`, citando o id da regra, e não cai para o nível de baixo. Já a regra de caso que não calcula simplesmente não casa, e o item segue para a fila com o código e a sugestão que já teria.

O fator de uma regra é "unidade alvo por unidade comercial", calculado assim:

- `n` é o contador colado na unidade quando a regra usa o contador (`usar_contador`, FD10 vale 10), ou as unidades por embalagem informadas, ou 1;
- com alvo KG, o fator é `n` vezes o peso, que vem do campo de peso fixo ou da descrição (`origem_peso`). Com `uCom` já em quilo o fator é 1;
- com alvo PCT, UN ou CX, o fator é `n`. Se a `uCom` é quilo, o fator é 1 dividido pelo peso do pacote, que é obrigatório;
- o peso lido da descrição só vale quando é único e claro. Pesos conflitantes tornam a regra não aplicável, e o texto "n X peso" cujo n difere do `n` da regra também (ambíguo), exceto com `uCom` em quilo, em que o n não entra na conta.

A regra que usa o contador só casa com contador colado maior que 1. Sem contador, ou com contador 1, ela não casa e o item segue para o nível seguinte, em vez de virar `regra_nao_aplicavel` e esconder a conversão atual. A combinação de `usar_contador` com contador exato 1 é recusada na criação, porque nunca casaria. O contador de uma regra pode ser `qualquer`, `sem` (só unidade sem dígitos ou com 1) ou `exato`.

As regras **nunca são apagadas**, só desativadas. Alterar uma regra é desativar a antiga e criar a nova, com `substitui_regra_id`, na mesma transação. Criar, alterar e desativar gravam, respectivamente, os logs de auditoria `regra_conversao_criada`, `regra_conversao_alterada` e `regra_conversao_desativada`, e cada escrita dispara o recálculo do caso depois do commit. Uma regra idêntica a outra já ativa no caso é recusada com 409. A regra vale só para o caso em que foi criada, e um escopo geral, para todos os casos do cliente, ainda não existe.

### Fila de normalização de quantidade

O item que a conversão não resolveu fica fora da conta e vai para a fila, com um destes códigos de motivo:

- `quantidade_com_sugestao`: aguarda normalização, e o sistema tem uma sugestão de confiança média;
- `quantidade_sem_sugestao`: aguarda normalização, sem sugestão ou com sugestão de confiança baixa, que traz só a evidência;
- `regra_nao_aplicavel`: uma regra casou, mas não dá para calcular.

O código original da conversão (`unidade_sem_conversao`, `utrib_suspeita`, `embalagem_com_contador`, `unidade_diferente_da_contagem`) não se perde, porque é gravado em `motivo_conversao`. O `campos_trib_ausentes` continua como motivo próprio, porque aponta para o reprocessamento e não para a fila.

Os itens da fila são agrupados por assinatura (família da unidade comercial, contador colado, peso lido da descrição, produto normalizado), de modo que uma decisão sobre o grupo resolve todos os seus itens.

### Sinais automáticos e confiança

A confiança "alta" é reservada ao que já é automático (`uCom` em quilo, `uTrib` em quilo confiável, peso na descrição sem contador colado maior que 1) e ao fator vindo de regra criada por uma pessoa. Os sinais abaixo só rodam para itens que terminaram fora por conversão e **nunca aplicam o fator**. O item continua fora, e a sugestão apenas pré-preenche a fila, com confiança no máximo média. Cada sugestão traz uma evidência em texto legível (`app/contagem/sinais_quantidade.py`).

| Sinal | O que observa |
|---|---|
| S1, `qTrib` sobre `qCom` | `uTrib` da família UN ou PCT com `qTrib/qCom` inteiro k maior que 1. Se a unidade de contagem é a mesma família do `uTrib`, o fator é k. Em KG, com peso único na descrição, é k vezes o peso. A tributável suspeita nunca vira sinal |
| S2, contador colado | `uCom` de embalagem com contador colado maior que 1 e peso na descrição, contagem em KG: duas hipóteses, n vezes o peso e o peso como total da embalagem |
| S3, GTIN-14 de caixa | indicador de 1 a 8: só evidência textual de que a unidade comercial é uma embalagem, que favorece n vezes o peso no texto. Não decide nem muda a confiança |
| S4, histórico do caso | outros itens do mesmo caso já resolvidos, com o mesmo GTIN válido ou o mesmo produto, a mesma família de `uCom` e o mesmo contador. Todos com o mesmo fator, a sugestão é média. Fatores conflitantes, ou divergentes dos dados do item, dão confiança baixa |
| S5, preço | desempata hipóteses concorrentes de S1 e S2 |

A ordem de prioridade é S4, depois o desempate por preço (S5) sobre S1 e S2, depois a hipótese única de S1 (média), e por fim a baixa, sem fator. Sinais divergentes dão confiança baixa.

O **preço só escolhe qual hipótese vira a sugestão e nunca aplica nada**. A referência é a mediana do preço por unidade de contagem dos itens já resolvidos e que entraram, do mesmo produto (sem produto, o mesmo GTIN, e sem GTIN, a mesma descrição normalizada), com pelo menos dois itens. O preço de cada hipótese é `vProd` dividido por `qCom` vezes o fator. A hipótese é "clara" quando exatamente uma cai dentro da faixa da conferência de preço (de um terço a três vezes a mediana, a mesma do alerta). Sendo clara, a sugestão é média. Não sendo, ou sem referência, é baixa, com as hipóteses e os preços na evidência.

### Prévia, confirmação em lote e tela

A tela da fila fica em `/casos/:casoId/auditoria-contagem/quantidade`, aberta pelo botão "Normalização de quantidade" da página Auditoria de contagem (React, `web/src/paginas/NormalizacaoQuantidade/`). Ela traz o filtro por confiança da sugestão e por produto, a tabela de grupos (itens, notas, impacto em R$ e em kg, exemplos e sugestão com a evidência, ordenada pelo maior impacto em R$), o detalhe dos itens de cada grupo e a lista de regras do caso. O administrador vê Confirmar (quando há sugestão única), Corrigir ou Criar regra em cada grupo, e Alterar e Desfazer em cada regra ativa. Quem não é administrador vê "Simular regra" e só consegue gerar a prévia.

A **prévia** calcula o caso em memória, com as regras ativas mais a regra proposta (e sem a regra que ela substitui, numa alteração), e compara com a contagem gravada. Não escreve nada no banco. Devolve os itens que mudam de situação ou de quantidade, de e para, e os totais por produto e unidade antes e depois. A tela só habilita "Gravar regra" depois de gerada a prévia. Como a comparação é com a contagem gravada, a resposta traz um aviso quando o caso tem recálculo em andamento ou pendente, ou quando o último recálculo falhou.

A **confirmação em lote** transforma em regras as sugestões de confiança média dos grupos informados, até 50 grupos e 500 itens por chamada. O grupo com produto vira uma única regra `produto_unidade`, e o grupo sem produto vira uma regra `item` por item. Cada regra é conferida com o cálculo antes de gravar e precisa reproduzir o fator sugerido em todos os itens do grupo. Grupo de sugestão mista, de confiança baixa, que saiu da fila, ou cuja regra de produto sobreporia itens de fora do grupo, é devolvido na lista de ignorados com o motivo. Na tela, o botão "Confirmar médias desta página" envia só os grupos da página atual.

| Rota (`/api/contagem`) | Para que serve | Quem usa |
|---|---|---|
| `GET /quantidade/pendentes` | grupos da fila, com filtros `confianca` e `produto_canonico_id` | usuário ativo |
| `GET /quantidade/grupo/itens` | itens de um grupo, para inspeção | usuário ativo |
| `GET /regras` | regras do caso, com filtro `ativas` | usuário ativo |
| `POST /regras/previa` | prévia de uma regra ou de uma alteração, sem gravar | usuário ativo |
| `POST /regras` | cria uma regra | administrador |
| `POST /regras/{id}/alterar` | desativa a regra e cria a sucessora | administrador |
| `POST /regras/{id}/desativar` | desfaz a regra (desativa) | administrador |
| `POST /quantidade/confirmar-lote` | confirma as sugestões médias dos grupos | administrador |

Não há controle de acesso por caso, como no restante do sistema.

### Devolução na unidade da compra

A devolução ao fornecedor nunca desconta de uma compra em outra unidade. Depois do casamento com a compra, se a unidade final da devolução difere da compra casada, ou se a conversão própria da devolução falhou, ela é reconvertida com a unidade de contagem e as regras do produto da compra, e um alerta registra a reconversão. Se ainda assim não for possível, o item fica fora com o código `devolucao_unidade_diferente`. Quando a devolução cai na fila de quantidade, o produto considerado é o da compra casada, para ela aparecer no total parcial e no aviso.

### Conferência do preço

A conferência pelo preço compara o preço por unidade de cada item com a mediana dos outros itens do mesmo produto e da mesma unidade final, e só roda se houver pelo menos dois outros. Fora da faixa entre um terço e três vezes a mediana, o item recebe alerta e **continua na conta**: o alerta existe para a revisão humana encontrar um fator errado. Com unidade final diferente de KG, o texto do alerta traz o preço por unidade (`/PCT`, `/UN` ou `/CX`) no lugar de `/kg`. Os itens com alerta podem ser listados e exportados pelo filtro `com_alerta`.

## Marca

A marca é decidida por regra fixa (`app/contagem/marca.py`), antes da normalização. O modelo de IA recebe a marca pronta e não pode trocá-la. A ordem é:

1. **Marca escrita na descrição**, casada por palavras inteiras e em qualquer posição: "LINGUICA DE CARNE SUINA - AURORA - 5KG - CHURRASCO" é Aurora. Duas marcas diferentes na mesma descrição deixam a marca indeterminada.
2. **GTIN completo e válido igual ao de itens de compra que escrevem a marca**, em pelo menos duas notas de compra distintas. Por exemplo, "FRG IND LINGUICA 5 KG" tem o mesmo GTIN de "LINGUICA DE FRANGO AURORA 5KG". Duas linhas da mesma nota valem uma nota só. A evidência registra o número de notas e exemplos, e diz "equivalente" quando o GTIN é de caixa.
3. **Indeterminada** nos demais casos, com a explicação.

Só nota de compra alimenta a dedução pelo GTIN, tanto para o mínimo quanto para o conflito. Se duas compras escrevem marcas diferentes para o mesmo GTIN, a dedução é anulada. Nota que não é compra e escreve outra marca não anula nada, mantém a marca da própria descrição e recebe um alerta que cita o GTIN, a marca das compras e a marca escrita. Notas com 210240 ou 210220 registrados não entram no levantamento. O mínimo de duas notas é um parâmetro do código (`MINIMO_NOTAS_MARCA_GTIN`).

**NOBRE** só vale como marca quando aparece como palavra inteira, sem plural, e quando a palavra anterior não é de contexto (CORTE, CORTES, CARNE, CARNES, PECA, PECAS, LINHA). "MORTADELA NOBRE" é Nobre, e "CORTE NOBRE" e "CARNES NOBRES" ficam indeterminadas.

Não são usados para decidir a marca:
- o emitente: a Cooperativa Central Aurora vende Aurora, Nobre, Peperi e outras;
- o prefixo GS1 do GTIN: a BRF usa o mesmo para Sadia e Perdigão;
- abreviações ambíguas ("PD", "SD"), a menos que o GTIN confirme.

Códigos internos (quatro ou mais zeros à esquerda, faixas 2, 02 e 04) não contam como GTIN. O GTIN-14 de caixa com indicador de 1 a 8 é convertido no GTIN-13 do produto, com o dígito verificador recalculado, e as recusas valem sobre o código derivado. Assim 27893000018772, 17893000018775 e 7893000018778 resolvem para o mesmo código. O indicador 9 (quantidade variável) não é derivado e só casa com o código exato. A lista de marcas conhecidas é curada pelo escritório, e uma marca ausente dela fica indeterminada, o que é seguro.

## Nome canônico

O produto normalizado é produto mais marca ("Linguiça Calabresa Nutribras"), sem tamanho de embalagem, peso ou quantidade por caixa. A embalagem já é tratada pela conversão de unidade, e colocá-la no nome dividiria o mesmo produto em vários. Item com marca indeterminada só casa com produto sem marca.

O script `app/scripts/propor_fusao_canonicos.py` lista os canônicos antigos que diferem só pelo tamanho. A fusão é feita por uma pessoa, pela tela de produtos.

## Exportação e conferência

A exportação sai em CSV ou XLSX, pela página "Auditoria de contagem" ou por `GET /api/contagem/itens/exportar`. Cada linha é um item, com 51 colunas (`COLUNAS` em `app/relatorios/exportacao_itens.py`):
- chave, número da nota, nItem, emitente e datas;
- tpNF, finNFe, CFOP e chaves citadas;
- os dados do XML como vieram;
- produto efetivo, marca e a origem da marca;
- quantidade convertida, fator (em texto e em unidade final por unidade comercial), papel, situação, código do motivo, motivo e alertas;
- entrada, devolução de compra e venda na unidade final (títulos "(unidade final)"), cada uma preenchida só na linha do seu papel, de modo que a soma de cada coluna bate com o resumo **por unidade**, já que o resumo separa cada produto por unidade final;
- chave e nItem da compra casada, em colunas separadas;
- as nove colunas da normalização de quantidade: origem do fator, id e escopo da regra aplicada, motivo da conversão (o código original), fator, unidade e confiança sugeridos, evidência da sugestão e unidade de contagem do produto.

Os filtros da listagem e da exportação são caso, CNPJ do cliente, período pela data de emissão, sentido, situação, um ou vários produtos e `com_alerta`.

O resumo (`GET /api/contagem/resumo`, `app/relatorios/resumo_contagem.py`) traz, por produto, unidade e ano, as entradas brutas, as devoluções de compra, as vendas e o líquido. Cada linha de produto traz também `itens_aguardando_quantidade` (o mesmo número em todas as linhas do produto, no mesmo filtro) e `total_parcial`, verdadeiro quando há itens do produto na fila de normalização de quantidade. A resposta traz ainda a soma `itens_aguardando_quantidade`. A tela mostra o aviso "N itens fora da conta aguardando normalização de quantidade", com o link para a fila filtrada pelo produto, e marca o líquido como parcial. Duas listas completam a tela de auditoria: `GET /api/contagem/cfops-sem-categoria` e `GET /api/contagem/fora-por-motivo`, esta com os itens fora do caso inteiro agrupados pelo código do motivo.

As fontes de uma resposta da consulta em linguagem natural podem ser exportadas com as mesmas colunas.

O script `app/scripts/conferir_contagem.py` compara a contagem com um CSV externo (chave, nItem, quantidade em kg). Ele lista os itens que só um dos lados contou e os que divergem na quantidade, com a `unidade_final` do sistema em toda linha. O item que o sistema conta em outra unidade que não KG não é comparado com a quantidade externa e sai numa lista própria, "outra unidade".

O script `app/scripts/pacote_conferencia.py` gera, numa pasta, os quatro CSVs da conferência com uma contagem de fora: `itens_produtos.csv` (itens dos produtos informados no período, inclusive os fora da conta), `itens_periodo.csv` (todos os itens do período, sem filtro de produto), `resumo_produto_ano.csv` e `itens_fora_por_motivo.csv` (itens fora do caso inteiro). Só lê, e a contagem precisa estar calculada.

## Códigos de motivo

Todo item fora da conta traz um código estável em `contagem_itens.motivo_codigo` (`app/contagem/motivos.py`), usado para agrupar. O texto do motivo muda com o item, e o código não muda.

| Código | Quando |
|---|---|
| `nota_cancelada` | nota cancelada |
| `operacao_negada` | 210240 ou 210220 registrado |
| `campos_trib_ausentes` | embalagem com `uTrib` e `qTrib` nulos, nota importada antes dessas colunas: pede o `reprocessar_campos_auditoria`, e a regra de caso não vale |
| `quantidade_com_sugestao` | aguardando normalização de quantidade, com sugestão de confiança média |
| `quantidade_sem_sugestao` | aguardando normalização de quantidade, sem sugestão ou com confiança baixa |
| `regra_nao_aplicavel` | uma regra de conversão casou com o item, mas não dá para calcular (ou o alvo difere da unidade de contagem) |
| `devolucao_unidade_diferente` | a devolução não pôde ser convertida na unidade da compra casada |
| `unidade_sem_conversao`, `utrib_suspeita`, `embalagem_com_contador` | códigos antigos de conversão, hoje só em linhas calculadas antes da fila. Nas novas, o código original vai em `motivo_conversao` |
| `tpnf_ausente`, `tpnf_inesperado`, `tipo_nota_desconhecido` | sentido da nota não decidido |
| `cfop_nao_venda`, `cfop_sem_categoria` | CFOP que não é venda, ou fora da tabela |
| `bonificacao`, `transferencia`, `remessa` | categoria do CFOP |
| `devolucao_de_cliente` | devolução que desfaz uma venda |
| `entrada_do_fornecedor_sem_devolucao`, `entrada_propria_sem_devolucao` | nota de entrada sem finalidade de devolução |
| `devolucao_sem_refnfe`, `devolucao_sem_compra`, `devolucao_sem_item`, `devolucao_canonico_diferente` | devolução que não encontrou compra para descontar |

O código `unidade_diferente_da_contagem` (produto contado em PCT, UN ou CX e item em outra unidade) também existe em `app/contagem/motivos.py`, mas aparece só em `motivo_conversao`, porque o item vai para a fila com um dos três códigos de quantidade. O mesmo vale para os três códigos antigos de conversão. Os três códigos de quantidade formam o conjunto `CODIGOS_AGUARDANDO_QUANTIDADE`, que alimenta a fila, o aviso do resumo e o aviso da consulta.

As linhas calculadas antes da existência da coluna ficam sem código até o próximo recálculo do caso.

## Consulta em linguagem natural

O número da resposta sempre vem do banco. Além disso:
- a consulta não pode somar quantidades sem agrupar ou filtrar pela unidade (`app/core/regras_consulta.py` recusa com 422);
- a resposta traz a unidade de cada parcela;
- para quilos de compras, o modelo é orientado a usar `contagem_itens` (bruto, devolvido e líquido), cujas colunas `papel`, `motivo_codigo` e `fator` também estão no esquema que ele recebe. O esquema traz ainda `produtos_canonicos.unidade_contagem` e, em `contagem_itens`, `origem_fator`, `motivo_conversao`, `fator_sugerido` e `confianca_sugestao`. O modelo é instruído de que a quantidade está na unidade de contagem do produto (KG, PCT, UN ou CX, em `unidade_final`), de que os três códigos da fila são itens fora da conta aguardando regra, e de que a sugestão nunca entra na conta;
- quando a consulta lê `contagem_itens` ou `itens_nota`, a resposta traz `aviso_quantidade` (`texto`, `itens_aguardando_quantidade` e `produto_canonico_ids`) com o número de itens da fila dos produtos consultados, ou do caso inteiro quando a consulta não filtra produto. O aviso só informa e nunca muda o SQL. Vale com qualquer opção de notas canceladas, porque os itens da fila são de notas autorizadas. A tela da consulta mostra o aviso com o link para a fila.

---

# 🔁 Parte 2. Motor de reconciliação


Esta página detalha as regras de negócio do **motor de reconciliação**: quando ele roda, como calcula o saldo entrada/saída por produto, quais critérios disparam um achado, o que exatamente é gravado, e como o sistema lida com recálculo ao longo do tempo. É a peça mais sensível do sistema, já que seu resultado pode virar argumento de defesa jurídica — por isso toda regra aqui é **determinística e explicável**, nunca decidida por IA (ver [Arquitetura](../arquitetura/arquitetura.md)).

---

## 🎯 Escopo e Pré-condição

O motor de reconciliação **não roda sobre dados brutos**. Ele depende de duas coisas já resolvidas antes:

1. **Normalização de produtos concluída e aprovada** — os itens precisam estar vinculados a um `produto_canonico` com status `aprovado`. Rodar reconciliação sobre produtos ainda não normalizados misturaria variações de escrita do mesmo produto como se fossem produtos diferentes, invalidando o cálculo.
2. **Escopo de caso/cliente** — o motor roda sempre **por caso/cliente**, isolado. Nunca cruza dados de clientes diferentes.

---

## ⏱️ Quando o Motor Roda

| Gatilho | Descrição |
|---|---|
| **Sob demanda** | Advogado aciona manualmente "reconciliar" após revisar as sugestões de normalização de um caso. |
| **Automático incremental** | Um novo lote de XMLs aprovado para um caso que já possui reconciliação prévia dispara recálculo automático dos produtos afetados. |

> O motor processa **por `produto_canonico`**, não a nota inteira de uma vez — cada produto tem seu próprio histórico de saldo.

---

## 🧮 Algoritmo de Cálculo de Saldo

Para cada `produto_canonico` dentro de um caso:

1. **Busca** todos os itens ligados àquele produto canônico (via `itens.produto_canonico_id`), trazendo tipo da nota (entrada/saída), data de emissão, quantidade e chave de acesso.
2. **Ordena cronologicamente** por data de emissão.
3. **Calcula saldo corrente** (running balance), como um extrato:

```
saldo = 0
para cada movimento (ordenado por data):
    se tipo == "entrada": saldo += quantidade
    se tipo == "saída":   saldo -= quantidade
    guarda saldo_apos_movimento
```

O histórico de saldo após cada movimento é o que alimenta as regras de sinalização abaixo.

---

## 🚩 Regras de Sinalização (Critérios de Achado)

| Regra | Condição | Tipo de achado | Severidade sugerida |
|---|---|---|---|
| Saldo negativo pontual | Em algum momento do histórico, `saldo < 0` | `venda_sem_estoque` | Alta |
| Produto só tem saída | Existem itens de saída para o produto canônico, mas nenhum item de entrada | `sem_entrada_correspondente` | Alta |
| Saldo final muito positivo | Sobra de estoque nunca vendido, fora do padrão histórico do produto | `estoque_nao_escoado` | Baixa/Média |
| Descompasso temporal | Saída registrada antes de qualquer entrada equivalente, mesmo que o saldo acumulado feche depois | `ordem_cronologica_suspeita` | Média |

> **Parâmetros configuráveis (ponto em aberto):** tolerância percentual para arredondamento de unidade, janela mínima de tempo para considerar um descompasso relevante, limiar de "saldo final muito positivo". Esses limiares são decisões de negócio/jurídicas, não puramente técnicas — devem ser definidos junto com o escritório antes da implementação final.

### Regra explícita de segurança
A IA **não participa** da decisão de disparo dessas regras. Ela só entra depois, na camada de explicação, para traduzir o achado já calculado em texto legível — nunca para decidir se algo é ou não uma inconsistência.

---

## 💾 O Que é Gravado em Cada Achado

Cada disparo de regra gera uma nova linha em `achados_reconciliacao`:

| Campo | Descrição |
|---|---|
| `produto_canonico_id` | Qual produto está envolvido |
| `tipo` | Qual regra disparou (ex: `venda_sem_estoque`) |
| `itens_envolvidos` | IDs dos itens/notas que compõem o cálculo daquele achado específico — garante rastreabilidade ("esse número veio dessas N notas", com chaves de acesso) |
| `saldo_no_momento` | Valor calculado que gerou o alerta |
| `data_referencia` | Momento do histórico em que o desequilíbrio ocorreu |
| `severidade` | Baixa / Média / Alta, conforme tabela de regras acima |
| `status` | `novo` / `em_revisao` / `descartado` — um achado pode ser falso positivo que o advogado decide ignorar; isso fica **registrado**, nunca apagado |

---

## 🔁 Recálculo e Versionamento

Um achado pode deixar de ser válido quando:
- Chega um XML novo (ex: uma nota de entrada que faltava), ou
- A normalização de um produto muda (advogado corrige um agrupamento em `produto_canonico`).

Duas estratégias possíveis:

| Estratégia | Como funciona | Trade-off |
| **Versionamento** | Marca achados antigos como `superado` e cria novos achados, preservando o que já foi analisado | Mais robusto para contexto jurídico — permite provar que uma revisão humana ocorreu antes de uma nova nota chegar |

---

## 🔒 Garantias de Rastreabilidade

- Todo achado referencia as chaves de acesso das notas envolvidas (únicas e verificáveis na SEFAZ).
- Toda mudança de status de um achado (`novo` → `em_revisao` → `descartado`/`confirmado`) deve ficar registrada em log de auditoria, com quem alterou e quando (ver [Arquitetura](../arquitetura/arquitetura.md) → Camadas de Segurança).
- Achados superados por versionamento permanecem no banco, nunca são deletados.

---

## 🔜 Pontos em Aberto

1. Definir os valores exatos de tolerância/limiar para cada regra (percentual de arredondamento, janela de tempo, limiar de sobra de estoque) — junto com o escritório.
2. Decidir se "estoque não escoado" deve gerar achado por padrão ou ser opcional (pode gerar ruído sem valor de defesa).
3. Definir o formato exato de `itens_envolvidos` (lista de IDs vs. tabela associativa própria) no modelo de dados.
4. Especificar o fluxo de UI para o advogado revisar/descartar um achado.

---
*Ver também: [Home](../visao-geral/home.md) · [Arquitetura](../arquitetura/arquitetura.md)*