"""
Nome do produto canônico, de forma determinística (sem banco, sem IA).

O canônico é "produto + marca": não leva tamanho de embalagem, estado de
conservação nem embalagem/apresentação, porque o levantamento da SEFAZ tem uma
linha só para "CARRE SUINO SADIA" e as compras escrevem "CARRE SUI CONG SADIA
IWP". O que muda o produto continua no nome (defumado, temperado, cozido,
empanado, e cortes de nome diferente: bisteca não é carré, lombo não é carré),
porque o advogado pediu o nome ao pé da letra. Esses termos não estão em lista
nenhuma, então nunca saem.

Termo em dúvida (ex.: "fatiado") também fica no nome: o sistema não decide
sozinho, só o lista para o escritório (`termos_em_duvida`, usado pelo
`app/scripts/propor_fusao_canonicos.py`).

Usado em dois pontos:

- a trava depois da IA (`app/workers/tasks.py`): antes de criar um canônico
  novo, se já existe um com a mesma `chave_nome_canonico`, o item é vinculado
  a ele;
- a proposta de fusão dos canônicos que já existem (o script nunca funde).

As listas de termos (conservação, embalagem, dúvida, abreviações) moram em
`app/contagem/triagem_nucleo.py`, arquivo compartilhado com o notas-sefaz e
travado por versão e hash. Mudar uma delas exige subir VERSAO_NUCLEO, regerar
tests/fixtures/triagem_nucleo_casos.json (python -m tests.gerar_triagem_nucleo_casos)
e abrir a mesma mudança no notas-sefaz. A curadoria continua sendo do escritório,
a revisar com os casos reais.
"""

from typing import Optional

from app.contagem import triagem_nucleo as nucleo
from app.contagem.marca import (
    ALIASES_PALAVRA_COMUM,
    MARCAS_CONHECIDAS,
    PALAVRAS_ANTES_DE_ALIAS_COMUM,
    marca_na_descricao,
    normalizar_texto,
)
from app.contagem.triagem_nucleo import (  # noqa: F401 -- API pública de nome_canonico, reexportada do núcleo
    ABREVIACOES,
    TERMOS_CONSERVACAO,
    TERMOS_EM_DUVIDA,
    TERMOS_EMBALAGEM,
    limpar_nome as limpar_nome_canonico,
    limpar_nome_embalagem,
    termos_em_duvida,
)


def _chave(nome: str, marca: Optional[str], sem_duvida: bool) -> tuple[str, str]:
    return (
        nucleo.chave(
            nome,
            nucleo.sequencias_da_marca(marca, MARCAS_CONHECIDAS.items()),
            ALIASES_PALAVRA_COMUM,
            PALAVRAS_ANTES_DE_ALIAS_COMUM,
            sem_duvida,
        ),
        normalizar_texto(marca or ""),
    )


def chave_nome_canonico(nome: str, marca: Optional[str]) -> tuple[str, str]:
    """(nome sem tamanho, conservação, embalagem e marca, normalizado e com as
    abreviações expandidas; marca normalizada). Dois canônicos com a mesma
    chave são o mesmo produto. A marca sai do nome porque já é o segundo
    componente ("Carré Suíno Sadia" e "Carré Suíno (Sadia)" são o mesmo)."""
    return _chave(nome, marca, sem_duvida=False)


def chave_sem_duvida(nome: str, marca: Optional[str]) -> tuple[str, str]:
    """Como `chave_nome_canonico`, mas também sem os termos em dúvida. Só para
    listar ao escritório os canônicos que se juntariam se ele decidir que o
    termo não muda o produto; nunca para vincular."""
    return _chave(nome, marca, sem_duvida=True)


def marca_efetiva(nome: str, marca: Optional[str]) -> Optional[str]:
    """Marca explícita ou, quando ausente, a marca reconhecida no nome."""
    return marca or marca_na_descricao(nome)


def agrupar_canonicos(canonicos: list[dict]) -> list[list[int]]:
    """Ids equivalentes por nome e marca, sem grupos unitários ou nome vazio."""
    grupos: dict[tuple[str, str], set[int]] = {}
    for canonico in canonicos:
        nome = canonico["nome_canonico"]
        chave = chave_nome_canonico(nome, marca_efetiva(nome, canonico.get("marca")))
        if chave[0]:
            grupos.setdefault(chave, set()).add(canonico["id"])
    return sorted((sorted(ids) for ids in grupos.values() if len(ids) > 1), key=lambda ids: ids[0])
