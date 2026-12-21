# Notas da apresentação

Dados **sintéticos** (CNPJs, razões sociais e chaves inventados), gerados por `tests/gerar_notas_apresentacao.py`.
São 20 notas e 40 itens, para enviar ao caso **CLIENTE EXEMPLO LTDA** (CNPJ `98765432000198`) depois de subir o Docker.

O banco já nasce com 100 notas de histórico (16 produtos vinculados), o usuário administrador e as regras de
vocabulário ativas: `FRGO → FRANGO`, `PEIT → PEITO`, `LING → LINGUICA`, `TOSC → TOSCANA`, `CALAB → CALABRESA`, `DEFUM → DEFUMADO`, `PRES → PRESUNTO`, `COZ → COZIDO`, `MUSS → MUSSARELA`, `HAMB → HAMBURGUER`, `BOV → BOVINO`, `SUIN → SUINO`, `COSTL → COSTELA`, `REQ → REQUEIJAO`, `CREM → CREMOSO`, `MANT → MANTEIGA`, `SALS → SALSICHA`, `MORT → MORTADELA`, `SOBRECX → SOBRECOXA`. A abreviação `ITAL` fica sem regra de propósito, para a IA aprender ao vivo.

## O que esperar

| Notas | Itens | Desfecho |
|---|---|---|
| `nfe_01` a `nfe_08` (fornecedor C, tudo abreviado) | regra | o vocabulário reescreve para uma descrição do histórico |
| `nfe_09` a `nfe_12` (fornecedor A, nome completo) | regra | repetição exata do histórico, sem IA |
| `nfe_13` a `nfe_20` | ia | produtos que o histórico não conhece, a IA propõe e a pessoa aprova |

Total: 24 itens resolvidos por regra e 16 enviados à IA. O detalhe por item está em `esperado.json`.

## Roteiro

1. Entrar com o administrador da demonstração e selecionar o caso.
2. Enviar os 20 XMLs.
3. Normalizar (com `AGENTE_MODO=ativo` os itens da regra não vão ao modelo).
4. Aprovar as sugestões da IA e abrir a aba de vocabulário para ver as regras novas propostas (por exemplo `ITAL`).

## Cuidado

O caso é o mesmo do roteiro de avaliação (`python -m app.scripts.avaliar_agente`). O histórico da demonstração muda a
linha de base dessa avaliação, então a avaliação formal deve rodar em banco limpo ou em outro caso.
