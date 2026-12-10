"""regras_conversao_e_unidade_contagem

Revision ID: a6d1c8e4f2b9
Revises: f3c9a7e1b5d2
Create Date: 2026-11-21 00:00:00.000000

Compatível com o código anterior: tabela nova que ele ignora, coluna
`produtos_canonicos.unidade_contagem` com server_default 'KG' (o comportamento
de sempre) e colunas novas, todas nullable, em `contagem_itens`. String em vez
de Enum MySQL para não depender de ALTER de enum.

`regras_conversao` guarda as regras de normalização de quantidade criadas por
humanos (app/contagem/regras_conversao.py). A contagem continua derivada.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a6d1c8e4f2b9'
down_revision: Union[str, Sequence[str], None] = 'f3c9a7e1b5d2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'regras_conversao',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('cliente_caso_id', sa.Integer(), nullable=False),
        sa.Column('escopo', sa.String(length=20), nullable=False),
        sa.Column('item_nota_id', sa.Integer(), nullable=True),
        sa.Column('produto_canonico_id', sa.Integer(), nullable=True),
        sa.Column('familia_unidade', sa.String(length=20), nullable=True),
        sa.Column('contador', sa.Integer(), nullable=True),
        sa.Column('contador_modo', sa.String(length=10), server_default='qualquer', nullable=False),
        sa.Column('origem_peso', sa.String(length=12), server_default='nenhum', nullable=False),
        sa.Column('peso_kg_fixo', sa.Numeric(precision=15, scale=6), nullable=True),
        sa.Column('unidades_por_embalagem', sa.Numeric(precision=15, scale=6), nullable=True),
        sa.Column('usar_contador', sa.Boolean(), server_default=sa.text('0'), nullable=False),
        sa.Column('unidade_alvo', sa.String(length=10), nullable=False),
        sa.Column('ativa', sa.Boolean(), server_default=sa.text('1'), nullable=False),
        sa.Column('observacao', sa.String(length=500), nullable=True),
        sa.Column('substitui_regra_id', sa.Integer(), nullable=True),
        sa.Column('criado_por_id', sa.Integer(), nullable=True),
        sa.Column('criado_em', sa.DateTime(), nullable=False),
        sa.Column('desativada_por_id', sa.Integer(), nullable=True),
        sa.Column('desativada_em', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['cliente_caso_id'], ['clientes_casos.id']),
        sa.ForeignKeyConstraint(['item_nota_id'], ['itens_nota.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['produto_canonico_id'], ['produtos_canonicos.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['substitui_regra_id'], ['regras_conversao.id']),
        sa.ForeignKeyConstraint(['criado_por_id'], ['usuarios.id']),
        sa.ForeignKeyConstraint(['desativada_por_id'], ['usuarios.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        op.f('ix_regras_conversao_cliente_caso_id'), 'regras_conversao', ['cliente_caso_id'], unique=False
    )
    op.create_index(op.f('ix_regras_conversao_ativa'), 'regras_conversao', ['ativa'], unique=False)

    op.add_column(
        'produtos_canonicos',
        sa.Column('unidade_contagem', sa.String(length=5), server_default='KG', nullable=False),
    )

    op.add_column('contagem_itens', sa.Column('origem_fator', sa.String(length=20), nullable=True))
    op.add_column('contagem_itens', sa.Column('regra_conversao_id', sa.Integer(), nullable=True))
    op.add_column('contagem_itens', sa.Column('regra_escopo', sa.String(length=20), nullable=True))
    op.add_column('contagem_itens', sa.Column('motivo_conversao', sa.String(length=40), nullable=True))
    op.add_column(
        'contagem_itens', sa.Column('fator_sugerido', sa.Numeric(precision=15, scale=6), nullable=True)
    )
    op.add_column('contagem_itens', sa.Column('unidade_sugerida', sa.String(length=10), nullable=True))
    op.add_column('contagem_itens', sa.Column('confianca_sugestao', sa.String(length=10), nullable=True))
    op.add_column('contagem_itens', sa.Column('evidencia_sugestao', sa.String(length=500), nullable=True))
    op.add_column(
        'contagem_itens', sa.Column('peso_lido_kg', sa.Numeric(precision=15, scale=6), nullable=True)
    )
    op.create_foreign_key(
        'fk_contagem_itens_regra_conversao_id', 'contagem_itens', 'regras_conversao',
        ['regra_conversao_id'], ['id'], ondelete='SET NULL',
    )


def downgrade() -> None:
    """Downgrade schema."""
    # A FK de contagem_itens para regras_conversao sai antes da tabela. O índice
    # que o MySQL criou para ela some junto com a coluna (drop_column).
    op.drop_constraint('fk_contagem_itens_regra_conversao_id', 'contagem_itens', type_='foreignkey')
    op.drop_column('contagem_itens', 'peso_lido_kg')
    op.drop_column('contagem_itens', 'evidencia_sugestao')
    op.drop_column('contagem_itens', 'confianca_sugestao')
    op.drop_column('contagem_itens', 'unidade_sugerida')
    op.drop_column('contagem_itens', 'fator_sugerido')
    op.drop_column('contagem_itens', 'motivo_conversao')
    op.drop_column('contagem_itens', 'regra_escopo')
    op.drop_column('contagem_itens', 'regra_conversao_id')
    op.drop_column('contagem_itens', 'origem_fator')

    op.drop_column('produtos_canonicos', 'unidade_contagem')

    # Só o drop_table: os índices sustentam FKs (MySQL recusa DROP INDEX, 1553).
    op.drop_table('regras_conversao')
