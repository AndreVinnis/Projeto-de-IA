"""papel SUPERADMINISTRADOR em usuarios

Revision ID: f1b7c3e9a2d5
Revises: a8f73b976685
Create Date: 2026-10-14 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'f1b7c3e9a2d5'
down_revision: Union[str, Sequence[str], None] = 'a8f73b976685'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column(
        'usuarios',
        'role',
        existing_type=sa.Enum('COMUM', 'ADMINISTRADOR', name='roleusuario'),
        type_=sa.Enum('COMUM', 'ADMINISTRADOR', 'SUPERADMINISTRADOR', name='roleusuario'),
        existing_nullable=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    # Rebaixa antes de encolher o enum: o MySQL recusaria (ou zeraria) o
    # valor que deixa de existir.
    op.execute("UPDATE usuarios SET role = 'ADMINISTRADOR' WHERE role = 'SUPERADMINISTRADOR'")
    op.alter_column(
        'usuarios',
        'role',
        existing_type=sa.Enum('COMUM', 'ADMINISTRADOR', 'SUPERADMINISTRADOR', name='roleusuario'),
        type_=sa.Enum('COMUM', 'ADMINISTRADOR', name='roleusuario'),
        existing_nullable=False,
    )
