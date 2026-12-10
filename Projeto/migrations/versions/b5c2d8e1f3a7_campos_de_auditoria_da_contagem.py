"""campos de auditoria da contagem (notas, itens, referencias, eventos, contagem_itens)

Revision ID: b5c2d8e1f3a7
Revises: f1b7c3e9a2d5
Create Date: 2026-10-19 00:00:00.000000

Compatível com o código anterior: tudo que entra é nullable ou tem
server_default. eventos_nfe.protocolo continua nullable no banco (só ganha
server_default '' e os NULL viram ''): o código anterior grava NULL explícito
quando o evento não tem protocolo, e um NOT NULL quebraria esse evento num
rollback de imagem. O código novo nunca grava NULL (model nullable=False).

Tamanho da nova unique de eventos_nfe (utf8mb4, 4 bytes/char):
cliente_caso_id 4 + chave_acesso 44*4=176 + tipo_evento 6*4=24 +
numero_sequencia 4 + cstat 3*4=12 + protocolo 20*4=80 +
chave_referenciadora 44*4=176 = 476 bytes, bem abaixo do limite de 3072.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b5c2d8e1f3a7'
down_revision: Union[str, Sequence[str], None] = 'f1b7c3e9a2d5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    # --- notas ---
    op.add_column('notas', sa.Column('tp_nf', sa.SmallInteger(), nullable=True))
    op.add_column('notas', sa.Column('fin_nfe', sa.SmallInteger(), nullable=True))
    op.add_column('notas', sa.Column('natureza_operacao', sa.String(length=120), nullable=True))
    op.add_column('notas', sa.Column('modalidade_frete', sa.SmallInteger(), nullable=True))
    op.add_column('notas', sa.Column('tem_transporte', sa.Boolean(), nullable=True))

    # --- notas_referencias ---
    op.create_table(
        'notas_referencias',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('nota_id', sa.Integer(), nullable=False),
        sa.Column('chave_referenciada', sa.String(length=44), nullable=False),
        sa.ForeignKeyConstraint(['nota_id'], ['notas.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('nota_id', 'chave_referenciada', name='uq_nota_referencia_nota_chave'),
    )
    op.create_index(
        op.f('ix_notas_referencias_chave_referenciada'),
        'notas_referencias',
        ['chave_referenciada'],
        unique=False,
    )

    # --- itens_nota ---
    op.add_column('itens_nota', sa.Column('cean', sa.String(length=14), nullable=True))
    op.add_column('itens_nota', sa.Column('cean_trib', sa.String(length=14), nullable=True))
    op.add_column('itens_nota', sa.Column('unidade_trib', sa.String(length=10), nullable=True))
    op.add_column(
        'itens_nota', sa.Column('quantidade_trib', sa.Numeric(precision=15, scale=4), nullable=True)
    )
    op.add_column('itens_nota', sa.Column('marca', sa.String(length=80), nullable=True))
    op.add_column('itens_nota', sa.Column('marca_origem', sa.String(length=20), nullable=True))
    op.add_column('itens_nota', sa.Column('marca_evidencia', sa.String(length=500), nullable=True))

    # --- produtos_canonicos ---
    op.add_column('produtos_canonicos', sa.Column('marca', sa.String(length=80), nullable=True))

    # --- eventos_nfe ---
    op.add_column(
        'eventos_nfe',
        sa.Column('chave_referenciadora', sa.String(length=44), nullable=False, server_default=''),
    )
    # NULL não colide em índice único: antes de entrar na unique, protocolo
    # vira "". A coluna fica nullable por compatibilidade com o código anterior.
    op.execute("UPDATE eventos_nfe SET protocolo = '' WHERE protocolo IS NULL")
    op.alter_column(
        'eventos_nfe',
        'protocolo',
        existing_type=sa.String(length=20),
        existing_nullable=True,
        server_default='',
    )
    # Cria a nova unique ANTES de dropar a antiga: no MySQL, a antiga também
    # sustenta a FK de cliente_caso_id (sua coluna inicial) e dropá-la sozinha
    # pode falhar com "needed in a foreign key constraint".
    op.create_unique_constraint(
        'uq_evento_caso_chave_tipo_seq_cstat_prot',
        'eventos_nfe',
        [
            'cliente_caso_id', 'chave_acesso', 'tipo_evento', 'numero_sequencia',
            'cstat', 'protocolo', 'chave_referenciadora',
        ],
    )
    op.drop_constraint('uq_evento_caso_chave_tipo_seq_cstat', 'eventos_nfe', type_='unique')

    # --- contagem_itens ---
    op.create_table(
        'contagem_itens',
        sa.Column('item_nota_id', sa.Integer(), nullable=False),
        sa.Column('cliente_caso_id', sa.Integer(), nullable=False),
        sa.Column('situacao', sa.String(length=30), nullable=False),
        sa.Column('motivo', sa.String(length=500), nullable=True),
        sa.Column('quantidade_convertida', sa.Numeric(precision=15, scale=4), nullable=True),
        sa.Column('unidade_final', sa.String(length=10), nullable=True),
        sa.Column('fator_descricao', sa.String(length=255), nullable=True),
        sa.Column('quantidade_descontada', sa.Numeric(precision=15, scale=4), nullable=True),
        sa.Column('item_compra_id', sa.Integer(), nullable=True),
        sa.Column('produto_canonico_id', sa.Integer(), nullable=True),
        sa.Column('alertas', sa.Text(), nullable=True),
        sa.Column('calculado_em', sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(['item_nota_id'], ['itens_nota.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['cliente_caso_id'], ['clientes_casos.id']),
        sa.ForeignKeyConstraint(['item_compra_id'], ['itens_nota.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['produto_canonico_id'], ['produtos_canonicos.id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('item_nota_id'),
    )
    op.create_index(
        op.f('ix_contagem_itens_cliente_caso_id'), 'contagem_itens', ['cliente_caso_id'], unique=False
    )
    op.create_index(
        op.f('ix_contagem_itens_produto_canonico_id'), 'contagem_itens', ['produto_canonico_id'], unique=False
    )


def downgrade() -> None:
    """Downgrade schema."""
    # DROP TABLE já leva índices e FKs junto (ver a8f73b976685).
    op.drop_table('contagem_itens')

    # Eventos que só diferem por protocolo/chave referenciadora (ex: 410300)
    # violariam a unique antiga. Mantém o de menor id de cada grupo -- único
    # jeito de voltar ao schema anterior sem falhar no meio (DDL do MySQL não
    # é transacional).
    op.execute(
        "DELETE e1 FROM eventos_nfe e1 JOIN eventos_nfe e2 "
        "ON e1.cliente_caso_id = e2.cliente_caso_id "
        "AND e1.chave_acesso = e2.chave_acesso "
        "AND e1.tipo_evento = e2.tipo_evento "
        "AND e1.numero_sequencia = e2.numero_sequencia "
        "AND e1.cstat = e2.cstat "
        "AND e1.id > e2.id"
    )
    # Antiga criada antes de dropar a nova, pelo mesmo motivo da FK.
    op.create_unique_constraint(
        'uq_evento_caso_chave_tipo_seq_cstat',
        'eventos_nfe',
        ['cliente_caso_id', 'chave_acesso', 'tipo_evento', 'numero_sequencia', 'cstat'],
    )
    op.drop_constraint('uq_evento_caso_chave_tipo_seq_cstat_prot', 'eventos_nfe', type_='unique')
    op.alter_column(
        'eventos_nfe',
        'protocolo',
        existing_type=sa.String(length=20),
        existing_nullable=True,
        server_default=None,
    )
    op.drop_column('eventos_nfe', 'chave_referenciadora')

    op.drop_column('produtos_canonicos', 'marca')

    op.drop_column('itens_nota', 'marca_evidencia')
    op.drop_column('itens_nota', 'marca_origem')
    op.drop_column('itens_nota', 'marca')
    op.drop_column('itens_nota', 'quantidade_trib')
    op.drop_column('itens_nota', 'unidade_trib')
    op.drop_column('itens_nota', 'cean_trib')
    op.drop_column('itens_nota', 'cean')

    op.drop_table('notas_referencias')

    op.drop_column('notas', 'tem_transporte')
    op.drop_column('notas', 'modalidade_frete')
    op.drop_column('notas', 'natureza_operacao')
    op.drop_column('notas', 'fin_nfe')
    op.drop_column('notas', 'tp_nf')
