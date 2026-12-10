"""
Propõe a fusão de produtos canônicos de um caso que diferem só pela
embalagem (peso, volume, quantidade por caixa), pelo estado de conservação
(congelado, resfriado, CONG, RESF...) ou pela embalagem/apresentação (IWP,
PVAR, a vácuo, bandeja, granel, inteiro...) no nome. Antes da regra "produto +
marca, sem embalagem nem conservação", a normalização criava canônicos como
"Linguiça Calabresa Perdigão 10kg" e "Linguiça Calabresa Perdigão 18kg", ou
"Carré Suíno Sadia" e "Carré Suíno Congelado Sadia", que são o mesmo produto.
As listas de termos estão em `app/contagem/triagem_nucleo.py` (compartilhado com o notas-sefaz, ver a docstring de `app/contagem/nome_canonico.py`).

O script NÃO funde nada: canônico confirmado por revisão humana só muda com
proposta e confirmação. Ele agrupa os canônicos do caso por
`chave_nome_canonico` (nome sem tamanho, conservação, embalagem e marca, sem
acento e sem caixa; marca efetiva) e grava um CSV (UTF-8 com BOM, separador
';') com os grupos de 2 ou mais canônicos: grupo, id, nome atual, marca, itens
vinculados, nome sugerido, destino sugerido (o canônico do grupo com mais
itens; empate fica com o menor id) e tipo.

Tipo "fusao" é a proposta. Tipo "duvida: <termos>" lista, à parte e sem
destino nem nome sugerido, os canônicos que só se juntariam se o escritório
decidir que um termo em dúvida (fatiado, desossado, INT...) não muda o
produto. A fusão em si é feita pelo endpoint que já existe, canônico a
canônico:

    POST /api/produtos/canonicos/{origem_id}/transferir  {"destino_id": N}

Uso:
    docker compose exec api python -m app.scripts.propor_fusao_canonicos \\
        --cliente-caso-id 3 --saida fusoes.csv
"""

import argparse
import csv
import sys
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import func

from app.contagem.marca import marca_na_descricao
from app.contagem.nome_canonico import (
    chave_nome_canonico,
    chave_sem_duvida,
    limpar_nome_canonico,
    termos_em_duvida,
)
from app.core.database import SessionLocal
from app.models.models import ItemNota, Nota, ProdutoCanonico, SituacaoNota
from app.relatorios.exportacao_itens import _celula_csv


@dataclass(frozen=True)
class CanonicoResumo:
    id: int
    nome: str
    marca: Optional[str]
    itens_vinculados: int


TIPO_FUSAO = "fusao"
TIPO_DUVIDA = "duvida"


@dataclass(frozen=True)
class LinhaFusao:
    grupo: int
    id: int
    nome_atual: str
    marca: Optional[str]
    itens_vinculados: int
    nome_sugerido: str
    destino_sugerido_id: Optional[int]
    tipo: str = TIPO_FUSAO


CABECALHO = [
    "grupo",
    "id",
    "nome atual",
    "marca",
    "itens vinculados",
    "nome sugerido",
    "destino sugerido",
    "tipo",
]


def marca_efetiva(nome: str, marca: Optional[str]) -> Optional[str]:
    """Marca da coluna ou, no canônico legado (marca NULL), a marca escrita no
    nome. Sem isso, "Linguiça Calabresa Perdigão 18kg" (NULL) e "Linguiça
    Calabresa Perdigão" (marca Perdigão) caíam em grupos diferentes."""
    return marca or marca_na_descricao(nome)


def chave_de_grupo(nome: str, marca: Optional[str]) -> tuple[str, str]:
    """(nome sem tamanho, conservação, embalagem e marca, normalizado; marca
    efetiva normalizada)."""
    return chave_nome_canonico(nome, marca_efetiva(nome, marca))


def _agrupar(canonicos: list[CanonicoResumo], chave) -> list[list[CanonicoResumo]]:
    """Grupos pela chave, na ordem do menor id; canônico de chave vazia fica
    de fora."""
    grupos: dict[tuple[str, str], list[CanonicoResumo]] = {}
    for canonico in sorted(canonicos, key=lambda c: c.id):
        k = chave(canonico)
        if not k[0]:
            continue
        grupos.setdefault(k, []).append(canonico)
    return list(grupos.values())


def _destino(membros: list[CanonicoResumo]) -> CanonicoResumo:
    return max(membros, key=lambda c: (c.itens_vinculados, -c.id))


def propor_fusoes(canonicos: list[CanonicoResumo]) -> list[LinhaFusao]:
    """Linhas da proposta, só para grupos com 2 ou mais canônicos. Função
    pura: sem banco, sem efeito colateral. Primeiro os grupos de fusão,
    numerados de 1 em diante na ordem do menor id de cada grupo (dentro do
    grupo, o destino primeiro e os demais por id). Depois, com a numeração
    continuando, os grupos em dúvida: canônicos de 2 ou mais chaves
    diferentes que só se juntariam sem os termos em dúvida."""
    linhas: list[LinhaFusao] = []
    numero = 0
    for membros in _agrupar(canonicos, lambda c: chave_de_grupo(c.nome, c.marca)):
        if len(membros) < 2:
            continue
        numero += 1
        destino = _destino(membros)
        nome_sugerido = limpar_nome_canonico(destino.nome)
        for c in [destino] + [c for c in membros if c is not destino]:
            linhas.append(
                LinhaFusao(
                    grupo=numero,
                    id=c.id,
                    nome_atual=c.nome,
                    marca=c.marca,
                    itens_vinculados=c.itens_vinculados,
                    nome_sugerido=nome_sugerido,
                    destino_sugerido_id=destino.id,
                )
            )

    for membros in _agrupar(
        canonicos, lambda c: chave_sem_duvida(c.nome, marca_efetiva(c.nome, c.marca))
    ):
        if len({chave_de_grupo(c.nome, c.marca) for c in membros}) < 2:
            continue  # sem termo em dúvida separando: já está (ou não) na fusão
        numero += 1
        for c in membros:
            # os termos do próprio canônico; o sem termo nenhum é a base do grupo
            termos = sorted(termos_em_duvida(c.nome))
            tipo = f"{TIPO_DUVIDA}: {', '.join(termos)}" if termos else TIPO_DUVIDA
            linhas.append(
                LinhaFusao(
                    grupo=numero,
                    id=c.id,
                    nome_atual=c.nome,
                    marca=c.marca,
                    itens_vinculados=c.itens_vinculados,
                    nome_sugerido="",
                    destino_sugerido_id=None,
                    tipo=tipo,
                )
            )
    return linhas


def carregar_canonicos(cliente_caso_id: int) -> list[CanonicoResumo]:
    """Canônicos do caso com a contagem de itens vinculados (itens de nota
    cancelada não contam, como na listagem de /api/produtos/canonicos)."""
    db = SessionLocal()
    try:
        contagem = dict(
            db.query(ItemNota.produto_canonico_id, func.count(ItemNota.id))
            .join(Nota, Nota.id == ItemNota.nota_id)
            .filter(
                Nota.cliente_caso_id == cliente_caso_id,
                Nota.situacao == SituacaoNota.AUTORIZADA,
                ItemNota.produto_canonico_id.isnot(None),
            )
            .group_by(ItemNota.produto_canonico_id)
            .all()
        )
        return [
            CanonicoResumo(c.id, c.nome_canonico, c.marca, contagem.get(c.id, 0))
            for c in db.query(ProdutoCanonico)
            .filter(ProdutoCanonico.cliente_caso_id == cliente_caso_id)
            .order_by(ProdutoCanonico.id)
            .all()
        ]
    finally:
        db.close()


def escrever_csv(linhas: list[LinhaFusao], caminho: str) -> None:
    """CSV da proposta. Os textos (nome vem de IA/XML de terceiros) passam pela
    mesma proteção contra injeção de fórmula da exportação de itens
    (`_celula_csv`: texto que começa com = + - @ ganha um apóstrofo)."""
    with open(caminho, "w", encoding="utf-8-sig", newline="") as f:
        escritor = csv.writer(f, delimiter=";")
        escritor.writerow(CABECALHO)
        for linha in linhas:
            escritor.writerow(
                [
                    linha.grupo,
                    linha.id,
                    _celula_csv(linha.nome_atual, "texto"),
                    _celula_csv(linha.marca, "texto"),
                    linha.itens_vinculados,
                    _celula_csv(linha.nome_sugerido, "texto"),
                    linha.destino_sugerido_id if linha.destino_sugerido_id is not None else "",
                    linha.tipo,
                ]
            )


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cliente-caso-id", type=int, required=True)
    parser.add_argument("--saida", default=None, help="CSV da proposta (opcional)")
    args = parser.parse_args(argv)

    linhas = propor_fusoes(carregar_canonicos(args.cliente_caso_id))
    fusoes = [linha for linha in linhas if linha.tipo == TIPO_FUSAO]
    duvidas = [linha for linha in linhas if linha.tipo != TIPO_FUSAO]
    print(
        "Grupos com 2 ou mais canônicos que diferem só pela embalagem ou pela "
        f"conservação: {len({linha.grupo for linha in fusoes})}"
    )
    for linha in fusoes:
        papel = "destino" if linha.id == linha.destino_sugerido_id else f"-> {linha.destino_sugerido_id}"
        print(
            f"  grupo {linha.grupo}: id {linha.id} '{linha.nome_atual}' "
            f"({linha.itens_vinculados} itens) {papel}"
        )
    print(
        "Grupos em dúvida, para o escritório decidir (só se juntam sem um termo "
        f"em dúvida): {len({linha.grupo for linha in duvidas})}"
    )
    for linha in duvidas:
        print(
            f"  grupo {linha.grupo}: id {linha.id} '{linha.nome_atual}' "
            f"({linha.itens_vinculados} itens) {linha.tipo}"
        )
    if args.saida:
        escrever_csv(linhas, args.saida)
        print(f"Proposta gravada em {args.saida}")
    if linhas:
        print(
            "Nada foi fundido. Para fundir, use, para cada canônico de origem, "
            'POST /api/produtos/canonicos/{origem_id}/transferir com {"destino_id": N}. '
            "Se quiser o nome sugerido no destino, renomeie-o antes com "
            "PATCH /api/produtos/canonicos/{id}."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
