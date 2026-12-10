"""
Propõe (e, com --aplicar, grava) `ProdutoCanonico.marca` nos canônicos
legados, criados antes de a coluna existir, a partir da marca escrita no
próprio nome ("Carré Suíno Sadia 20kg" -> Sadia).

Regras (determinísticas, as mesmas de app/contagem/marca.py):

- só toca em canônico com marca vazia (NULL ou ""): marca existente nunca é
  sobrescrita, mesmo que o nome diga outra coisa;
- só grava quando o nome tem EXATAMENTE uma marca conhecida. Nome sem marca
  conhecida, ou com duas ou mais, fica como está e é listado como não
  resolvido;
- dry-run por padrão: sem --aplicar nada é gravado.

Uso:
    docker compose exec api python -m app.scripts.preencher_marca_canonicos \\
        [--cliente-caso-id 3] [--aplicar]
"""

import argparse
import sys
from dataclasses import dataclass
from typing import Optional

from app.contagem.marca import marca_na_descricao, marcas_na_descricao
from app.core.database import SessionLocal
from app.models.models import ProdutoCanonico


@dataclass(frozen=True)
class PropostaMarca:
    id: int
    cliente_caso_id: int
    nome: str
    marca: str


def propor_marcas(
    canonicos: list[tuple[int, int, str, Optional[str]]],
) -> tuple[list[PropostaMarca], list[tuple[int, str, str]]]:
    """(propostas, não resolvidos). `canonicos` = (id, cliente_caso_id, nome,
    marca atual). Função pura. Não resolvido = (id, nome, motivo), só para
    canônico sem marca."""
    propostas: list[PropostaMarca] = []
    nao_resolvidos: list[tuple[int, str, str]] = []
    for canonico_id, caso_id, nome, marca in canonicos:
        if marca and marca.strip():
            continue  # nunca sobrescreve
        achadas = marcas_na_descricao(nome)
        marca_unica = marca_na_descricao(nome)
        if marca_unica is not None:
            propostas.append(PropostaMarca(canonico_id, caso_id, nome, marca_unica))
        elif len(achadas) > 1:
            nao_resolvidos.append((canonico_id, nome, "mais de uma marca no nome: " + ", ".join(sorted(achadas))))
        else:
            nao_resolvidos.append((canonico_id, nome, "nenhuma marca conhecida no nome"))
    return propostas, nao_resolvidos


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cliente-caso-id", type=int, default=None, help="só este caso (padrão: todos)")
    parser.add_argument("--aplicar", action="store_true", help="grava as marcas propostas (padrão: dry-run)")
    args = parser.parse_args(argv)

    db = SessionLocal()
    try:
        consulta = db.query(ProdutoCanonico).order_by(ProdutoCanonico.id)
        if args.cliente_caso_id is not None:
            consulta = consulta.filter(ProdutoCanonico.cliente_caso_id == args.cliente_caso_id)
        canonicos = [(c.id, c.cliente_caso_id, c.nome_canonico, c.marca) for c in consulta.all()]
        propostas, nao_resolvidos = propor_marcas(canonicos)

        verbo = "Gravando" if args.aplicar else "Proposta (dry-run)"
        print(f"{verbo}: {len(propostas)} canônico(s) sem marca com uma marca única no nome")
        for p in propostas:
            print(f"  caso {p.cliente_caso_id} id {p.id} '{p.nome}' -> {p.marca}")
        if nao_resolvidos:
            print(f"Não resolvidos ({len(nao_resolvidos)}), ficam sem marca:")
            for canonico_id, nome, motivo in nao_resolvidos:
                print(f"  id {canonico_id} '{nome}': {motivo}")

        if not args.aplicar:
            print("Nada foi gravado. Use --aplicar para gravar.")
            return 0

        gravados = 0
        for p in propostas:
            # Reconfere a marca vazia no próprio UPDATE: nunca sobrescreve uma
            # marca que alguém tenha preenchido depois da leitura.
            gravados += (
                db.query(ProdutoCanonico)
                .filter(
                    ProdutoCanonico.id == p.id,
                    (ProdutoCanonico.marca.is_(None)) | (ProdutoCanonico.marca == ""),
                )
                .update({"marca": p.marca}, synchronize_session=False)
            )
        db.commit()
        print(f"{gravados} marca(s) gravada(s).")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
