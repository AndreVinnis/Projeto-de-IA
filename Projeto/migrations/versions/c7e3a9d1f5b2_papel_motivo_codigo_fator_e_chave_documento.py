"""papel, motivo_codigo e fator em contagem_itens; chave_documento em eventos_nfe

Revision ID: c7e3a9d1f5b2
Revises: b5c2d8e1f3a7
Create Date: 2026-10-20 00:00:00.000000

Compatível com o código anterior: todas as colunas são nullable e nenhuma
é lida por ele. contagem_itens é tabela derivada (regravada a cada
recálculo); as linhas antigas ficam com as colunas novas NULL até o
próximo recálculo do caso. eventos_nfe.chave_documento (chCTe/chMDFe do
detEvento) é preenchida pelo worker nos eventos novos e por
reprocessar_campos_auditoria nos antigos.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c7e3a9d1f5b2'
down_revision: Union[str, Sequence[str], None] = 'b5c2d8e1f3a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('contagem_itens', sa.Column('papel', sa.String(length=30), nullable=True))
    op.add_column('contagem_itens', sa.Column('motivo_codigo', sa.String(length=40), nullable=True))
    op.add_column('contagem_itens', sa.Column('fator', sa.Numeric(precision=15, scale=6), nullable=True))
    op.add_column('eventos_nfe', sa.Column('chave_documento', sa.String(length=44), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('eventos_nfe', 'chave_documento')
    op.drop_column('contagem_itens', 'fator')
    op.drop_column('contagem_itens', 'motivo_codigo')
    op.drop_column('contagem_itens', 'papel')
