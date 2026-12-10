"""execucoes_reprocessamento; usuario_id nullable e reprocessamento_id em logs_auditoria

Revision ID: d9a4e2b7c1f6
Revises: c7e3a9d1f5b2
Create Date: 2026-10-22 00:00:00.000000

Compatível com o código anterior: tabela nova que ele ignora; a coluna
reprocessamento_id é nullable e usuario_id só passa a aceitar NULL (o código
anterior sempre grava um usuário). O join interno antigo de
routes_auditoria apenas esconderia as linhas do sistema (sem usuário).

Downgrade: as linhas de logs_auditoria sem usuário (log do sistema) são
APAGADAS, porque usuario_id volta a ser NOT NULL.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'd9a4e2b7c1f6'
down_revision: Union[str, Sequence[str], None] = 'c7e3a9d1f5b2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'execucoes_reprocessamento',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('nome', sa.String(length=120), nullable=False),
        sa.Column('escopo', sa.String(length=10), nullable=False),
        sa.Column('cliente_caso_id', sa.Integer(), nullable=True),
        sa.Column('disparado_por_id', sa.Integer(), nullable=True),
        sa.Column('origem_id', sa.Integer(), nullable=True),
        sa.Column('status', sa.String(length=20), nullable=False),
        sa.Column('iniciado_em', sa.DateTime(), nullable=False),
        sa.Column('terminado_em', sa.DateTime(), nullable=True),
        sa.Column('resultado', sa.Text(), nullable=True),
        sa.Column('erro', sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(['cliente_caso_id'], ['clientes_casos.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['disparado_por_id'], ['usuarios.id']),
        sa.ForeignKeyConstraint(['origem_id'], ['execucoes_reprocessamento.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(op.f('ix_execucoes_reprocessamento_nome'), 'execucoes_reprocessamento', ['nome'], unique=False)
    op.add_column('logs_auditoria', sa.Column('reprocessamento_id', sa.Integer(), nullable=True))
    op.create_foreign_key(
        'fk_logs_auditoria_reprocessamento_id',
        'logs_auditoria', 'execucoes_reprocessamento',
        ['reprocessamento_id'], ['id'],
    )
    op.alter_column('logs_auditoria', 'usuario_id', existing_type=sa.Integer(), nullable=True)


def downgrade() -> None:
    """Downgrade schema."""
    # Logs do sistema não cabem mais com usuario_id NOT NULL.
    op.execute('DELETE FROM logs_auditoria WHERE usuario_id IS NULL')
    op.alter_column('logs_auditoria', 'usuario_id', existing_type=sa.Integer(), nullable=False)
    op.drop_constraint('fk_logs_auditoria_reprocessamento_id', 'logs_auditoria', type_='foreignkey')
    op.drop_column('logs_auditoria', 'reprocessamento_id')
    op.drop_index(op.f('ix_execucoes_reprocessamento_nome'), table_name='execucoes_reprocessamento')
    op.drop_table('execucoes_reprocessamento')
