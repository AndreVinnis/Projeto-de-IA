# Documentação do Fiscalis

Cada assunto tem a própria pasta, com um `README.md` que resume o tema e aponta para os demais arquivos.

| Assunto | Pasta | Conteúdo |
|---|---|---|
| Visão geral | [`visao-geral/`](visao-geral/README.md) | Instruções do projeto (fonte de verdade sobre IA vs. determinístico), requisitos e stack. |
| Arquitetura | [`arquitetura/`](arquitetura/README.md) | Pipeline, containers, endpoints e modelo de dados. |
| Segurança | [`seguranca/`](seguranca/README.md) | Camadas de segurança e onde cada uma está no código. |
| Deploy e operação | [`deploy/`](deploy/README.md) | Plano de deploy, runbook de produção e notas de operação. |
| Contagem para auditoria | [`contagem/`](contagem/README.md) | Regras de negócio da contagem (com a normalização de quantidade por regras) e da reconciliação, relatório e resposta da auditoria. |
| Custo da IA | [`custo-da-ia/`](custo-da-ia/README.md) | Relatório da redução do custo das chamadas ao Claude. |
| Monetização | [`monetizacao/`](monetizacao/README.md) | Custo de operação e precificação. |
| Normalização por regra | [`normalizacao/`](normalizacao/README.md) | Roadmap, regra do SIM exato, deploy e validação, pendências (inclusive as da normalização de quantidade por regras). |
| Agente de normalização | [`agente-normalizacao/`](agente-normalizacao/README.md) | Trabalho da disciplina de IA neste clone: escopo do agente com aprendizagem, divisão do trabalho e plano de cada rodada. |
| Conflito de merge | [`conflito-de-merge/`](conflito-de-merge/README.md) | Registro de cada merge que precisou de resolução de conflito, um arquivo por data. |
