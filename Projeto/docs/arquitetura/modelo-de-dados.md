# 🗂️ Modelo de Dados

Esta página descreve as principais entidades do banco de dados: o que cada uma representa, suas propriedades e como se relacionam. É o modelo que sustenta tanto a [Arquitetura](arquitetura.md) quanto as [Regras de Negócio](../contagem/regras-de-negocio.md) do motor de reconciliação.

---

## 🧩 Dicionário de Dados e Relacionamentos

### Relacionamentos Principais
* **CASO** contém **NOTA**
* **USUARIO** tem acesso a **CASO** e gera **LOG_AUDITORIA**
* **NOTA** possui **ITEM**
* **ITEM** gera **SUGESTAO_NORMALIZACAO** (proposta de classificação feita pela IA)
* **PRODUTO_CANONICO** é o alvo sugerido em **SUGESTAO_NORMALIZACAO**, agrupa **ITEM** (após aprovação) e gera **ACHADO_RECONCILIACAO**
* **USUARIO** revisa **SUGESTAO_NORMALIZACAO** (aprova, corrige ou rejeita)
* **PRODUTO_CANONICO** pode ser mesclado em outro **PRODUTO_CANONICO** (operação de merge)
* **ACHADO_RECONCILIACAO** compõe-se de **ACHADO_ITEM** (que referencia **ITEM**)
* **CASO** tem **REGRA_CONVERSAO**, criada por um **USUARIO**, que pode valer para um **ITEM** ou para um **PRODUTO_CANONICO** (normalização de quantidade)

---

### Estrutura das Entidades

#### CASO
| Campo | Tipo | Restrição |
| :--- | :--- | :--- |
| `id` | int | **PK** |
| `nome_cliente` | string | |
| `status` | string | |

#### USUARIO
| Campo | Tipo | Restrição |
| :--- | :--- | :--- |
| `id` | int | **PK** |
| `nome` | string | |
| `email` | string | |
| `papel` | string | |

#### NOTA
| Campo | Tipo | Restrição |
| :--- | :--- | :--- |
| `chave_acesso` | string | **PK** |
| `caso_id` | int | **FK** |
| `tipo` | string | |
| `data_emissao` | date | |
| `cnpj_emitente` | string | |
| `cnpj_destinatario`| string | |
| `valor_total` | decimal | |
| `status_processamento`| string | |
| `arquivo_original_ref`| string | |
| `hash_arquivo` | string | |

#### ITEM
| Campo | Tipo | Restrição |
| :--- | :--- | :--- |
| `id` | int | **PK** |
| `nota_chave_acesso` | string | **FK** |
| `produto_canonico_id` | int | **FK**, nulo até aprovação de uma sugestão |
| `codigo_produto_xml`| string | |
| `descricao_original`| string | |
| `ncm` | string | |
| `cfop` | string | |
| `quantidade` | decimal | |
| `unidade` | string | |
| `valor_unitario` | decimal | |
| `valor_total` | decimal | |

#### SUGESTAO_NORMALIZACAO
| Campo | Tipo | Restrição |
| :--- | :--- | :--- |
| `id` | int | **PK** |
| `item_id` | int | **FK** |
| `produto_canonico_id` | int | **FK**, nulo se a sugestão for "criar produto novo" |
| `confianca` | decimal | confiança (0 a 1) retornada pelo LLM (Claude) — não é score de similaridade de embedding, ver fluxo abaixo |
| `ncm_divergente` | boolean | indica se o NCM do item diverge do NCM predominante do produto canônico sugerido |
| `status` | string | `pendente` / `aprovada` / `rejeitada` / `corrigida` |
| `revisado_por` | int | **FK** (usuario), nulo enquanto pendente |
| `data_revisao` | datetime | |

#### PRODUTO_CANONICO
| Campo | Tipo | Restrição |
| :--- | :--- | :--- |
| `id` | int | **PK** |
| `caso_id` | int | **FK** |
| `nome_canonico` | string | |
| `categoria` | string | |
| `status` | string | `sugerido` / `aprovado` / `rejeitado` |
| `mesclado_em_id` | int | **FK** (auto-referência), nulo salvo se este produto foi absorvido por outro via merge |
| `unidade_contagem` | string(5) | `KG` (padrão) / `PCT` / `UN` / `CX`, a unidade em que o produto é contado |

#### ACHADO_RECONCILIACAO
| Campo | Tipo | Restrição |
| :--- | :--- | :--- |
| `id` | int | **PK** |
| `produto_canonico_id` | int | **FK** |
| `tipo` | string | |
| `saldo_no_momento` | decimal | |
| `data_referencia` | date | |
| `severidade` | string | |
| `status` | string | |
| `versao` | int | |
| `achado_anterior_id`| int | **FK** |

#### ACHADO_ITEM
| Campo | Tipo | Restrição |
| :--- | :--- | :--- |
| `achado_id` | int | **FK** |
| `item_id` | int | **FK** |

#### LOG_AUDITORIA
| Campo | Tipo | Restrição |
| :--- | :--- | :--- |
| `id` | int | **PK** |
| `usuario_id` | int | **FK** |
| `acao` | string | |
| `pergunta_original`| string | |
| `sql_gerado` | string | |
| `resultado_resumo` | string | |
| `timestamp` | datetime | |

#### APROVACAO_FILTRO_NORMALIZACAO
| Campo | Tipo | Restrição |
| :--- | :--- | :--- |
| `id` | int | **PK** |
| `log_auditoria_id` | int | **FK**, obrigatório |
| `cliente_caso_id` | int | **FK** `ON DELETE SET NULL` |
| `item_nota_id` | int | **FK** `ON DELETE SET NULL` |
| `descricao_original` | string(500) | |
| `termo_correspondente` | string(200) | |
| `similaridade` | decimal(5,4) | |
| `criado_em` | datetime | |

#### REGRA_CONVERSAO
| Campo | Tipo | Restrição |
| :--- | :--- | :--- |
| `id` | int | **PK** |
| `cliente_caso_id` | int | **FK**, obrigatório, indexado |
| `escopo` | string(20) | `item` / `produto_unidade` / `caso_unidade` |
| `item_nota_id` | int | **FK** `ON DELETE CASCADE`, nulo salvo no escopo `item` |
| `produto_canonico_id` | int | **FK** `ON DELETE SET NULL`, nulo salvo no escopo `produto_unidade` |
| `familia_unidade` | string(20) | família da `uCom` (FD, CX, PCT, KG...), obrigatória nos escopos de produto e de caso |
| `contador` | int | usado só com `contador_modo = exato` |
| `contador_modo` | string(10) | `qualquer` (padrão) / `sem` / `exato` |
| `origem_peso` | string(12) | `descricao` / `fixo` / `nenhum` (padrão) |
| `peso_kg_fixo` | decimal(15,6) | peso em kg de uma unidade (ou do pacote), quando a origem é `fixo` |
| `unidades_por_embalagem` | decimal(15,6) | unidades internas por unidade comercial |
| `usar_contador` | bool | as unidades por embalagem são o contador colado (FD10 vale 10). Padrão falso |
| `unidade_alvo` | string(10) | `KG` / `PCT` / `UN` / `CX` |
| `ativa` | bool | padrão verdadeiro, indexado |
| `observacao` | string(500) | |
| `substitui_regra_id` | int | **FK** (auto-referência), a regra que esta substituiu numa alteração |
| `criado_por_id`, `criado_em` | int, datetime | **FK** (usuario) e momento da criação |
| `desativada_por_id`, `desativada_em` | int, datetime | **FK** (usuario) e momento da desativação |

---

## 📋 Descrição das Entidades

### `caso`
Representa um cliente/processo do escritório. É o **limite de isolamento** de todo o sistema — nada cruza dados entre casos diferentes.

| Propriedade | O que é |
|---|---|
| `id` | Identificador interno do caso |
| `nome_cliente` | Nome do cliente/empresa representado |
| `status` | Situação do caso (ex: ativo, em análise, encerrado) |

---

### `usuario`
Representa um advogado (ou outro colaborador) com acesso ao sistema.

| Propriedade | O que é |
|---|---|
| `id` | Identificador interno do usuário |
| `nome` | Nome do advogado/colaborador |
| `email` | Usado para login/autenticação |
| `papel` | Papel de acesso (ex: advogado, administrador) — usado no controle de permissão por caso |

> A relação usuário↔caso define quais casos cada advogado enxerga (RF-009 do [Home](../visao-geral/home.md)).

---

### `nota`
Representa **uma nota fiscal eletrônica (NF-e)** completa — o cabeçalho de um XML, seja de entrada (compra) ou saída (venda).

| Propriedade | O que é |
|---|---|
| `chave_acesso` | Identificador único da nota (44 dígitos), verificável na SEFAZ — usada como chave natural para evitar duplicação |
| `caso_id` | A qual caso/cliente essa nota pertence |
| `tipo` | `entrada` (compra) ou `saída` (venda) |
| `data_emissao` | Data em que a nota foi emitida |
| `cnpj_emitente` | CNPJ de quem emitiu a nota |
| `cnpj_destinatario` | CNPJ de quem recebeu |
| `valor_total` | Valor total da nota |
| `status_processamento` | Ex: processado, com erro, pendente de revisão |
| `arquivo_original_ref` | Caminho/referência para o XML bruto armazenado (mantido por rastreabilidade jurídica) |
| `hash_arquivo` | Hash (ex: SHA-256) do XML original, para provar que os dados extraídos correspondem exatamente ao arquivo recebido — **não implementado**: não existe em `app/models/models.py` (que usa `arquivo_origem` para o caminho, sem coluna de hash) nem em nenhuma migration |

---

### `item`
Representa **um produto dentro de uma nota** — corresponde à tag `<det>` do XML. Uma nota tem vários itens.

| Propriedade | O que é |
|---|---|
| `id` | Identificador interno do item |
| `nota_chave_acesso` | A qual nota esse item pertence |
| `produto_canonico_id` | A qual produto canônico esse item foi mapeado — permanece nulo até que uma `sugestao_normalizacao` para esse item seja **aprovada** |
| `codigo_produto_xml` | Código do produto conforme informado pelo emitente (`cProd`) |
| `descricao_original` | Descrição do produto exatamente como veio no XML (`xProd`) — nunca alterada, preserva a fonte original |
| `ncm` | Código NCM do produto |
| `cfop` | CFOP do item (pode diferir do CFOP geral da nota) |
| `quantidade` | Quantidade comercial (`qCom`) |
| `unidade` | Unidade comercial (`uCom`) |
| `valor_unitario` | Valor unitário (`vUnCom`) |
| `valor_total` | Valor total do item (`vProd`) |

---

### `sugestao_normalizacao` (nova)
Representa **uma proposta de classificação gerada pela IA** para um item, antes de qualquer decisão humana. Existe para separar "o que a IA sugeriu" de "o que foi de fato decidido" — preservando o histórico completo mesmo quando o advogado corrige ou rejeita a sugestão.

| Propriedade | O que é |
|---|---|
| `id` | Identificador interno da sugestão |
| `item_id` | Qual item está sendo classificado |
| `produto_canonico_id` | Candidato sugerido pela IA; nulo quando a sugestão é "criar produto canônico novo" |
| `confianca` | Confiança (0 a 1) que o LLM (Claude) informa junto com cada sugestão — continua vindo só da IA generativa; o embedding entra antes, só para filtrar candidatos, não como score de confiança, ver fluxo abaixo |
| `ncm_divergente` | Sinalizador de que o NCM do item diverge do NCM predominante do produto canônico sugerido — reduz a confiança e destaca a sugestão para atenção redobrada |
| `status` | `pendente` (aguardando revisão) / `aprovada` / `rejeitada` / `corrigida` (humano escolheu outro destino) |
| `revisado_por` | Usuário que decidiu sobre a sugestão |
| `data_revisao` | Quando a decisão foi tomada |

> Só quando uma sugestão é **aprovada** (ou **corrigida** e então confirmada) é que `item.produto_canonico_id` é preenchido.

> **Nota de implementação:** o modelo `SugestaoNormalizacao` já implementado (`app/models/models.py`) usa os nomes `item_nota_id`, `produto_canonico_sugerido_id` e `revisado_por_usuario_id`/`revisado_em`, e o enum `StatusRevisao` tem apenas `pendente` / `confirmado` / `rejeitado` — o status `corrigida` e o campo `ncm_divergente` descritos nesta página ainda não foram implementados.

---

### `produto_canonico`
Representa **o produto real**, agrupando todas as variações de descrição que se referem à mesma mercadoria (ex: "ARROZ TIO JOAO 5KG" e "ARR.TJ 5 KG"). É o que torna a reconciliação possível — sem ela, a mesma mercadoria apareceria como produtos diferentes.

| Propriedade | O que é |
|---|---|
| `id` | Identificador interno do produto canônico |
| `caso_id` | A qual caso esse produto pertence (agrupamento é sempre dentro de um caso) |
| `nome_canonico` | Nome "oficial" definido para o produto |
| `categoria` | Categoria do produto (sugerida por IA quando não explícita no XML) |
| `status` | `sugerido` (proposto pela IA) / `aprovado` (confirmado por humano) / `rejeitado` |
| `mesclado_em_id` | Quando preenchido, indica que este produto canônico foi absorvido por outro (operação de merge) — nunca é deletado, apenas redirecionado, por rastreabilidade |
| `unidade_contagem` | Unidade em que o produto é contado na auditoria: `KG` (padrão), `PCT`, `UN` ou `CX`. Só um administrador altera (ver [Regras de Negócio](../contagem/regras-de-negocio.md), "Unidade de contagem por produto") |

> Todo `item` só entra no cálculo de reconciliação depois que seu `produto_canonico` está com status `aprovado`.

> **Nota de implementação:** o modelo `ProdutoCanonico` já implementado tem `cliente_caso_id` (isolamento por caso já feito), mas ainda não tem `status` nem `mesclado_em_id` — não há suporte a merge/split. O campo `embedding` deixou de ser placeholder: todo `ProdutoCanonico` novo (criado pela IA ou manualmente) já nasce com um vetor gerado via Gemini, usado como pré-filtro de similaridade na normalização (ver [Arquitetura](arquitetura.md)). **Atualizado:** o armazenamento não é mais `JSON` — é `LargeBinary` (vetor float32 serializado com `numpy.tobytes()`), acompanhado de uma coluna `embedding_modelo` que registra qual modelo Gemini gerou o vetor (migração `5f2e9a1c7d34_embedding_blob_float32_e_modelo`).

---

### `achado_reconciliacao`
Representa **um alerta gerado pelo motor de reconciliação** — um ponto que merece verificação humana, nunca uma conclusão de fraude. Ver critérios completos em [Regras de Negócio](../contagem/regras-de-negocio.md).

| Propriedade | O que é |
|---|---|
| `id` | Identificador interno do achado |
| `produto_canonico_id` | Qual produto está envolvido |
| `tipo` | Qual regra disparou (ex: `venda_sem_estoque`, `sem_entrada_correspondente`) |
| `saldo_no_momento` | Valor de saldo calculado que gerou o alerta |
| `data_referencia` | Momento do histórico em que o desequilíbrio ocorreu |
| `severidade` | Baixa / Média / Alta |
| `status` | `novo` / `em_revisao` / `descartado` / `confirmado` |
| `versao` | Número da versão do achado (suporte a versionamento) |
| `achado_anterior_id` | Referência ao achado que este substitui, quando houver recálculo |

---

### `achado_item` (tabela associativa)
Liga um achado aos itens/notas específicos que o originaram — é o que garante rastreabilidade ("esse número veio dessas N notas, aqui estão as chaves de acesso").

| Propriedade | O que é |
|---|---|
| `achado_id` | O achado em questão |
| `item_id` | Um item que compôs o cálculo daquele achado |

---

### `log_auditoria`
Registra toda consulta feita por IA em linguagem natural → SQL, além de outras ações relevantes no sistema.

| Propriedade | O que é |
|---|---|
| `id` | Identificador interno do log |
| `usuario_id` | Quem fez a ação |
| `acao` | Tipo de ação registrada (ex: consulta, revisão de sugestão, merge de produto canônico, aprovação de achado) |
| `pergunta_original` | Pergunta em linguagem natural feita pelo advogado (quando aplicável) |
| `sql_gerado` | SQL gerado pela IA a partir da pergunta (quando aplicável) |
| `resultado_resumo` | Resumo do resultado retornado |
| `timestamp` | Data/hora da ação |

---

### `aprovacao_filtro_normalizacao` (tabela `aprovacoes_filtro_normalizacao`, migration `f3c9a7e1b5d2`)
Uma linha por item aprovado pelo filtro por nome antes da normalização (ver [Filtro por nome](../normalizacao/filtro-por-nome.md)). Cada execução filtrada grava um `log_auditoria` com `acao = normalizacao_filtro` (usuário, nomes digitados, limite, versão do filtro e totais), e as aprovações apontam para esse log. Itens retidos pelo filtro não geram linha.

| Propriedade | O que é |
|---|---|
| `log_auditoria_id` | O log `normalizacao_filtro` da execução |
| `cliente_caso_id`, `item_nota_id` | Caso e item aprovados. Viram nulo se o caso ou o item for apagado, e a linha continua como histórico |
| `descricao_original` | Cópia da descrição do item no momento da aprovação, para a auditoria não depender de join |
| `termo_correspondente` | O nome digitado que deu a melhor nota, na grafia do usuário |
| `similaridade` | A nota (0 a 1, quatro casas) |
| `criado_em` | Momento da aprovação, o mesmo para todas as linhas da execução |

### `regra_conversao` (tabela `regras_conversao`, migration `a6d1c8e4f2b9`)
Regra de normalização de quantidade criada por uma pessoa, que diz como transformar a quantidade comercial de um item na unidade de contagem do produto (ver [Regras de Negócio](../contagem/regras-de-negocio.md), "Regras de conversão criadas por pessoas"). É entrada do recálculo da contagem, como o vínculo humano de produto, e nunca é apagada: só desativada. Alterar uma regra desativa a antiga e cria a nova, com `substitui_regra_id`.

| Propriedade | O que é |
|---|---|
| `cliente_caso_id` | O caso em que a regra vale. Não existe escopo geral para todos os casos do cliente |
| `escopo` | `item` (um item), `produto_unidade` (um produto e uma família de `uCom`) ou `caso_unidade` (uma família de `uCom` no caso, só para o que a conversão automática deixa fora) |
| `item_nota_id`, `produto_canonico_id` | Alvo dos escopos `item` e `produto_unidade`. Se o item é apagado, a regra vai junto (`CASCADE`). Se o produto é apagado, o campo vira nulo |
| `familia_unidade`, `contador`, `contador_modo` | Com que unidades a regra casa: a família da `uCom` e o contador colado (`qualquer`, `sem` ou `exato`, este com o número em `contador`) |
| `origem_peso`, `peso_kg_fixo` | De onde vem o peso: lido da descrição, fixo ou nenhum |
| `unidades_por_embalagem`, `usar_contador` | Quantas unidades internas há por unidade comercial: um número informado, ou o contador colado na unidade |
| `unidade_alvo` | A unidade em que a regra converte (KG, PCT, UN ou CX), que precisa ser a unidade de contagem do produto |
| `ativa`, `desativada_por_id`, `desativada_em` | Estado da regra e quem a desativou |
| `substitui_regra_id` | A regra antiga, quando esta nasceu de uma alteração |
| `criado_por_id`, `criado_em`, `observacao` | Autoria e comentário livre |

Ao excluir um caso, as regras dele são removidas junto, depois de soltar a autorreferência `substitui_regra_id`.

---

## 🔄 Fluxo de Criação de um `produto_canonico`

Este fluxo conecta as entidades `item`, `sugestao_normalizacao` e `produto_canonico` na prática.

> **Nota de implementação:** os passos 2 a 4 abaixo descrevem o fluxo tal como implementado hoje (`app/workers/tasks.py::normalizar_produtos_pendentes` + `app/ai/normalizador_produtos.py` + `app/ai/embeddings.py`). A correspondência final continua sendo decidida pelo LLM — embeddings só entram como pré-filtro de candidatos em catálogos grandes (acima de `LIMIAR_FILTRO_EMBEDDING`), reduzindo o que vai no prompt; em catálogos pequenos o passo 3 abaixo ainda manda a lista inteira, como sempre foi. O passo 5 (checagem de NCM) ainda não foi implementado.

1. **Item novo chega** (após o parsing determinístico do XML) sem `produto_canonico_id`.
2. **Deduplicação**: os itens pendentes são agrupados pela `descricao_original` normalizada (maiúsculas, sem espaços nas pontas), já que a mesma descrição costuma se repetir em muitas notas.
   - **Filtro por nome (opcional)**: quando o usuário digita nomes no modal de normalização, só as descrições com nota ≥ `NORMALIZACAO_FILTRO_LIMIAR` (padrão 0,65) contra algum nome seguem para o passo 3. As aprovações são gravadas em `aprovacao_filtro_normalizacao` antes do primeiro lote, e os itens retidos continuam pendentes, sem nenhuma escrita. Com "Normalizar todos os produtos", o passo é pulado.
3. **Chamada ao LLM (Claude) em lote** (até 50 descrições distintas por vez): o modelo recebe a lista de `produto_canonico` candidatos do caso (o catálogo inteiro, quando pequeno; ou a união dos mais similares por embedding a cada descrição do lote, quando grande) e a lista de descrições novas, e responde, para cada descrição, com um `produto_canonico_id` existente ou os dados de um `novo_produto_canonico` (nome + categoria), junto com um nível de `confianca` (0 a 1).
4. **Decisão de candidato**, a partir da resposta do LLM:
   - **`produto_canonico_id` informado e válido** → cria `sugestao_normalizacao` apontando para esse canônico existente (um `id` que a IA aponte mas não exista na lista é ignorado por segurança, tratado como se não tivesse sido informado).
   - **Sem `produto_canonico_id` (ou inválido) e com `novo_produto_canonico`** → cria o `produto_canonico` novo imediatamente (status ainda não modelado) e cria a `sugestao_normalizacao` apontando para ele.
   - **Sem `produto_canonico_id` e sem `novo_produto_canonico`** → a descrição é ignorada nesta rodada (sem sugestão criada).
5. ~~Checagem de NCM~~ — **não implementado ainda**: hoje não há verificação de divergência de NCM entre o item e o canônico sugerido.
6. **Sugestão fica `pendente`**, aguardando revisão humana. Nada é decidido automaticamente até aqui.
7. **Revisão humana** (advogado ou responsável do escritório), com três ações possíveis:
   - **Aprovar** → `sugestao_normalizacao.status = confirmado`; `item.produto_canonico_id` é preenchido com o produto sugerido. *(Implementado: `POST /api/produtos/sugestoes/{id}/confirmar`.)*
   - **Corrigir** → advogado escolhe outro `produto_canonico` (existente ou novo), preservando o que a IA sugeriu originalmente. *(Implementado: `POST /api/produtos/sugestoes/{id}/corrigir`, válido apenas enquanto a sugestão está `pendente`.)*
   - **Rejeitar** → `sugestao_normalizacao.status = rejeitado`; item permanece sem `produto_canonico_id` e fora da reconciliação até nova análise. *(Implementado: `POST /api/produtos/sugestoes/{id}/rejeitar`.)*
8. **Toda decisão é registrada** em `log_auditoria` (quem revisou, quando, o que decidiu). *(Implementado: `_revisar` em `app/api/routes_produtos.py` grava o log em confirmar/rejeitar/corrigir.)*

### Casos especiais: merge e split

* **Merge** — quando dois `produto_canonico` diferentes representam, na verdade, o mesmo produto: os itens do canônico "perdedor" são reatribuídos ao "vencedor", e o perdedor recebe `mesclado_em_id` apontando para o vencedor (nunca é deletado).
* **Split** — quando um `produto_canonico` agrupou por engano produtos diferentes: parte dos itens é movida para um novo `produto_canonico` (ou para outro já existente).

Ambas as operações são registradas em `log_auditoria` e, se já existiam `achado_reconciliacao` calculados sobre o agrupamento anterior, esses achados devem ser recalculados/versionados (ver [Regras de Negócio](../contagem/regras-de-negocio.md)).

---

## 🔗 Resumo das Relações

- Um **caso** tem muitas **notas** e muitos **produtos canônicos**.
- Uma **nota** tem muitos **itens**.
- Um **item** pode ter uma ou mais **sugestões de normalização** ao longo do tempo (ex: uma rejeitada e outra posteriormente aprovada).
- Um **produto canônico** agrupa muitos **itens** (de notas diferentes), pode ser alvo de muitas **sugestões de normalização** e pode gerar muitos **achados de reconciliação**.
- Um **produto canônico** pode ser mesclado em outro (`mesclado_em_id`).
- Um **achado de reconciliação** referencia vários **itens** através da tabela associativa `achado_item`.
- Um **usuário** tem acesso a vários **casos**, revisa **sugestões de normalização** e gera vários registros em **log_auditoria**.
- Um **log_auditoria** do tipo `normalizacao_filtro` tem muitas **aprovações do filtro por nome**, uma por item aprovado.
- Um **caso** tem muitas **regras de conversão**. Uma regra de escopo `item` aponta para um item, e uma de escopo `produto_unidade` aponta para um produto canônico. Uma regra pode substituir outra (`substitui_regra_id`), e a linha de `contagem_itens` pode apontar para a regra que aplicou.

---

## 🧮 Campos e tabelas da contagem de auditoria

A migration `b5c2d8e1f3a7` acrescenta os dados de que a contagem de produtos precisa (ver [Regras de Negócio](../contagem/regras-de-negocio.md), Parte 1). Por compatibilidade com o código anterior, todas as colunas novas são nullable ou têm `server_default`.

| Tabela | Campo | Origem / uso |
|---|---|---|
| `notas` | `tp_nf`, `fin_nfe` | `ide/tpNF` e `ide/finNFe`: sentido da nota e devolução |
| `notas` | `natureza_operacao` | `ide/natOp` |
| `notas` | `modalidade_frete`, `tem_transporte` | `transp/modFrete` e a presença de transportador, veículo ou reboque (alerta de devolução sem transporte) |
| `notas_referencias` (nova) | `nota_id`, `chave_referenciada` | uma linha por `NFref/refNFe` (a devolução cita a compra) |
| `itens_nota` | `cean`, `cean_trib` | GTIN como veio no XML (`SEM GTIN` incluso) |
| `itens_nota` | `unidade_trib`, `quantidade_trib` | `uTrib` e `qTrib` |
| `itens_nota` | `marca`, `marca_origem`, `marca_evidencia` | marca decidida por regra (`descricao`, `gtin` ou `indeterminada`) e de onde ela veio |
| `produtos_canonicos` | `marca` | marca do produto normalizado (nome = produto + marca) |
| `produtos_canonicos` | `unidade_contagem` | unidade de contagem do produto: `KG`, `PCT`, `UN` ou `CX` (migration `a6d1c8e4f2b9`) |
| `eventos_nfe` | `chave_referenciadora` | chave da nota que referencia a compra no evento 410300 |
| `eventos_nfe` | `protocolo` | ganha `server_default ''` e entra na unicidade junto com `chave_referenciadora` (vários 410300 da mesma compra não são mais acusados como duplicados) |
| `contagem_itens` (nova) | `item_nota_id` (PK), `cliente_caso_id`, `situacao`, `motivo` | situação do item na conta: `entrou`, `devolucao_descontada`, `saiu` ou `fora` |
| `contagem_itens` | `produto_canonico_id` | produto efetivo da linha: numa devolução descontada é o produto da compra, para que resumo, exportação e consulta atribuam o devolvido ao mesmo produto |
| `contagem_itens` | `quantidade_convertida`, `unidade_final`, `fator_descricao` | quantidade na unidade de contagem do produto (KG, PCT, UN ou CX) e o fator usado, em texto |
| `contagem_itens` | `papel`, `motivo_codigo`, `fator` | papel do item na conta (compra, devolução ao fornecedor, devolução de venda, venda ou fora), código estável do motivo quando fica fora e o fator em número, hoje "unidade final por unidade comercial" (migration `c7e3a9d1f5b2`) |
| `contagem_itens` | `quantidade_descontada`, `item_compra_id` | quanto a devolução descontou e de qual item de compra (FK `ON DELETE SET NULL`) |
| `contagem_itens` | `alertas`, `calculado_em` | lista JSON de alertas e o horário do cálculo |
| `contagem_itens` | `origem_fator` | de onde veio o fator: `uCom`, `uTrib`, `descricao`, `regra` ou `unidade_igual` (migration `a6d1c8e4f2b9`) |
| `contagem_itens` | `regra_conversao_id`, `regra_escopo` | a regra de conversão aplicada (FK `ON DELETE SET NULL`) e o escopo dela |
| `contagem_itens` | `motivo_conversao` | o código original da conversão quando o item vai para a fila de normalização de quantidade (`unidade_sem_conversao`, `embalagem_com_contador`, `utrib_suspeita`, `unidade_diferente_da_contagem`...) |
| `contagem_itens` | `fator_sugerido`, `unidade_sugerida`, `confianca_sugestao`, `evidencia_sugestao` | sugestão dos sinais automáticos, que nunca é aplicada sozinha. Confiança `media` ou `baixa`, com a evidência em texto |
| `contagem_itens` | `peso_lido_kg` | peso lido da descrição, usado na assinatura do grupo da fila |

`contagem_itens` é derivada: ela é apagada e regravada a cada recálculo do caso, e nunca é editada à mão. Os dados de origem continuam em `notas` e `itens_nota`, exatamente como vieram do XML.

A migration `a6d1c8e4f2b9` (`regras_conversao_e_unidade_contagem`, depois de `f3c9a7e1b5d2`) cria a tabela `regras_conversao` com os índices de `cliente_caso_id` e `ativa`, acrescenta `produtos_canonicos.unidade_contagem` com `server_default 'KG'` (o comportamento de sempre) e as nove colunas novas, todas nullable, de `contagem_itens`, mais a FK de `regra_conversao_id` para `regras_conversao`. Os campos de texto são `String` e não `Enum` do MySQL, para não depender de `ALTER` de enum. O `downgrade` remove o que a migration criou.

---

## 🔜 Pontos em Aberto

1. Definir se a relação usuário↔caso é uma tabela associativa própria (`usuario_caso`) com papéis por caso, ou se `papel` em `usuario` já é suficiente.
2. ~~Especificar onde/como os embeddings de `produto_canonico`/`item` serão armazenados~~ — **resolvido:** o campo `embedding` em `ProdutoCanonico` (hoje `LargeBinary`, vetor float32, não mais JSON — ver nota de implementação acima) guarda o vetor gerado via Gemini, usado como pré-filtro de similaridade em catálogos grandes (ver [Arquitetura](arquitetura.md)). Itens de nota (`item`) não têm embedding persistido — só a descrição é embedada, sob demanda, no momento da normalização.
3. Definir o limiar de confiança que separa "sugestão de match" de "sugestão de produto novo" — hoje quem decide isso é o próprio LLM a cada chamada, não um limiar numérico pós-cálculo — e se sugestões de confiança muito alta podem ser aprovadas automaticamente sem revisão humana.
4. ~~Adicionar `caso_id` a `produto_canonico`~~ — **resolvido:** `ProdutoCanonico.cliente_caso_id` já existe (migração `d3a1f9c2b4e7_escopa_produtos_canonicos_por_caso`), o agrupamento já é isolado por caso. Falta apenas implementar merge/split (`mesclado_em_id`, ainda não modelado).
5. ~~Definir índices necessários~~ — **resolvido:** `item.produto_canonico_id`, `nota.cliente_caso_id` e `sugestao_normalizacao.status` já são indexados no código atual (`app/models/models.py`), junto com outras colunas de filtro frequente (`chave_acesso`, `ncm`, `cfop`, `nome_canonico`, `categoria`).
6. Decidir tipos exatos de coluna (ex: `decimal(15,4)` para valores monetários/quantidades, conforme padrão da NF-e).
7. Permitir trocar o `produto_canonico_id` de um `ItemNota` já processado/confirmado, fora do fluxo de revisão de uma sugestão pendente (hoje só é possível corrigir enquanto a sugestão está `pendente`).

---
*Ver também: [Home](../visao-geral/home.md) · [Arquitetura](arquitetura.md) · [Regras de Negócio](../contagem/regras-de-negocio.md)*