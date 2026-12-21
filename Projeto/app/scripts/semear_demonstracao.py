"""
Grava no banco o histórico da demonstração (dados de `dados_demonstracao.py`): 16 canônicos,
100 notas com itens já vinculados e as regras de vocabulário ativas.

Usa SQL direto (`sqlalchemy.text`) sobre uma conexão, e não o ORM, porque é chamado por uma
migration: o modelo de hoje pode ter colunas que a migration de amanhã ainda vai criar, e um
INSERT do ORM quebraria um banco novo. Só lista as colunas que já existiam neste ponto da cadeia.

Idempotente: o que já existe (canônico por nome, nota por chave, regra por termo de origem) não é
tocado. Não faz commit: quem chama decide (a migration deixa o Alembic, o script faz o seu).
"""

from datetime import datetime

import sqlalchemy as sa

from app.contagem.marca import marca_na_descricao
from app.scripts import dados_demonstracao as dados

EMAIL_ADMIN = "usuarioadmin@email.com"
NOME_CASO = dados.CLIENTE_NOME
CNPJ_CASO = dados.CLIENTE_CNPJ
ARQUIVO_ORIGEM = "demonstracao/historico"


def _id(conexao, sql: str, parametros: dict) -> int | None:
    linha = conexao.execute(sa.text(sql), parametros).first()
    return linha[0] if linha else None


def semear_historico(conexao) -> dict[str, int]:
    """Cria o que faltar. Devolve quantos canônicos, notas e regras foram criados agora."""
    criados = {"canonicos": 0, "notas": 0, "regras": 0}
    caso_id = _id(
        conexao, "SELECT id FROM clientes_casos WHERE cnpj_cliente = :c AND nome_cliente = :n",
        {"c": CNPJ_CASO, "n": NOME_CASO},
    )
    admin_id = _id(conexao, "SELECT id FROM usuarios WHERE email = :e", {"e": EMAIL_ADMIN})
    if caso_id is None or admin_id is None:
        return criados
    agora = datetime.utcnow()

    canonicos: dict[str, int] = {}
    for produto_id in dados.HISTORICO_IDS:
        produto = dados.PRODUTOS[produto_id]
        existente = _id(
            conexao,
            "SELECT id FROM produtos_canonicos WHERE cliente_caso_id = :c AND nome_canonico = :n",
            {"c": caso_id, "n": produto.nome_canonico},
        )
        if existente is None:
            conexao.execute(
                sa.text(
                    "INSERT INTO produtos_canonicos (cliente_caso_id, nome_canonico, marca, unidade_contagem, criado_em) "
                    "VALUES (:c, :n, :m, 'KG', :agora)"
                ),
                {"c": caso_id, "n": produto.nome_canonico, "m": produto.marca, "agora": agora},
            )
            existente = _id(
                conexao,
                "SELECT id FROM produtos_canonicos WHERE cliente_caso_id = :c AND nome_canonico = :n",
                {"c": caso_id, "n": produto.nome_canonico},
            )
            criados["canonicos"] += 1
        canonicos[produto_id] = existente

    chaves_existentes = {
        linha[0] for linha in conexao.execute(
            sa.text("SELECT chave_acesso FROM notas WHERE chave_acesso LIKE '352611%'")
        )
    }
    for nota in dados.historico():
        if nota.chave in chaves_existentes:
            continue
        conexao.execute(
            sa.text(
                "INSERT INTO notas (chave_acesso, tipo, numero, serie, data_emissao, emitente_cnpj, emitente_nome, "
                "destinatario_cnpj, destinatario_nome, valor_total, cliente_caso_id, arquivo_origem, situacao, "
                "tp_nf, fin_nfe, natureza_operacao, criado_em) VALUES "
                "(:chave, 'ENTRADA', :numero, '1', :emissao, :ecnpj, :enome, :dcnpj, :dnome, :total, :caso, "
                ":arquivo, 'AUTORIZADA', 1, 1, 'COMPRA PARA COMERCIALIZACAO', :agora)"
            ),
            {
                "chave": nota.chave, "numero": nota.numero, "emissao": nota.emissao,
                "ecnpj": nota.emitente_cnpj, "enome": nota.emitente_nome,
                "dcnpj": dados.CLIENTE_CNPJ, "dnome": dados.CLIENTE_NOME,
                "total": nota.valor_total, "caso": caso_id, "arquivo": f"{ARQUIVO_ORIGEM}/{nota.numero}.xml",
                "agora": agora,
            },
        )
        nota_id = _id(conexao, "SELECT id FROM notas WHERE chave_acesso = :k", {"k": nota.chave})
        linhas = []
        for numero_item, item in enumerate(nota.itens, start=1):
            produto = dados.PRODUTOS[item.produto_id]
            marca = marca_na_descricao(item.descricao)
            linhas.append({
                "nota": nota_id, "n": numero_item, "cprod": f"{produto.id}{numero_item}",
                "desc": item.descricao, "ncm": produto.ncm, "qtd": item.quantidade,
                "vun": item.preco, "vtot": round(item.quantidade * item.preco, 2),
                "marca": marca, "origem": "descricao" if marca else None,
                "canonico": canonicos[item.produto_id],
            })
        conexao.execute(
            sa.text(
                "INSERT INTO itens_nota (nota_id, numero_item, codigo_produto, descricao_original, ncm, cfop, unidade, "
                "quantidade, valor_unitario, valor_total, cean, cean_trib, unidade_trib, quantidade_trib, "
                "marca, marca_origem, produto_canonico_id) VALUES "
                "(:nota, :n, :cprod, :desc, :ncm, '1102', 'KG', :qtd, :vun, :vtot, 'SEM GTIN', 'SEM GTIN', 'KG', :qtd, "
                ":marca, :origem, :canonico)"
            ),
            linhas,
        )
        criados["notas"] += 1

    for origem, destino in dados.vocabulario():
        if _id(
            conexao,
            "SELECT id FROM regras_vocabulario WHERE cliente_caso_id = :c AND termo_origem = :o",
            {"c": caso_id, "o": origem},
        ) is not None:
            continue
        conexao.execute(
            sa.text(
                "INSERT INTO regras_vocabulario (cliente_caso_id, termo_origem, termo_destino, status, "
                "criado_por_usuario_id, revisado_por_usuario_id, revisado_em, vezes_usada, criado_em) VALUES "
                "(:c, :o, :d, 'ativa', :u, :u, :agora, 0, :agora)"
            ),
            {"c": caso_id, "o": origem, "d": destino, "u": admin_id, "agora": agora},
        )
        criados["regras"] += 1
    return criados


def remover_historico(conexao) -> None:
    """Desfaz `semear_historico` sem tocar no que uma pessoa fez depois: nota só sai se for do seed,
    regra só se o seed a criou e nada a usou, canônico só se ficou sem item."""
    caso_id = _id(
        conexao, "SELECT id FROM clientes_casos WHERE cnpj_cliente = :c AND nome_cliente = :n",
        {"c": CNPJ_CASO, "n": NOME_CASO},
    )
    if caso_id is None:
        return
    chaves = [{"k": nota.chave} for nota in dados.historico()]
    for sql in (
        "DELETE FROM sugestoes_normalizacao WHERE item_nota_id IN "
        "(SELECT itens_nota.id FROM itens_nota JOIN notas ON notas.id = itens_nota.nota_id WHERE notas.chave_acesso = :k)",
        "DELETE FROM itens_nota WHERE nota_id IN (SELECT id FROM notas WHERE chave_acesso = :k)",
        "DELETE FROM arquivos_lote WHERE nota_id IN (SELECT id FROM notas WHERE chave_acesso = :k)",
        "DELETE FROM notas WHERE chave_acesso = :k",
    ):
        conexao.execute(sa.text(sql), chaves)
    conexao.execute(
        sa.text(
            "DELETE FROM regras_vocabulario WHERE cliente_caso_id = :c AND vezes_usada = 0 "
            "AND criado_por_usuario_id IN (SELECT id FROM usuarios WHERE email = :e) AND termo_origem = :o"
        ),
        [{"c": caso_id, "e": EMAIL_ADMIN, "o": origem} for origem, _ in dados.vocabulario()],
    )
    conexao.execute(
        sa.text(
            "DELETE FROM produtos_canonicos WHERE cliente_caso_id = :c AND nome_canonico = :n "
            "AND NOT EXISTS (SELECT 1 FROM itens_nota WHERE itens_nota.produto_canonico_id = produtos_canonicos.id) "
            "AND NOT EXISTS (SELECT 1 FROM sugestoes_normalizacao s WHERE s.produto_canonico_sugerido_id = produtos_canonicos.id)"
        ),
        [{"c": caso_id, "n": dados.PRODUTOS[i].nome_canonico} for i in dados.HISTORICO_IDS],
    )
