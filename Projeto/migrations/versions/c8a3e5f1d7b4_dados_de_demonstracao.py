"""dados_de_demonstracao

Revision ID: c8a3e5f1d7b4
Revises: b7f2a9c4d1e8
Create Date: 2026-12-20 00:00:00.000000

Só para a apresentação do clone universitário: cria um administrador
(usuarioadmin@email.com / 12345678) e o caso "CLIENTE EXEMPLO LTDA" com o
CNPJ destinatário das notas sintéticas de tests/fixtures/avaliacao_agente.
Não altera esquema e é idempotente: se o e-mail ou o caso já existirem, não
mexe neles. NÃO deve ser levada a um ambiente com dados reais (senha pública).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from fastapi_users.password import PasswordHelper


# revision identifiers, used by Alembic.
revision: str = 'c8a3e5f1d7b4'
down_revision: Union[str, Sequence[str], None] = 'b7f2a9c4d1e8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

EMAIL_ADMIN = "usuarioadmin@email.com"
SENHA_ADMIN = "12345678"
NOME_CASO = "CLIENTE EXEMPLO LTDA"
IDENTIFICACAO_CASO = "Caso de demonstração"
CNPJ_CASO = "98765432000198"


def upgrade() -> None:
    conexao = op.get_bind()

    if conexao.execute(
        sa.text("SELECT 1 FROM usuarios WHERE email = :email"), {"email": EMAIL_ADMIN}
    ).first() is None:
        conexao.execute(
            sa.text(
                "INSERT INTO usuarios (email, hashed_password, is_active, is_superuser, "
                "is_verified, nome, role, status_cadastro, criado_em) VALUES "
                "(:email, :senha, 1, 1, 1, :nome, 'ADMINISTRADOR', 'APROVADO', NOW())"
            ),
            {
                "email": EMAIL_ADMIN,
                "senha": PasswordHelper().hash(SENHA_ADMIN),
                "nome": "Administrador de demonstração",
            },
        )

    if conexao.execute(
        sa.text("SELECT 1 FROM clientes_casos WHERE cnpj_cliente = :cnpj AND nome_cliente = :nome"),
        {"cnpj": CNPJ_CASO, "nome": NOME_CASO},
    ).first() is None:
        conexao.execute(
            sa.text(
                "INSERT INTO clientes_casos (nome_cliente, identificacao_caso, cnpj_cliente, criado_em) "
                "VALUES (:nome, :ident, :cnpj, NOW())"
            ),
            {"nome": NOME_CASO, "ident": IDENTIFICACAO_CASO, "cnpj": CNPJ_CASO},
        )


def downgrade() -> None:
    conexao = op.get_bind()
    # O caso só sai se ninguém importou nota nele; o usuário sai por e-mail (falha alto se outra linha o referenciar).
    conexao.execute(
        sa.text(
            "DELETE FROM clientes_casos WHERE cnpj_cliente = :cnpj AND nome_cliente = :nome "
            "AND NOT EXISTS (SELECT 1 FROM notas WHERE notas.cliente_caso_id = clientes_casos.id)"
        ),
        {"cnpj": CNPJ_CASO, "nome": NOME_CASO},
    )
    conexao.execute(sa.text("DELETE FROM usuarios WHERE email = :email"), {"email": EMAIL_ADMIN})
