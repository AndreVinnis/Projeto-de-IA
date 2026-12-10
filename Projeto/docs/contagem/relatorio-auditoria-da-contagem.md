# 🧾 Relatório: Auditoria da Contagem de Produtos

Data: 19/10/2026

## 1. Contexto e objetivo

O escritório confere os totais do sistema com uma contagem feita em outro programa, e a comparação revelou erros concretos que mudavam os números:

- soma de unidades diferentes;
- devoluções contadas como compra;
- marca atribuída por semelhança de texto;
- eventos de NF-e referenciada descartados como duplicados;
- nomes de produto que embutiam o tamanho da embalagem.

Além disso, não havia como exportar os itens que compõem cada total, e sem isso não dava para achar, item a item, onde as duas contagens divergiam.

O trabalho teve dois objetivos. O primeiro era fazer o sistema chegar aos quilos líquidos esperados nos casos de teste da Parte C. O segundo era poder exportar e conferir cada item que compõe esses números.

Toda a lógica de contagem ficou determinística, conforme a regra do projeto de que a IA não decide o que precisa ser exato. O modelo continua apenas redigindo o SQL da consulta em linguagem natural e sugerindo a normalização dos produtos, e mesmo nessa sugestão a marca chega pronta e não pode ser trocada.

## 2. Ponto de partida

A investigação inicial mostrou que o parser não extraía `tpNF`, `finNFe`, `refNFe`, `cEAN`, `cEANTrib`, `uTrib` nem `qTrib`. Sem esses campos não havia como saber o sentido real da mercadoria nem converter unidades.

O tipo da nota era decidido só pelo CNPJ do cliente. Por isso toda nota em que o cliente aparecia como destinatário contava como entrada, inclusive as devoluções emitidas pelo fornecedor.

A consulta em linguagem natural somava `quantidade` sem olhar a unidade, e não existia nenhuma exportação em CSV ou XLSX.

Na normalização havia três problemas:

- a IA recebia só a descrição do item;
- a resposta era casada pelo texto exato que o modelo devolvia, então qualquer diferença de hífen, espaço ou acento fazia o item ser descartado em silêncio. Essa é a explicação mais provável para a "LINGUICA DE CARNE SUINA - AURORA - 5KG - CHURRASCO" ter ficado de fora;
- o próprio prompt mandava incluir o tamanho da embalagem no nome canônico.

O leitor já aceitava `nfeProc` sem namespace, porque as funções de busca tentam primeiro com o namespace e depois sem. Esse item não exigiu correção, apenas um teste com um XML completo nesse formato.

## 3. O que foi implementado

### B1. Unidades diferentes

Cada item agora é convertido para quilos por uma regra explícita, em `app/contagem/conversao.py`, nesta ordem:

1. Se a unidade comercial já é quilo, usa `qCom`.
2. Se a unidade tributável é quilo, usa `qTrib`.
3. Se a unidade é uma embalagem e a descrição traz o peso ("CX C/20 KG", "CX.15KG", "CX 4PCT 18KG", "6X1KG", "500G"), multiplica a quantidade por esse peso.
4. Nos demais casos, o item fica fora da conta e listado com o motivo. Ele nunca é somado como se fosse quilo.

Descrições ambíguas também ficam fora. Por exemplo, "CX C/4" indica quatro peças de peso desconhecido, e na primeira revisão essa notação estava sendo lida como peso da caixa.

O fator usado fica registrado em texto legível, como "50 CX x 20 kg, peso da caixa na descrição".

A conferência pelo preço compara o preço por kg de cada item com a mediana dos outros itens do mesmo produto e gera alerta fora da faixa de um terço a três vezes essa mediana. O item com alerta continua na conta. A decisão foi registrada como ponto a confirmar, já que o pedido original estava cortado nesse trecho.

### B2. Sentido da nota e devoluções

A classificação, em `app/contagem/sentido.py`, combina `tpNF`, `finNFe` e o CFOP do item. Cada item recebe um destes papéis:

- compra;
- devolução ao fornecedor;
- devolução de venda;
- venda;
- fora.

A tabela de CFOP ficou em `app/contagem/cfop.py` e está marcada para revisão do escritório. Um CFOP que não consta de nenhuma lista nunca entra por omissão.

O motor, em `app/contagem/motor.py`, casa cada devolução com a compra citada em `refNFe`, exigindo o mesmo fornecedor. Dentro da compra, o item é procurado pelo produto normalizado, depois pelo GTIN válido, pelo código do produto e, por último, pela descrição.

O desconto acumulado de um item de compra nunca passa do que entrou por ele. A devolução conta na data dela. A devolução de cliente do cliente, que desfaz uma venda e não uma compra, fica fora da conta de compras.

Quando a compra devolvida passou por posto fiscal e a devolução não registra transporte, o item recebe o alerta de possível devolução só no papel.

O resumo mostra bruto, devolvido e líquido, no total e por ano.

### A1. Exportação dos itens contados

A exportação sai em CSV e em XLSX, com uma linha por item de nota e as colunas pedidas na Parte A. Fica disponível na página nova "Auditoria de contagem" e em `GET /api/contagem/itens/exportar`.

O CSV usa UTF-8 com BOM, separador ponto e vírgula e vírgula decimal, para abrir direto no Excel em português. A chave de acesso e os GTIN saem como texto, para não virarem notação científica. Textos vindos do XML que começam com sinal de fórmula recebem um apóstrofo, já que a descrição do produto vem de terceiros e poderia injetar fórmula na planilha.

Os filtros disponíveis são:

- caso;
- CNPJ do cliente;
- período pela data de emissão;
- sentido;
- produto;
- situação.

O script `app/scripts/conferir_contagem.py` compara a contagem com um CSV externo e lista os itens que só um dos lados contou e os que divergem na quantidade. Esse é o instrumento direto para a conferência que motivou o pedido.

### B3. Marca

A marca é decidida antes da normalização, em `app/contagem/marca.py`, por três regras em ordem:

1. Marca escrita na descrição, casada por palavras inteiras e em qualquer posição.
2. GTIN completo e válido igual ao de um item de compra que escreve a marca.
3. Indeterminada, com a explicação, nos demais casos.

Não se usam o emitente nem o prefixo GS1. Abreviações como "PD" e "SD" só valem quando o GTIN confirma. Códigos internos não contam como GTIN.

O normalizador mudou em três pontos:

- passa a receber, para cada item, o índice, a marca decidida, o NCM, a unidade e o emitente;
- casa a resposta pelo índice, e não mais pelo texto;
- uma guarda descarta qualquer sugestão em que a marca do produto normalizado difira da marca do item.

### B4. Evento 410300

A unicidade dos eventos passou a incluir o protocolo e a chave da nota referenciadora. Com isso, vários eventos da mesma compra deixaram de ser acusados como duplicados.

Esses eventos também servem de ligação entre compra e devolução quando a devolução não traz `refNFe` utilizável. Quando a nota referenciadora não foi importada, a compra recebe um alerta.

### B5. Nome canônico

O prompt agora manda formar o nome como produto mais marca, sem tamanho de embalagem. Dois scripts tratam os canônicos que já existem:

- `propor_fusao_canonicos` lista os que diferem só pelo tamanho, pelo estado de conservação ou pela embalagem (e, à parte, os que só se separam por um termo em dúvida, como fatiado), sem fundir nada;
- `preencher_marca_canonicos` preenche a marca dos canônicos antigos a partir do nome.

### A2, A3 e A4

**Relatório do lote (A2).** Passou a listar todos os arquivos, com o motivo também para os duplicados (qual nota já tinha a chave) e para os eventos (o efeito de cada um). O relatório pode ser baixado em CSV.

**Consulta em linguagem natural (A3).** A regra de unidade agora é obrigatória: um validador recusa somas de quantidade sem a unidade correspondente no agrupamento ou no filtro. A unidade de cada parcela é escrita pelo próprio sistema, e não pelo modelo. As fontes da resposta podem ser exportadas com as mesmas colunas da Parte A.

**Regras de negócio (A4).** Estão documentadas em [`regras-de-negocio.md`](regras-de-negocio.md), na Parte 1.

## 4. Como as partes principais foram feitas

### Uma tabela derivada, recalculada por caso

A decisão central foi gravar o resultado da contagem numa tabela própria, `contagem_itens`, em vez de calcular a cada consulta ou alterar os dados de origem. Cada item recebe uma linha com:

- situação;
- quantidade convertida e fator;
- desconto aplicado e item de compra correspondente;
- produto efetivo;
- motivo e alertas.

Os dados do XML continuam intactos em `notas` e `itens_nota`.

Como a devolução pode ser importada antes da compra, o cálculo não pode acontecer na gravação de cada nota. Ele é refeito para o caso inteiro, de forma idempotente, pela tarefa `recalcular_contagem_caso`. Essa tarefa é disparada:

- ao fim de cada lote;
- a cada revisão de normalização;
- pelo botão de recálculo.

Uma trava Redis por caso impede duas execuções simultâneas, e um pedido que chega durante uma execução marca o caso para rodar outra vez. Uma falha fica registrada e aparece na tela, para que totais desatualizados nunca passem despercebidos.

### Devolução atribuída ao produto da compra

A primeira revisão mostrou um problema que não estava no pedido. As devoluções costumam ficar sem revisão de normalização, então o desconto aparecia em "Sem produto normalizado" e o líquido do produto continuava igual ao bruto.

Para resolver, cada linha da contagem passou a guardar o produto efetivo. Numa devolução descontada, esse produto é o da compra. O resumo, a exportação e a consulta em linguagem natural leem essa mesma coluna e por isso não divergem entre si.

### Migration compatível com rollback

Todo o schema novo entrou numa única migration, `b5c2d8e1f3a7`, seguindo a política do projeto: colunas novas são nullable ou têm valor padrão. A coluna `protocolo` dos eventos continuou aceitando nulo no banco, porque o código anterior grava nulo quando o evento não tem protocolo, e uma restrição mais dura quebraria o rollback de imagem.

A unicidade nova dos eventos é criada antes de a antiga ser removida, já que no MySQL a antiga também sustenta a chave estrangeira do caso.

### Exportação paginada

A primeira versão da exportação percorria o resultado em streaming e, durante a leitura, fazia outra consulta na mesma conexão. No MySQL, isso descartaria o restante do resultado e cortaria o arquivo em cerca de 2.000 linhas, sem aviso, e os testes em SQLite não reproduziam o problema.

A versão final lê primeiro os identificadores e materializa os itens em blocos, carregando as referências de cada bloco só depois que ele está completo.

## 5. Testes e verificação

A suíte passou de 418 para 853 testes, todos passando. O build do React e a checagem de tipos também passam.

Os XML reais da Parte C não estão no repositório, então o teste de aceitação usa notas sintéticas que reproduzem cada caso:

- a caixa de carré com o peso na descrição;
- as três devoluções da Nutri Mais citando as compras, inclusive uma importada antes da própria compra;
- o GTIN que liga "FRG IND LINGUICA 5 KG" à linguiça de frango Aurora.

As devoluções desse teste ficam sem produto normalizado, como acontece na prática.

| Produto | Esperado (Parte C) | Obtido no teste |
|---|---|---|
| Carré Suíno Sadia | 2.000 kg | 2.000 kg |
| Linguiça Calabresa Perdigão | 2.483 kg (bruto 3.493, devolvido 1.010) | 2.483 kg (bruto 3.493, devolvido 1.010) |
| Linguiça de Carne Suína Churrasco Aurora | 3.190 kg | 3.190 kg |
| Linguiça de Frango Aurora | 4.625 kg | 4.625 kg |
| Presunto de Peru Sadia | 830 kg (bruto 1.106, devolvido 276) | 830 kg (bruto 1.106, devolvido 276) |

O teste também confere pontos que vão além dos totais:

- a soma das linhas exportadas bate com o líquido;
- cada armadilha aparece como "fora" com o motivo esperado: nota cancelada, devolução de cliente do cliente, bonificação, item sem peso, linguiça do Nutribras e mortadela Nobre emitida pela Aurora;
- a conferência contra um CSV externo aponta exatamente os itens divergentes.

Esses números provam que as regras chegam ao resultado esperado nos cenários montados. Eles não substituem a conferência com os XML reais, que é o próximo passo (seção 7).

## 6. Revisões

O trabalho passou por duas revisões adversariais independentes, cada uma seguida de um ciclo de correção.

**Primeira revisão.** Apontou um problema crítico, o corte da exportação no MySQL, e cinco altos:

- a devolução atribuída ao produto errado;
- a exclusão de caso que passaria a falhar por causa de uma chave estrangeira nova;
- um motivo longo que travaria o recálculo do caso;
- falhas de recálculo silenciosas;
- a leitura de "C/4" como peso.

**Segunda revisão.** Não encontrou problema crítico nem brecha na camada de segurança do SQL. Apontou cinco altos:

- a resposta de quilos que ficava sem texto;
- uma unidade que poderia sair trocada ao lado do número;
- a devolução que ainda não chegava ao produto da compra na consulta em linguagem natural;
- avisos de falha que não apareciam na tela;
- uma brecha pela qual a IA ainda escolhia a marca através do nome do produto normalizado.

Todos os achados críticos e altos das duas revisões foram corrigidos, assim como os médios. Não ficou nenhum achado crítico conhecido em aberto.

## 7. Pendências e pontos a confirmar

**Migration no MySQL real.** A migration não foi executada contra um MySQL real, porque o Docker não estava ativo nesta máquina. O job `migrations` do CI faz esse teste (upgrade, downgrade e upgrade). Até o primeiro deploy, a migration pode ser editada no lugar, como foi feito durante as correções. Depois disso, qualquer mudança vira uma migration nova.

**Passos manuais depois do deploy.** Estão descritos no Runbook, na seção "Primeiro deploy da auditoria de contagem":

1. dar ao usuário da consulta acesso à tabela nova;
2. reler os XML guardados para preencher os campos novos das notas antigas;
3. preencher a marca dos produtos normalizados antigos;
4. revisar as fusões propostas.

**Conferências com os XML reais e com o escritório:**

- o nome exato da tag da chave referenciadora no evento 410300 (o código procura `chNFeRef` e variantes);
- os códigos dos eventos de passagem em posto fiscal;
- a tabela de CFOP, em especial 5107, 5108, 5125 e 7127, que hoje ficam fora;
- a lista de marcas conhecidas e o tratamento de "NOBRE" como palavra comum;
- se o item com preço por kg fora da faixa deve continuar na conta.

**Canônicos antigos.** Os produtos normalizados criados antes desta mudança não têm marca registrada, e alguns trazem o tamanho no nome. Até passarem pelos scripts e pela revisão, a guarda de marca recusa sugestões para eles, e o mesmo produto pode aparecer em duas linhas no resumo.

**Commit.** As mudanças estão na árvore de trabalho do repositório `Projeto`, na branch `main`, sem commit. Pela regra do projeto, antes do commit é preciso criar uma branch.

## 8. Arquivos principais

| Área | Arquivos |
|---|---|
| Regras da contagem | `app/contagem/gtin.py`, `conversao.py`, `cfop.py`, `sentido.py`, `marca.py`, `motor.py` |
| Leitura do XML | `app/parsers/nfe_parser.py`, `app/parsers/evento_parser.py`, `app/workers/tasks.py` |
| Banco | `migrations/versions/b5c2d8e1f3a7_campos_de_auditoria_da_contagem.py`, `app/models/models.py` |
| Recálculo | `app/workers/tasks.py` (`recalcular_contagem_caso`), `app/core/trava_contagem.py` |
| API e exportação | `app/api/routes_contagem.py`, `app/relatorios/exportacao_itens.py`, `app/api/routes_notas.py` |
| Normalização | `app/ai/normalizador_produtos.py`, `app/api/routes_produtos.py` |
| Consulta em linguagem natural | `app/core/sql_seguranca.py`, `app/core/regras_consulta.py`, `app/core/resposta_consulta.py`, `app/ai/consulta_nl_sql.py`, `docker/mysql/criar_usuario_consulta.sh` |
| Scripts | `reprocessar_campos_auditoria`, `conferir_contagem`, `propor_fusao_canonicos`, `preencher_marca_canonicos` (em `app/scripts/`) |
| Tela | `web/src/paginas/AuditoriaContagem/`, `Consulta`, `LotesComErro`, `Produtos` |
| Testes | `tests/test_contagem_*.py`, `tests/test_contagem_parte_c.py` (aceitação), `tests/fixtures/auditoria/gerar.py` |

---
*Ver também: [Regras de Negócio](regras-de-negocio.md) · [Modelo de Dados](../arquitetura/modelo-de-dados.md) · [Runbook de Produção](../deploy/runbook-de-producao.md)*
