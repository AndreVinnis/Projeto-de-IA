# 📌 Pontos de Atenção

Fila de tarefas e pontos de atenção do projeto, separados por urgência. Cada item é uma caixa de seleção: marque `[x]` quando concluir e, de tempos em tempos, mova os concluídos para a seção **Concluídos**, com a data.

| Nível | Quando usar |
|---|---|
| 🔴 **Urgente** | Bloqueia o uso, põe dado em risco ou afeta produção agora. Fazer antes de qualquer outra coisa. |
| 🟡 **Intermediário** | Importante, mas sem quebrar nada hoje. Entra na próxima rodada de trabalho. |
| 🟢 **Baixo** | Melhoria, limpeza ou ideia. Fazer quando sobrar tempo. |

Formato sugerido de cada item: `- [ ] **Título curto**: o que fazer e por quê (link para a página ou issue, se houver).`

---

## 🔴 Urgente

- [ ] *(nenhum item no momento)*

---

## 🟡 Intermediário

- [ ] **Backup das notas**: criar a rotina de backup das notas fiscais. Entram o dump do MySQL e o volume `nfe_uploads`, que guarda os XMLs originais e serve de prova. Também é preciso testar uma restauração completa, porque backup nunca restaurado não conta (ver `Plano de Deploy.md`, seção 3.11, e `Runbook de Produção.md`, seção 7).
- [ ] **Corrigir o envio de e-mail com o Amazon SES**: acertar a configuração SMTP de produção com o SES. Os e-mails de aprovação de cadastro e de redefinição de senha dependem dele (`app/core/email.py`).
- [ ] **Decisões em aberto da normalização de quantidade**: o escritório precisa definir a leitura padrão de FD10 com "1KG" (n vezes o peso ou o peso total), se a regra de caso pode sobrepor a conversão automática, a faixa de "clara" do desempate por preço e se as regras ganham escopo geral. Há ainda pendências técnicas, como exercitar a concorrência das travas em MySQL e a tela no navegador (ver `Projeto/docs/normalizacao/pendencias.md` e [Regras de Negócio](Regras-de-Negócio)).

---

## 🟢 Baixo

- [ ] *(nenhum item no momento)*

---

## ✅ Concluídos

*(mover para cá os itens marcados, com a data de conclusão)*

---

*Ver também: [Home](Home) · [Arquitetura](Arquitetura) · [Regras de Negócio](Regras-de-Negócio)*
