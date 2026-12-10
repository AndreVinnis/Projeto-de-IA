# Normalização por regra

Atualizado em 31/10/2026. A branch `feat/normalizacao-regex` (HEAD `7861111`) já entrou no `main` pelo PR #62.
O `main` ainda não foi para `prod`.

**Onde estamos:** o deploy 1 está pronto e mesclado no `main`. Falta fazer `main` → `prod` e medir o portão P1
no servidor. Neste deploy, a regra não grava vínculo nem muda o que vai à IA.

## Nesta pasta

| Arquivo | Para que serve |
|---|---|
| [`etapas.md`](etapas.md) | O roadmap, rodada por rodada, com o que cada uma entrega. |
| [`regra-sim-exato.md`](regra-sim-exato.md) | Como a regra decide, os portões P1 e P2 e o alarme. |
| [`deploy-e-validacao.md`](deploy-e-validacao.md) | Como subir o deploy 1 e o que conferir no servidor depois. |
| [`pendencias.md`](pendencias.md) | Decisões em aberto do Manoel e pendências das revisões, mais as decisões e pendências da normalização de quantidade por regras. |
| [`filtro-por-nome.md`](filtro-por-nome.md) | O filtro por nome antes da normalização (modal da tela de Produtos), separado da triagem. |

## Por que existe

Hoje toda descrição de item pendente vai para a IA, que sugere o produto canônico. Isso custa tokens e
repete trabalho, porque muitas descrições já foram vinculadas pelo Manoel no mesmo caso. A feature põe uma
triagem determinística antes da IA. Quando a mesma descrição, com a mesma marca e o mesmo NCM, já foi
vinculada por um humano a um único canônico, a regra sugere esse canônico sem chamar a IA.

Três princípios valem em todas as etapas:

- **Só o humano grava o vínculo.** A regra gera sugestão PENDENTE. O `ItemNota.produto_canonico_id` só
  muda quando alguém confirma, corrige, transfere ou edita o item.
- **Medir antes de ligar.** Cada deploy só avança depois de um portão com número (P1 e P2).
- **Um núcleo para dois sistemas.** `app/contagem/triagem_nucleo.py` usa só a biblioteca padrão, é
  determinístico e será copiado igual para o notas-sefaz na R7.

## O caminho

```mermaid
flowchart LR
    D1["Deploy 1<br/>R1 a R3b<br/>medição, sem migration própria"] --> P1{"P1<br/>SIM ≥ 20% das chaves<br/>consistência ≥ 99%"}
    P1 -- passa --> D2["Deploy 2<br/>R4 + R5a<br/>evidência congelada e sombra"]
    P1 -- não passa --> E2["Etapa 2<br/>decidida pela cobertura<br/>do TALVEZ SIM"]
    D2 --> P2{"P2<br/>acerto ≥ 99% em ~100 decisões<br/>Wilson ≥ 97%"}
    P2 -- passa --> D3["Deploy 3<br/>R5b + R6<br/>SIM ativo e origem na tela"]
    D3 --> R7["R7<br/>núcleo copiado<br/>para o notas-sefaz"]
```

## Onde está cada coisa

| O quê | Onde |
|---|---|
| Núcleo e adaptador | `app/contagem/triagem_nucleo.py` e `app/contagem/triagem.py` |
| Script de medição | `app/scripts/medir_normalizacao.py` |
| Decisões (D1 a D14, invariantes, Q1 a Q6) | `planos/normalizacao-regex/DECISOES.md` |
| Planos das rodadas | `planos/normalizacao-regex/PLAN-R*.md` |
| Pendências das revisões, na íntegra | `planos/normalizacao-regex/PENDENCIAS-R3a-2.md` e `PENDENCIAS-R3b.md` |

A pasta `planos/` fica fora do git (`.git/info/exclude`) e existe só na máquina do Manoel.
