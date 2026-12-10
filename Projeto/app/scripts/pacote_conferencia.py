"""
Gera o pacote de arquivos para conferir a contagem do sistema com a de fora
(levantamento da SEFAZ, planilha do escritório), numa pasta só:

  1. itens_produtos.csv       itens dos produtos informados no período, com os
                              que ficaram fora da conta;
  2. itens_periodo.csv        todos os itens do período, sem filtro de produto
                              (pega o item fora que não tem canônico);
  3. resumo_produto_ano.csv   resumo por produto e ano no período (entradas
                              brutas, devoluções de compra, vendas e líquido);
  4. itens_fora_por_motivo.csv itens fora da conta do caso inteiro, ordenados
                              pelo código do motivo.

Período em data de emissão (mesma base do resumo), fim inclusivo. Os arquivos
1, 2 e 4 têm as colunas da exportação da tela de auditoria. Só leitura: a
contagem tem de estar calculada (rode o recálculo antes).

Uso:
    docker compose exec api python -m app.scripts.pacote_conferencia \\
        --cliente-caso-id 3 --produtos 1,2,3 \\
        --inicio 2021-01-01 --fim 2021-12-31 --saida /tmp/pacote
"""

import argparse
import csv
import io
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional

from app.core.database import SessionLocal
from app.relatorios.exportacao_itens import filtrar_itens, gerar_csv, linhas_exportacao
from app.relatorios.resumo_contagem import calcular_resumo

ARQUIVO_ITENS_PRODUTOS = "itens_produtos.csv"
ARQUIVO_ITENS_PERIODO = "itens_periodo.csv"
ARQUIVO_RESUMO = "resumo_produto_ano.csv"
ARQUIVO_FORA = "itens_fora_por_motivo.csv"

_CABECALHO_RESUMO = [
    "Produto (id)",
    "Produto efetivo",
    "Marca",
    "Unidade",
    "Ano",
    "Entradas brutas",
    "Devoluções de compra",
    "Vendas",
    "Líquido (entradas - devoluções)",
    "Itens fora (total do produto)",
]


def _pt(texto: str) -> str:
    """Quantidade (str de Decimal) com vírgula decimal e sem zeros à direita."""
    valor = format(Decimal(texto), "f")
    if "." in valor:
        valor = valor.rstrip("0").rstrip(".")
    return valor.replace(".", ",")


def _gerar_csv_resumo(produtos: list[dict]) -> bytes:
    saida = io.StringIO()
    escritor = csv.writer(saida, delimiter=";", lineterminator="\r\n")
    escritor.writerow(_CABECALHO_RESUMO)
    for produto in produtos:
        for ano in produto["por_ano"]:
            escritor.writerow(
                [
                    produto["produto_canonico_id"] if produto["produto_canonico_id"] is not None else "",
                    produto["produto"],
                    produto["marca"] or "",
                    produto["unidade"] or "",
                    ano["ano"] if ano["ano"] is not None else "",
                    _pt(ano["entradas_brutas"]),
                    _pt(ano["devolucoes_compra"]),
                    _pt(ano["vendas"]),
                    _pt(ano["liquido"]),
                    produto["itens_fora"],
                ]
            )
    return saida.getvalue().encode("utf-8-sig")


def gerar_pacote(
    cliente_caso_id: int,
    produtos: list[int],
    inicio: Optional[date],
    fim: Optional[date],
    saida: str | Path,
) -> dict[str, int]:
    """Grava os quatro arquivos em `saida` (criada se não existir) e devolve
    {arquivo: número de linhas de dados}."""
    destino = Path(saida)
    destino.mkdir(parents=True, exist_ok=True)
    periodo = dict(cliente_caso_id=cliente_caso_id, data_inicio=inicio, data_fim=fim)
    contagens: dict[str, int] = {}

    db = SessionLocal()
    try:
        def itens_em_csv(nome: str, linhas) -> None:
            linhas = list(linhas)
            (destino / nome).write_bytes(gerar_csv(linhas))
            contagens[nome] = len(linhas)

        itens_em_csv(
            ARQUIVO_ITENS_PRODUTOS,
            linhas_exportacao(db, filtrar_itens(db, **periodo, produto_canonico_id=produtos)),
        )
        itens_em_csv(ARQUIVO_ITENS_PERIODO, linhas_exportacao(db, filtrar_itens(db, **periodo)))

        resumo, _ = calcular_resumo(db, **periodo)
        (destino / ARQUIVO_RESUMO).write_bytes(_gerar_csv_resumo(resumo))
        contagens[ARQUIVO_RESUMO] = sum(len(p["por_ano"]) for p in resumo)

        fora = list(
            linhas_exportacao(db, filtrar_itens(db, cliente_caso_id=cliente_caso_id, situacao="fora"))
        )
        fora.sort(key=lambda linha: linha.get("motivo_codigo") or "")  # estável: mantém a ordem por data
        itens_em_csv(ARQUIVO_FORA, fora)
    finally:
        db.close()
    return contagens


def _ids(texto: str) -> list[int]:
    try:
        ids = [int(parte) for parte in texto.split(",") if parte.strip()]
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"ids inválidos: {texto!r} (use 1,2,3)") from exc
    if not ids:
        raise argparse.ArgumentTypeError("informe ao menos um id de produto")
    return ids


def _data(texto: str) -> date:
    try:
        return date.fromisoformat(texto)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"data inválida: {texto!r} (use AAAA-MM-DD)") from exc


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cliente-caso-id", type=int, required=True)
    parser.add_argument("--produtos", type=_ids, required=True, help="ids dos produtos canônicos, ex: 1,2,3")
    parser.add_argument("--inicio", type=_data, default=None, help="data de emissão inicial (AAAA-MM-DD)")
    parser.add_argument("--fim", type=_data, default=None, help="data de emissão final, inclusiva")
    parser.add_argument("--saida", required=True, help="diretório de saída")
    args = parser.parse_args(argv)

    contagens = gerar_pacote(args.cliente_caso_id, args.produtos, args.inicio, args.fim, args.saida)
    for nome, linhas in contagens.items():
        print(f"{nome}: {linhas} linhas")
    print(f"Pacote gravado em {args.saida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
