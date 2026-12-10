"""agente_de_normalizacao

Revision ID: b7f2a9c4d1e8
Revises: a6d1c8e4f2b9
Create Date: 2026-12-10 00:00:00.000000

Única migration do agente de normalização
(docs/agente-normalizacao/rodadas/R0-contratos.md). Compatível com o código
anterior: duas tabelas novas que ele ignora e colunas novas em
`sugestoes_normalizacao`, nulas ou com server_default. String em vez de Enum
MySQL para não depender de ALTER de enum.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'b7f2a9c4d1e8'
down_revision: Union[str, Sequence[str], None] = 'a6d1c8e4f2b9'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_CONTADORES_CICLO = (
    'chaves_pendentes', 'itens_pendentes', 'resolvidas_sim_exato', 'resolvidas_vocabulario',
    'sugestoes_regra', 'enviadas_ia', 'sugestoes_ia', 'chamadas_ia',
    'tokens_entrada', 'tokens_saida', 'tokens_cache_criacao', 'tokens_cache_leitura',
)

_FKS_SUGESTOES = (
    ('fk_sugestoes_canonico_previsto', 'produtos_canonicos', 'canonico_previsto_id', None),
    ('fk_sugestoes_primeira_revisao_canonico', 'produtos_canonicos', 'primeira_revisao_canonico_id', None),
    ('fk_sugestoes_ciclo', 'ciclos_agente', 'ciclo_id', 'SET NULL'),
)


def _colunas_sugestoes() -> list[sa.Column]:
    return [
        sa.Column('origem', sa.String(length=5), server_default='ia', nullable=False),
        sa.Column('classe_triagem', sa.String(length=12), nullable=True),
        sa.Column('motivo_triagem', sa.String(length=500), nullable=True),
        sa.Column('canonico_previsto_id', sa.Integer(), nullable=True),
        sa.Column('regras_aplicadas', sa.Text(), nullable=True),
        sa.Column('mapeamentos_ia', sa.Text(), nullable=True),
        sa.Column('primeira_revisao_status', sa.String(length=10), nullable=True),
        sa.Column('primeira_revisao_canonico_id', sa.Integer(), nullable=True),
        sa.Column('primeira_revisao_em', sa.DateTime(), nullable=True),
        sa.Column('ciclo_id', sa.Integer(), nullable=True),
    ]


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'ciclos_agente',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('cliente_caso_id', sa.Integer(), nullable=False),
        sa.Column('modo', sa.String(length=10), nullable=False),
        sa.Column('disparo', sa.String(length=10), nullable=False),
        sa.Column('iniciado_em', sa.DateTime(), nullable=False),
        sa.Column('encerrado_em', sa.DateTime(), nullable=True),
        sa.Column('status', sa.String(length=30), server_default='em_andamento', nullable=False),
        *[
            sa.Column(nome, sa.Integer(), server_default=sa.text('0'), nullable=False)
            for nome in _CONTADORES_CICLO
        ],
        sa.Column('task_id', sa.String(length=155), nullable=True),
        sa.ForeignKeyConstraint(['cliente_caso_id'], ['clientes_casos.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_ciclos_agente_caso_inicio', 'ciclos_agente', ['cliente_caso_id', 'iniciado_em'], unique=False
    )

    op.create_table(
        'regras_vocabulario',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('cliente_caso_id', sa.Integer(), nullable=False),
        sa.Column('termo_origem', sa.String(length=120), nullable=False),
        sa.Column('termo_destino', sa.String(length=120), nullable=False),
        sa.Column('status', sa.String(length=12), server_default='proposta', nullable=False),
        sa.Column('sugestao_origem_id', sa.Integer(), nullable=True),
        sa.Column('previa', sa.Text(), nullable=True),
        sa.Column('motivo_rejeicao', sa.String(length=500), nullable=True),
        sa.Column('substitui_regra_id', sa.Integer(), nullable=True),
        sa.Column('criado_por_usuario_id', sa.Integer(), nullable=True),
        sa.Column('revisado_por_usuario_id', sa.Integer(), nullable=True),
        sa.Column('revisado_em', sa.DateTime(), nullable=True),
        sa.Column('vezes_usada', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('criado_em', sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(['cliente_caso_id'], ['clientes_casos.id']),
        sa.ForeignKeyConstraint(['sugestao_origem_id'], ['sugestoes_normalizacao.id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['substitui_regra_id'], ['regras_vocabulario.id']),
        sa.ForeignKeyConstraint(['criado_por_usuario_id'], ['usuarios.id']),
        sa.ForeignKeyConstraint(['revisado_por_usuario_id'], ['usuarios.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    op.create_index(
        'ix_regras_vocabulario_caso_status', 'regras_vocabulario', ['cliente_caso_id', 'status'], unique=False
    )
    op.create_index(
        'ix_regras_vocabulario_caso_origem', 'regras_vocabulario', ['cliente_caso_id', 'termo_origem'],
        unique=False,
    )

    for coluna in _colunas_sugestoes():
        op.add_column('sugestoes_normalizacao', coluna)
    op.create_index('ix_sugestoes_normalizacao_ciclo_id', 'sugestoes_normalizacao', ['ciclo_id'], unique=False)
    for nome, tabela, coluna, ondelete in _FKS_SUGESTOES:
        op.create_foreign_key(nome, 'sugestoes_normalizacao', tabela, [coluna], ['id'], ondelete=ondelete)


def downgrade() -> None:
    """Downgrade schema."""
    # O código anterior trataria uma sugestão de regra como sugestão da IA.
    tem_sugestao_de_regra = op.get_bind().execute(
        sa.text("SELECT 1 FROM sugestoes_normalizacao WHERE origem = 'regra' LIMIT 1")
    ).first()
    if tem_sugestao_de_regra is not None:
        raise RuntimeError(
            "Há sugestões de origem 'regra'. Remova-as antes de desfazer a migration do agente."
        )

    # Aponta para sugestoes_normalizacao: sai primeiro.
    op.drop_table('regras_vocabulario')

    # FKs, depois o índice, depois as colunas (o MySQL recusa remover índice
    # que ainda sustenta FK, erro 1553).
    for nome, *_ in _FKS_SUGESTOES:
        op.drop_constraint(nome, 'sugestoes_normalizacao', type_='foreignkey')
    op.drop_index('ix_sugestoes_normalizacao_ciclo_id', table_name='sugestoes_normalizacao')
    for coluna in reversed(_colunas_sugestoes()):
        op.drop_column('sugestoes_normalizacao', coluna.name)

    op.drop_table('ciclos_agente')
