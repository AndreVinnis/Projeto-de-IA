"""
Gera as 20 notas SINTÉTICAS da apresentação em `Projeto/notas_apresentacao/`, mais o LEIAME.md e o
`esperado.json`, a partir dos mesmos dados do histórico que a migration/`garantir_demonstracao` grava
(`app/scripts/dados_demonstracao.py`). Determinístico, nada vem de nota real.

Uso (a partir de Projeto/):
    python tests/gerar_notas_apresentacao.py             # escreve a pasta
    python tests/gerar_notas_apresentacao.py --verificar # semeia um SQLite em memória e confere o desfecho de cada item
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.scripts import dados_demonstracao as dados  # noqa: E402
from tests.gerar_lote_avaliacao import ITEM_TEMPLATE, TEMPLATE  # noqa: E402

SAIDA = Path(__file__).resolve().parents[1] / "notas_apresentacao"


def xml_da_nota(nota: dados.NotaDemo) -> str:
    itens_xml = ""
    for n, item in enumerate(nota.itens, start=1):
        produto = dados.PRODUTOS[item.produto_id]
        itens_xml += ITEM_TEMPLATE.format(
            n_item=n, cprod=f"{produto.id}{n}", xprod=item.descricao, ncm=produto.ncm, cfop="1102",
            qcom=item.quantidade, vuncom=item.preco, vprod=round(item.quantidade * item.preco, 2),
        )
    return TEMPLATE.format(
        chave=nota.chave, numero=nota.numero, dh_emi=nota.emissao.strftime("%Y-%m-%dT%H:%M:%S-03:00"),
        emit_cnpj=nota.emitente_cnpj, emit_nome=nota.emitente_nome,
        dest_cnpj=dados.CLIENTE_CNPJ, dest_nome=dados.CLIENTE_NOME,
        itens_xml=itens_xml, valor_total=nota.valor_total,
    )


def decisoes_offline() -> dict[str, dict]:
    """Semeia um SQLite em memória como a demonstração e roda `desempenho.avaliar` nos itens das 20 notas.
    Devolve, por descrição, o desfecho real ('sim_exato' | 'vocabulario' | None)."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.agente.desempenho import avaliar
    from app.agente.estado import carregar_vocabulario_ativo
    from app.contagem import triagem
    from app.contagem.marca import marca_na_descricao
    from app.contagem.triagem_nucleo import ItemTriagem
    from app.core.database import Base
    from app.models.models import ClienteCaso, RoleUsuario, StatusCadastro, Usuario
    from app.scripts.semear_demonstracao import EMAIL_ADMIN, semear_historico

    motor = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(motor)
    with sessionmaker(bind=motor)() as db:
        caso = ClienteCaso(nome_cliente=dados.CLIENTE_NOME, cnpj_cliente=dados.CLIENTE_CNPJ)
        db.add_all([caso, Usuario(
            nome="Administrador", email=EMAIL_ADMIN, hashed_password="x", role=RoleUsuario.ADMINISTRADOR,
            status_cadastro=StatusCadastro.APROVADO, is_active=True, is_superuser=True, is_verified=True,
        )])
        db.flush()
        semear_historico(db.connection())
        db.flush()
        itens, rotulos = [], {}
        for nota, esperado in dados.apresentacao():
            for item in nota.itens:
                numero = len(itens) + 1
                itens.append(ItemTriagem(numero, item.descricao, marca_na_descricao(item.descricao),
                                         dados.PRODUTOS[item.produto_id].ncm))
                rotulos[numero] = (item.descricao, esperado)
        decisoes = avaliar(itens, triagem.carregar_contexto(db, caso.id), carregar_vocabulario_ativo(db, caso.id))
        return {
            rotulos[i][0] + f" #{i}": {"esperado": rotulos[i][1], "real": d.resolvido_por}
            for i, d in decisoes.items()
        }


def gerar() -> None:
    SAIDA.mkdir(exist_ok=True)
    for antigo in SAIDA.glob("nfe_*.xml"):
        antigo.unlink()
    esperado = []
    for numero, (nota, desfecho) in enumerate(dados.apresentacao(), start=1):
        (SAIDA / f"nfe_{numero:02d}.xml").write_text(xml_da_nota(nota), encoding="utf-8")
        for item in nota.itens:
            esperado.append({
                "arquivo": f"nfe_{numero:02d}.xml", "descricao": item.descricao, "desfecho": desfecho,
                "produto": dados.PRODUTOS[item.produto_id].nome_canonico,
            })
    (SAIDA / "esperado.json").write_text(
        json.dumps({"aviso": "Dados sintéticos. 'regra' = resolvido sem IA; 'ia' = vai ao modelo.", "itens": esperado},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    regra = sum(1 for e in esperado if e["desfecho"] == "regra")
    (SAIDA / "LEIAME.md").write_text(LEIAME.format(
        notas=len(list(SAIDA.glob("nfe_*.xml"))), itens=len(esperado), regra=regra, ia=len(esperado) - regra,
        cnpj=dados.CLIENTE_CNPJ, nome=dados.CLIENTE_NOME,
        regras=", ".join(f"`{o} → {d}`" for o, d in dados.vocabulario()),
    ), encoding="utf-8")
    print(f"{len(esperado)} itens em {SAIDA} ({regra} da regra, {len(esperado) - regra} da IA)")


def verificar() -> int:
    resultado = decisoes_offline()
    erros = [(k, v) for k, v in resultado.items() if (v["real"] is not None) != (v["esperado"] == "regra")]
    por_tipo = {}
    for v in resultado.values():
        por_tipo[v["real"]] = por_tipo.get(v["real"], 0) + 1
    print("desfecho real dos itens:", por_tipo)
    for chave, v in erros:
        print("DIVERGE:", chave, v)
    print("ok" if not erros else f"{len(erros)} item(ns) divergem do esperado")
    return 1 if erros else 0


LEIAME = """# Notas da apresentação

Dados **sintéticos** (CNPJs, razões sociais e chaves inventados), gerados por `tests/gerar_notas_apresentacao.py`.
São {notas} notas e {itens} itens, para enviar ao caso **{nome}** (CNPJ `{cnpj}`) depois de subir o Docker.

O banco já nasce com 100 notas de histórico (16 produtos vinculados), o usuário administrador e as regras de
vocabulário ativas: {regras}. A abreviação `ITAL` fica sem regra de propósito, para a IA aprender ao vivo.

## O que esperar

| Notas | Itens | Desfecho |
|---|---|---|
| `nfe_01` a `nfe_08` (fornecedor C, tudo abreviado) | regra | o vocabulário reescreve para uma descrição do histórico |
| `nfe_09` a `nfe_12` (fornecedor A, nome completo) | regra | repetição exata do histórico, sem IA |
| `nfe_13` a `nfe_20` | ia | produtos que o histórico não conhece, a IA propõe e a pessoa aprova |

Total: {regra} itens resolvidos por regra e {ia} enviados à IA. O detalhe por item está em `esperado.json`.

## Roteiro

1. Entrar com o administrador da demonstração e selecionar o caso.
2. Enviar os 20 XMLs.
3. Normalizar (com `AGENTE_MODO=ativo` os itens da regra não vão ao modelo).
4. Aprovar as sugestões da IA e abrir a aba de vocabulário para ver as regras novas propostas (por exemplo `ITAL`).

## Cuidado

O caso é o mesmo do roteiro de avaliação (`python -m app.scripts.avaliar_agente`). O histórico da demonstração muda a
linha de base dessa avaliação, então a avaliação formal deve rodar em banco limpo ou em outro caso.
"""


if __name__ == "__main__":
    sys.exit(verificar()) if "--verificar" in sys.argv else gerar()
