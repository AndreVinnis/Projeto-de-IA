"""aprovacoes_filtro_normalizacao

Revision ID: f3c9a7e1b5d2
Revises: e4b8d2f6a1c3
Create Date: 2026-10-31 00:00:00.000000

Compatível com o código anterior: tabela nova que ele ignora. Guarda um
registro por item aprovado pelo filtro por nome antes da normalização
(app/contagem/filtro_nomes.py), ligado ao LogAuditoria da execução.
Item e caso ficam SET NULL ao serem apagados: a auditoria sobrevive.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f3c9a7e1b5d2'
down_revision: Union[str, Sequence[str], None] = 'e4b8d2f6a1c3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'aprovacoes_filtro_normalizacao',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('log_auditoria_id', sa.Integer(), nullable=False),
        sa.Column('cliente_caso_id', sa.Integer(), nullable=True),
        sa.Column('item_nota_id', sa.Integer(), nullable=True),
        sa.Column('descricao_original', sa.String(length=500), nullable=False),
        sa.Column('termo_correspondente', sa.String(length=200), nullable=False),
        sa.Column('similaridade', sa.Numeric(precision=5, scale=4), nullable=False),
        sa.Column('criado_em', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['log_auditoria_id'], ['logs_auditoria.id']),
        sa.ForeignKeyConstraint(['cliente_caso_id'], ['clientes_casos.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['item_nota_id'], ['itens_nota.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        op.f('ix_aprovacoes_filtro_normalizacao_log_auditoria_id'),
        'aprovacoes_filtro_normalizacao', ['log_auditoria_id'], unique=False,
    )
    op.create_index(
        op.f('ix_aprovacoes_filtro_normalizacao_cliente_caso_id'),
        'aprovacoes_filtro_normalizacao', ['cliente_caso_id'], unique=False,
    )
    op.create_index(
        op.f('ix_aprovacoes_filtro_normalizacao_item_nota_id'),
        'aprovacoes_filtro_normalizacao', ['item_nota_id'], unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Só o drop_table: cada índice é o que sustenta uma FK, e o MySQL recusa
    # DROP INDEX nele (erro 1553). A tabela leva índices e FKs junto.
    op.drop_table('aprovacoes_filtro_normalizacao')
