# 💰 Monetização e Precificação

> Escopo: **um escritório de advocacia tributarista como cliente**, assinatura mensal cobrindo todos os usuários dele, com plano opcional de suporte continuado.
>
> *Não sou consultor financeiro. Os números abaixo são referências de mercado e uma estrutura de raciocínio — a decisão final de preço é sua e depende de coisas que só você sabe (seu custo de vida, seu apetite por risco, sua relação com esse cliente).*

---

## 1. Quanto custa manter o sistema no ar

### Custo de caixa (o que sai do seu bolso todo mês)

| Item | Hetzner (Europa/EUA) | Nuvem BR |
|---|---|---|
| VPS 4 vCPU dedicado / 16 GB / 160 GB | € 25–35 → **R$ 150–210** | **R$ 250–400** |
| Object storage (XMLs + backups, ~100 GB) | R$ 8 | R$ 8 |
| API de IA (com caching + batch) | R$ 25–100 | R$ 25–100 |
| Domínio | R$ 4 | R$ 4 |
| Asaas (1 cobrança/mês) | R$ 2 | R$ 2 |
| Sentry / Uptime Kuma | R$ 0 | R$ 0 |
| **Total** | **~R$ 190–320** | **~R$ 290–510** |

*Câmbio de referência: € 1 = R$ 5,92 (set/2026). Recalcule — a variação cambial de 10% aqui é ruído perto do preço de venda, mas some ao longo do ano.*

**Chame de R$ 200 a R$ 500/mês.** Graças aos embeddings locais, o único item que varia com o uso é a IA, e ele é pequeno.

### O custo que você está esquecendo: o seu tempo

Este é o item que faz o preço. Sistema em produção consome horas mesmo quando ninguém reclama: atualização de dependências e de segurança, certificado, monitorar disco, olhar fila travada, investigar um XML atípico que quebrou o parser.

| Regime | Horas/mês | A R$ 120/h |
|---|---|---|
| Primeiros 3 meses (estabilização) | 15–30 h | R$ 1.800–3.600 |
| Regime estável, sem suporte formal | 3–6 h | R$ 360–720 |
| Regime estável, com suporte contratado | 8–15 h | R$ 960–1.800 |

Referência: desenvolvedor autônomo em São Paulo cobra entre **R$ 68 e R$ 243/hora** em 2026. R$ 120/h é um meio de faixa conservador para quem entrega um sistema desse porte.

### Custo total real, em regime estável

**R$ 200–500 de caixa + R$ 400–1.800 do seu tempo = R$ 600 a R$ 2.300/mês.**

Se você cobrar R$ 800/mês achando que "só a infra custa R$ 300", você está se pagando cerca de R$ 60/hora para sustentar um sistema crítico de um escritório de advocacia — e essa conta piora todo mês em que aparecer um problema.

### E o desenvolvimento já feito

Se você investiu algo entre 400 e 600 horas construindo isso, são **R$ 48.000 a R$ 72.000** de trabalho já empregado. Recuperar em 24 meses seria R$ 2.000–3.000/mês só de amortização. Você não precisa cobrar tudo isso na mensalidade — mas precisa decidir conscientemente **onde** recupera: numa taxa de implantação, diluído na assinatura, ou abrindo mão em troca de poder revender o sistema a outros escritórios.

---

## 2. Como precificar (e por que não pelo custo)

Precificar por custo + margem é a armadilha clássica de quem vende software sob medida: você ancora o preço no seu esforço, e não no valor entregue. O comprador não compra suas horas — compra o resultado.

### O valor do lado do escritório

- Uma autuação da Receita por inconsistência de estoque costuma ser de **seis ou sete dígitos**. O sistema é insumo direto da defesa.
- A alternativa manual é um analista cruzando 1.000+ notas no Excel: **semanas de trabalho, com erro e sem rastreabilidade**. Seu sistema faz isso em minutos, com chave de acesso da NF-e por item e log de auditoria.
- Um analista júnior CLT custa ao escritório **R$ 4.500–6.000/mês** com encargos. Seu sistema faz uma parte específica do trabalho dele, mais rápido, e não tira férias.
- Para o escritório, isso não é software de apoio — é ferramenta de atividade-fim, que sustenta a peça de defesa.

### Âncoras de mercado

| Referência | Preço | O que diz |
|---|---|---|
| Astrea / softwares jurídicos de gestão | R$ 89–179 por usuário/mês | SaaS horizontal, milhares de clientes diluindo o custo. **Não é seu comparável** |
| Qive (ex-Arquivei), e-Auditoria | Sob consulta | Software fiscal de XML vendido por proposta comercial — sinal de que o segmento não compete por tabela de preço |
| Seu sistema | — | Vertical, sob medida, nichado, fornecedor único. Preço de especialista, não de prateleira |

O erro a evitar é olhar o Astrea a R$ 89/usuário e concluir que R$ 500/mês é caro. O Astrea tem escala; você tem um cliente. Você não pode competir por preço, e não precisa — você resolve um problema que o Astrea não resolve.

---

## 3. Recomendação de preço

### Estrutura em três partes

**a) Taxa de implantação (única): R$ 8.000 – R$ 20.000**

Cobre a instalação, a carga inicial de notas, a construção da base de produtos canônicos com revisão do escritório, treinamento dos advogados e o primeiro mês de acompanhamento próximo. É prática padrão de mercado e é onde você recupera parte do desenvolvimento sem inflar a mensalidade.

Cobre isso **mesmo que precise reduzir a mensalidade para fechar**. Uma implantação bem paga te dá fôlego nos primeiros meses, que são justamente os mais trabalhosos.

**b) Assinatura base: R$ 1.500 – R$ 2.500/mês**

Inclui: sistema no ar, backup diário testado, correção de bugs, atualizações de segurança, e o volume contratado de processamento. SLA *best-effort*.

**c) Plano de suporte e evolução: + R$ 800 – R$ 1.800/mês**

Inclui: SLA de resposta definido, um pacote de horas de evolução por mês, canal de atendimento e treinamento de novos usuários.

### Ponto de partida sugerido

| | Valor |
|---|---|
| Implantação (única) | **R$ 12.000** |
| Assinatura base | **R$ 1.800/mês** |
| Suporte e evolução | **+ R$ 1.200/mês** |
| **Total mensal com suporte** | **R$ 3.000/mês** |

**Por que esse número fecha:** R$ 3.000/mês são R$ 36.000/ano. Para um escritório que trabalha com autuações de seis a sete dígitos, é menos que um analista júnior e menos de 1% do valor em disputa num único caso relevante. Do seu lado, contra um custo real de R$ 600–2.300/mês, sobra margem para absorver um mês ruim sem trabalhar de graça.

**Piso absoluto: R$ 1.200/mês.** Abaixo disso você está subsidiando o escritório com o seu tempo, e um contrato subprecificado com cliente único é difícil de corrigir depois — o reajuste vira negociação constrangedora.

---

## 4. O que precisa estar no contrato

### ⚠️ A pergunta mais importante: de quem é o código?

Isso muda toda a precificação e precisa ser decidido **antes** de falar em mensalidade:

- **Licença de uso** (você mantém a propriedade): a mensalidade se justifica indefinidamente, e você pode vender o mesmo sistema a outros escritórios tributaristas depois. **É o que recomendo** — o mercado de escritórios com esse problema não é pequeno, e o segundo cliente custa quase só infra.
- **Desenvolvimento por encomenda** (o escritório é dono): aí o correto seria ter cobrado o desenvolvimento à parte (R$ 60.000–150.000 pelo escopo construído), e a mensalidade cobriria só hospedagem e manutenção — algo como R$ 1.000–1.500. Nunca entregue a propriedade dentro de uma mensalidade modesta.

### Limites de uso

Defina no contrato o que está incluído: quantos CNPJs, quantas notas por mês, quantos usuários. Sem teto, um escritório que despeje 500.000 notas num mês estoura seu custo de IA e de infraestrutura, e você não tem como cobrar por isso. Estabeleça um limite generoso e uma regra de excedente (ex.: R$ X por cada 10.000 notas acima do pacote).

### Bug versus funcionalidade nova

É aqui que 100% dos contratos de manutenção azedam. Escreva a distinção com exemplos:

- **Bug** (coberto pela assinatura base, sem consumir horas): o sistema não faz o que foi especificado. Parser quebra, total não bate, tela não carrega.
- **Evolução** (consome horas do plano de suporte): funcionalidade nova, relatório novo, integração nova, mudança de regra.

Sem isso por escrito, todo pedido novo vira "mas isso não é um ajuste simples?".

### Escopo do plano de suporte

- **SLA por severidade:** crítico (sistema fora) em 4–8 h úteis; normal em 2–3 dias úteis. Não prometa 24/7 — você é uma pessoa.
- **Horas inclusas:** 6–10 h/mês, acumuláveis por até 3 meses. Horas extras a R$ 150–200/h.
- **Canal e horário definidos.** Email ou um canal dedicado, em horário comercial. Se aceitar WhatsApp direto, você acabou de vender disponibilidade integral por R$ 1.200.

### Cláusulas restantes

- **Reajuste anual** por IPCA, previsto desde o primeiro contrato.
- **Bloqueio por inadimplência** (3 dias úteis) e, junto dele, a garantia de exportação de dados e o prazo de retenção — ver [Deploy e Operação](../deploy/deploy-e-operacao.md), §6.
- **Fornecedor único.** O escritório vai perguntar o que acontece se você sumir. Tenha resposta pronta: documentação atualizada, um *escrow* de código, ou cláusula de entrega do código-fonte em caso de descontinuidade. Responder bem a isso aumenta o preço que você consegue cobrar, porque reduz o risco percebido.
- **Responsabilidade limitada.** O sistema apoia a análise; a conclusão jurídica é do advogado. Isso já está no desenho do produto (a IA nunca conclui) e precisa estar no contrato também.

---

## 5. Como conduzir a conversa de preço

1. **Não abra com o número.** Pergunte primeiro quantos casos desse tipo o escritório atende por ano e quanto tempo de equipe cada um consome hoje. O preço se justifica sozinho contra esse número.
2. **Apresente as três partes juntas** (implantação + base + suporte). Cliente que vê só a mensalidade acha caro; cliente que vê a estrutura entende o que está comprando.
3. **Ofereça o plano de suporte como padrão, não como extra.** Um sistema desses sem suporte é um risco para o escritório, e eles sabem disso. Deixe claro que a opção sem suporte existe, mas mostre-a como a exceção.
4. **Contrato anual com desconto** (ex.: 10% à vista ou 2 meses grátis) te dá previsibilidade e reduz o problema de inadimplência — que é exatamente o que o mecanismo de bloqueio existe para tratar.
5. **Se pedirem desconto, reduza escopo, não preço.** Tire horas do plano de suporte, reduza o limite de notas, alongue o SLA. Preço que cai sem contrapartida ensina que o número era inventado.

---

## 6. Resumo

| | |
|---|---|
| Custo de caixa | R$ 200–500/mês |
| Custo real (caixa + seu tempo) | R$ 600–2.300/mês |
| Implantação sugerida | R$ 12.000 (única) |
| Assinatura base sugerida | R$ 1.800/mês |
| Suporte e evolução | + R$ 1.200/mês |
| **Total mensal sugerido** | **R$ 3.000/mês** |
| Piso absoluto | R$ 1.200/mês |

A decisão de maior impacto financeiro não é o valor da mensalidade — é **manter a propriedade do código**. Com licença de uso, o segundo escritório que você atender custa praticamente só infraestrutura, e é aí que o projeto deixa de ser um freelance e vira um produto.

---

*Ver também: [Deploy e Operação](../deploy/deploy-e-operacao.md) · [Arquitetura](../arquitetura/arquitetura.md)*