# R1-F3: o que a IA ensina

Atualizado em 11/12/2026. Responsável: Wellington. Branch `feat/agente-f3-aprendizagem`. A fonte de verdade é o
[`escopo.md`](../escopo.md) (D1, D7, D10 e "Aprendizagem" na seção 3), e os nomes e assinaturas estão na
[R0](R0-contratos.md). A segunda rodada é a [R2-F3](R2-F3-previa-e-rotas.md).

## Antes de começar

- A Frente 2 precisa estar em `feat/agente-normalizacao` (confirmar com o André). A branch sai de lá.
- `git remote -v` não pode apontar para o repositório do produto.
- `pytest -v` em `Projeto/` verde antes da primeira mudança (4223 testes em 11/12, com a F2).
- Não há migration, e `tasks.py` e `triagem_nucleo.py` não são editados.

## Passos

### 1. Pedir os mapeamentos à IA (`app/ai/normalizador_produtos.py`)

- Só quando `settings.agente_modo != "desligado"`. Em `desligado`, a chamada (system, tool e `max_tokens`)
  fica **idêntica byte a byte** à de hoje.
- A tool ganha, em cada sugestão, o campo opcional `mapeamentos`: `[{"de": "T1", "para": "TIPO 1"}]`.
- O system prompt ganha um parágrafo: listar só abreviações ou grafias da descrição que foram expandidas para
  escolher ou montar o nome canônico. Nada de unidade, peso ou marca. Sem expansão, omitir o campo.
- Prompt e tool são constantes fixas por modo (nada variável dentro), para o cache continuar valendo.
- `_MAX_TOKENS`: 8000 em `desligado` e 12000 nos outros modos.
- `SugestaoIA` ganha `mapeamentos: Any = None`. **Não tipar como lista de modelos:** uma validação que falha
  repete a chamada paga do lote inteiro.

### 2. Ler com tolerância (`app/agente/aprendizagem.py`)

Função pura nova `ler_mapeamentos(bruto: object) -> list[Mapeamento]`. Aceita só lista de dicionários com `de`
e `para` em texto, normaliza com `triagem_nucleo.normalizar`, descarta vazio e texto com mais de 120
caracteres, remove repetidos e fica com no máximo 5. Entrada mal formada é descartada sozinha, sem exceção.

### 3. Gravar na sugestão (`ganchos.campos_da_resposta`)

Devolve `{"mapeamentos_ia": [{"de": ..., "para": ...}]}`, ou `{}` quando não sobra nada. O
`campos_validos` já transforma a lista em JSON, e o worker já chama o gancho.

### 4. Filtrar candidatas (`aprendizagem.py`)

Separar a checagem de um par em `motivo_de_recusa(de, para, termos_de_marca) -> str | None`, porque a rota de
criação manual da R2 usa a mesma. Ela recusa:

- `de` ou `para` vazio, ou com mais de 120 caracteres;
- `de` igual a `para`;
- `de` formado só por números e unidades (`2000ML`, `KG`, `1 5KG`). Usar `nucleo._NUM` e `nucleo._UNIDADES`,
  como o `vocabulario.py` já faz;
- `de` ou `para` com termo de marca (a sequência inteira de tokens, não um pedaço de palavra).

`filtrar_candidatas` aplica `motivo_de_recusa` e recusa ainda: `de` que não está como palavras inteiras na
descrição normalizada (`nucleo.contem_sequencia`), `para` que não está no nome canônico normalizado, par que
está em `pares_conhecidos` e repetido dentro da própria chamada.

## Testes (`tests/test_agente_f3.py`)

- Em `desligado`, os argumentos de `client.messages.create` não mudam. Em `sombra` e `ativo`, levam o campo, o
  parágrafo e o `max_tokens` maior.
- `mapeamentos` como texto, `null`, lista com lixo ou ausente não reprova a resposta.
- Execução da normalização com a IA simulada grava `mapeamentos_ia` na sugestão.
- Um caso por motivo de descarte, mais o caminho feliz `ARROZ T1` com canônico "Arroz Tipo 1".
- Em `test_agente_contratos.py`, tirar `filtrar_candidatas` de `NAO_IMPLEMENTADAS` (o `calcular_previa` fica
  até a R2).

## Critérios de pronto

- [ ] `pytest -v` verde.
- [ ] `tests/test_triagem_nucleo.py` e `tests/test_normalizador_cache.py` sem alteração.
- [ ] Um commit: `Feat: mapeamentos da IA e filtro de regras candidatas do agente (R1-F3)`.
