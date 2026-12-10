"""
Compara a contagem do sistema (contagem_itens) com uma contagem externa, item
a item, e lista onde elas divergem.

O CSV externo precisa das colunas `chave`, `nItem` e `quantidade` (kg), em
qualquer ordem e com maiúsculas/minúsculas livres. Aceita separador ';' ou ',',
vírgula ou ponto decimal ('1.234,56', '1234,56' e '1234.56'; um número só com
ponto é lido como decimal) e a chave no formato `="3521..."` que a exportação
do sistema usa. Linhas repetidas da mesma chave/item são somadas. A
quantidade externa é comparada como veio (com sinal).

Quantidade efetiva do sistema por item: +quantidade_convertida para 'entrou' e
-quantidade_descontada para 'devolucao_descontada'. Itens do sistema em outra
situação ('fora', 'saiu') não contam como "contados"; se aparecem no externo,
saem em "só no externo" com a situação e o motivo do sistema.

A contagem externa é em kg. Item que o sistema conta em outra unidade
(`unidade_final` PCT, UN ou CX) NÃO é comparado com a quantidade externa: sai
numa lista própria ("outra unidade", com a unidade e as duas quantidades), e
toda linha da saída traz a `unidade_final` do sistema.

Uso:
    docker compose exec api python -m app.scripts.conferir_contagem \\
        --cliente-caso-id 3 --esperado externo.csv --saida divergencias.csv
"""

import argparse
import csv
import sys
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional

from app.core.database import SessionLocal
from app.models.models import ContagemItem, ItemNota, Nota

TOLERANCIA = Decimal("0.001")

Chave = tuple[str, int]


class ErroCsvExterno(Exception):
    """CSV externo ilegível (colunas ausentes, número inválido)."""


@dataclass
class Divergencias:
    so_externo: list[dict] = field(default_factory=list)
    so_sistema: list[dict] = field(default_factory=list)
    diferentes: list[dict] = field(default_factory=list)
    # Itens que o sistema conta em outra unidade que não KG: não comparáveis.
    outra_unidade: list[dict] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.so_externo) + len(self.so_sistema) + len(self.diferentes) + len(self.outra_unidade)


def _limpar_chave(texto: str) -> str:
    """Só os dígitos: tira o `="..."` da exportação, aspas e espaços."""
    return "".join(ch for ch in texto if ch.isdigit())


def _decimal(texto: str) -> Decimal:
    t = texto.strip().replace(" ", "")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return Decimal(t)
    except InvalidOperation as exc:
        raise ErroCsvExterno(f"quantidade inválida: {texto!r}") from exc


def ler_csv_externo(caminho: str | Path) -> dict[Chave, Decimal]:
    """Lê o CSV externo -> {(chave, nItem): quantidade}."""
    with open(caminho, encoding="utf-8-sig", newline="") as arquivo:
        conteudo = arquivo.read()
    primeira = conteudo.splitlines()[0] if conteudo.strip() else ""
    delimitador = ";" if primeira.count(";") >= primeira.count(",") else ","
    leitor = csv.DictReader(conteudo.splitlines(), delimiter=delimitador)
    colunas = {(nome or "").strip().lower(): nome for nome in (leitor.fieldnames or [])}
    try:
        c_chave, c_item, c_qtd = colunas["chave"], colunas["nitem"], colunas["quantidade"]
    except KeyError as exc:
        raise ErroCsvExterno(
            "o CSV precisa das colunas chave, nItem e quantidade (achadas: "
            + ", ".join(colunas)
            + ")"
        ) from exc

    esperado: dict[Chave, Decimal] = {}
    for numero_linha, linha in enumerate(leitor, start=2):
        if not any((v or "").strip() for v in linha.values()):
            continue
        chave = _limpar_chave(linha[c_chave] or "")
        try:
            numero_item = int((linha[c_item] or "").strip())
        except ValueError as exc:
            raise ErroCsvExterno(f"linha {numero_linha}: nItem inválido: {linha[c_item]!r}") from exc
        if len(chave) != 44:
            raise ErroCsvExterno(f"linha {numero_linha}: chave inválida: {linha[c_chave]!r}")
        quantidade = _decimal(linha[c_qtd] or "")
        esperado[(chave, numero_item)] = esperado.get((chave, numero_item), Decimal(0)) + quantidade
    return esperado


def comparar(
    esperado: dict[Chave, Decimal],
    sistema: dict[Chave, Decimal],
    detalhes_sistema: dict[Chave, tuple[str, Optional[str]]],
    tolerancia: Decimal = TOLERANCIA,
    unidades: Optional[dict[Chave, Optional[str]]] = None,
) -> Divergencias:
    """
    Função pura. `sistema`: quantidade efetiva dos itens contados pelo sistema.
    `detalhes_sistema`: (situação, motivo) de TODO item do caso, contado ou
    não, para explicar por que um item do externo não está no sistema.
    `unidades`: `unidade_final` de cada item contado. O externo é em kg, então
    o item contado em outra unidade (diferente de KG) sai em `outra_unidade`,
    com as duas quantidades, em vez de ser comparado.
    """
    resultado = Divergencias()
    unidades = unidades or {}
    em_outra_unidade = {chave for chave in sistema if unidades.get(chave) not in (None, "KG")}
    for chave in sorted(em_outra_unidade):
        situacao, motivo = detalhes_sistema.get(chave, (None, None))
        resultado.outra_unidade.append(
            {
                "chave": chave[0],
                "numero_item": chave[1],
                "quantidade_externa": esperado.get(chave),
                "quantidade_sistema": sistema[chave],
                "unidade_final": unidades[chave],
                "situacao_sistema": situacao,
                "motivo_sistema": motivo,
            }
        )
    sistema = {chave: q for chave, q in sistema.items() if chave not in em_outra_unidade}
    esperado = {chave: q for chave, q in esperado.items() if chave not in em_outra_unidade}
    for chave in sorted(esperado.keys() - sistema.keys()):
        situacao, motivo = detalhes_sistema.get(chave, ("ausente", "item não está no caso"))
        resultado.so_externo.append(
            {
                "chave": chave[0],
                "numero_item": chave[1],
                "quantidade_externa": esperado[chave],
                "unidade_final": unidades.get(chave),
                "situacao_sistema": situacao,
                "motivo_sistema": motivo,
            }
        )
    for chave in sorted(sistema.keys() - esperado.keys()):
        situacao, motivo = detalhes_sistema.get(chave, (None, None))
        resultado.so_sistema.append(
            {
                "chave": chave[0],
                "numero_item": chave[1],
                "quantidade_sistema": sistema[chave],
                "unidade_final": unidades.get(chave),
                "situacao_sistema": situacao,
                "motivo_sistema": motivo,
            }
        )
    for chave in sorted(esperado.keys() & sistema.keys()):
        diferenca = sistema[chave] - esperado[chave]
        if abs(diferenca) > tolerancia:
            situacao, motivo = detalhes_sistema.get(chave, (None, None))
            resultado.diferentes.append(
                {
                    "chave": chave[0],
                    "numero_item": chave[1],
                    "quantidade_externa": esperado[chave],
                    "quantidade_sistema": sistema[chave],
                    "diferenca": diferenca,
                    "unidade_final": unidades.get(chave),
                    "situacao_sistema": situacao,
                    "motivo_sistema": motivo,
                }
            )
    return resultado


def carregar_sistema(cliente_caso_id: int):
    """(quantidade efetiva dos itens contados, (situação, motivo) de cada item)."""
    efetiva, detalhes, _ = carregar_sistema_com_unidades(cliente_caso_id)
    return efetiva, detalhes


def carregar_sistema_com_unidades(cliente_caso_id: int):
    """Como `carregar_sistema`, mais a `unidade_final` de cada item contado."""
    db = SessionLocal()
    try:
        linhas = (
            db.query(
                Nota.chave_acesso,
                ItemNota.numero_item,
                ContagemItem.situacao,
                ContagemItem.motivo,
                ContagemItem.quantidade_convertida,
                ContagemItem.quantidade_descontada,
                ContagemItem.unidade_final,
            )
            .join(ItemNota, ItemNota.id == ContagemItem.item_nota_id)
            .join(Nota, Nota.id == ItemNota.nota_id)
            .filter(ContagemItem.cliente_caso_id == cliente_caso_id)
            .all()
        )
    finally:
        db.close()

    efetiva: dict[Chave, Decimal] = {}
    detalhes: dict[Chave, tuple[str, Optional[str]]] = {}
    unidades: dict[Chave, Optional[str]] = {}
    for chave, numero_item, situacao, motivo, convertida, descontada, unidade_final in linhas:
        if numero_item is None:
            continue
        item = (chave, numero_item)
        detalhes[item] = (situacao, motivo)
        if situacao == "entrou" and convertida is not None:
            efetiva[item] = efetiva.get(item, Decimal(0)) + convertida
            unidades[item] = unidade_final
        elif situacao == "devolucao_descontada" and descontada is not None:
            efetiva[item] = efetiva.get(item, Decimal(0)) - descontada
            unidades[item] = unidade_final
    return efetiva, detalhes, unidades


def conferir(cliente_caso_id: int, caminho_esperado: str | Path) -> Divergencias:
    esperado = ler_csv_externo(caminho_esperado)
    sistema, detalhes, unidades = carregar_sistema_com_unidades(cliente_caso_id)
    return comparar(esperado, sistema, detalhes, unidades=unidades)


_CABECALHO_SAIDA = [
    "divergencia",
    "chave",
    "nItem",
    "quantidade_externa",
    "quantidade_sistema",
    "diferenca",
    "unidade_final",
    "situacao_sistema",
    "motivo_sistema",
]


def _pt(valor) -> str:
    if valor is None:
        return ""
    if isinstance(valor, Decimal):
        texto = format(valor, "f")
        if "." in texto:
            texto = texto.rstrip("0").rstrip(".")
        return texto.replace(".", ",")
    return str(valor)


def escrever_divergencias(divergencias: Divergencias, caminho: str | Path) -> None:
    with open(caminho, "w", encoding="utf-8-sig", newline="") as arquivo:
        escritor = csv.writer(arquivo, delimiter=";", lineterminator="\r\n")
        escritor.writerow(_CABECALHO_SAIDA)
        for rotulo, lista in (
            ("so_externo", divergencias.so_externo),
            ("so_sistema", divergencias.so_sistema),
            ("quantidade_diferente", divergencias.diferentes),
            ("outra_unidade", divergencias.outra_unidade),
        ):
            for d in lista:
                escritor.writerow(
                    [
                        rotulo,
                        f'="{d["chave"]}"',
                        d["numero_item"],
                        _pt(d.get("quantidade_externa")),
                        _pt(d.get("quantidade_sistema")),
                        _pt(d.get("diferenca")),
                        d.get("unidade_final") or "",
                        d.get("situacao_sistema") or "",
                        d.get("motivo_sistema") or "",
                    ]
                )


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cliente-caso-id", type=int, required=True)
    parser.add_argument("--esperado", required=True, help="CSV externo (chave, nItem, quantidade em kg)")
    parser.add_argument("--saida", default=None, help="CSV de divergências (opcional)")
    args = parser.parse_args(argv)

    try:
        divergencias = conferir(args.cliente_caso_id, args.esperado)
    except ErroCsvExterno as erro:
        print(f"Erro no CSV externo: {erro}", file=sys.stderr)
        return 2

    print(f"Só no externo: {len(divergencias.so_externo)}")
    print(f"Só no sistema: {len(divergencias.so_sistema)}")
    print(f"Quantidade diferente: {len(divergencias.diferentes)}")
    print(f"Em outra unidade (não comparados com kg): {len(divergencias.outra_unidade)}")
    for d in divergencias.so_externo[:20]:
        print(f"  só externo  {d['chave']} item {d['numero_item']}: {_pt(d['quantidade_externa'])} kg "
              f"(sistema: {d['situacao_sistema']}{' - ' + d['motivo_sistema'] if d['motivo_sistema'] else ''})")
    for d in divergencias.so_sistema[:20]:
        print(f"  só sistema  {d['chave']} item {d['numero_item']}: {_pt(d['quantidade_sistema'])} "
              f"{(d.get('unidade_final') or 'KG').lower()}")
    for d in divergencias.diferentes[:20]:
        print(f"  diferente   {d['chave']} item {d['numero_item']}: externo {_pt(d['quantidade_externa'])}"
              f" x sistema {_pt(d['quantidade_sistema'])} (dif. {_pt(d['diferenca'])})")
    for d in divergencias.outra_unidade[:20]:
        print(f"  outra unid. {d['chave']} item {d['numero_item']}: sistema {_pt(d['quantidade_sistema'])} "
              f"{d['unidade_final']}, externo {_pt(d['quantidade_externa']) or 'ausente'} (não comparado)")
    if args.saida:
        escrever_divergencias(divergencias, args.saida)
        print(f"Divergências gravadas em {args.saida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
