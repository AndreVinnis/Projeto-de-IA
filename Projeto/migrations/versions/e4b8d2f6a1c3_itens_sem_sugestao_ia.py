"""ia_sem_sugestao_em e ia_sem_sugestao_motivo em itens_nota

Revision ID: e4b8d2f6a1c3
Revises: d9a4e2b7c1f6
Create Date: 2026-10-24 00:00:00.000000

Compatível com o código anterior: as duas colunas são nullable e nenhuma é
lida por ele. Marcam o item que a IA tentou normalizar e não conseguiu
sugerir (o item não ganha SugestaoNormalizacao, então sem a marca voltaria
ao Claude em todo clique de "Normalizar"). Itens antigos ficam NULL e seguem
elegíveis.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'e4b8d2f6a1c3'
down_revision: Union[str, Sequence[str], None] = 'd9a4e2b7c1f6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('itens_nota', sa.Column('ia_sem_sugestao_em', sa.DateTime(), nullable=True))
    op.add_column('itens_nota', sa.Column('ia_sem_sugestao_motivo', sa.String(length=40), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('itens_nota', 'ia_sem_sugestao_motivo')
    op.drop_column('itens_nota', 'ia_sem_sugestao_em')
