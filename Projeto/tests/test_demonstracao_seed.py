"""Histórico da demonstração: idempotência da semeadura e desfecho das 20 notas da apresentação."""
import sqlalchemy as sa

from app.models.models import ClienteCaso, RegraVocabulario, RoleUsuario, StatusCadastro, Usuario
from app.scripts import dados_demonstracao as dados
from app.scripts.semear_demonstracao import EMAIL_ADMIN, remover_historico, semear_historico
from tests.gerar_notas_apresentacao import decisoes_offline


def _preparar(db):
    db.add_all([
        ClienteCaso(nome_cliente=dados.CLIENTE_NOME, cnpj_cliente=dados.CLIENTE_CNPJ),
        Usuario(nome="Admin", email=EMAIL_ADMIN, hashed_password="x", role=RoleUsuario.ADMINISTRADOR,
                status_cadastro=StatusCadastro.APROVADO, is_active=True, is_superuser=True, is_verified=True),
    ])
    db.flush()


def _contagens(db):
    return [db.execute(sa.text(f"SELECT COUNT(*) FROM {t}")).scalar() for t in
            ("notas", "itens_nota", "produtos_canonicos", "regras_vocabulario")]


def test_semeia_cem_notas_e_e_idempotente(db_session_factory):
    with db_session_factory() as db:
        _preparar(db)
        criados = semear_historico(db.connection())
        assert criados == {"canonicos": 16, "notas": 100, "regras": len(dados.vocabulario())}
        antes = _contagens(db)
        assert antes[0] == 100 and antes[2] == 16
        assert semear_historico(db.connection()) == {"canonicos": 0, "notas": 0, "regras": 0}
        assert _contagens(db) == antes
        assert db.query(RegraVocabulario).filter_by(status="ativa").count() == len(dados.vocabulario())
        assert db.execute(sa.text("SELECT COUNT(*) FROM itens_nota WHERE produto_canonico_id IS NULL")).scalar() == 0


def test_sem_caso_ou_admin_nao_faz_nada(db_session_factory):
    with db_session_factory() as db:
        assert semear_historico(db.connection()) == {"canonicos": 0, "notas": 0, "regras": 0}


def test_remover_desfaz_o_seed(db_session_factory):
    with db_session_factory() as db:
        _preparar(db)
        semear_historico(db.connection())
        remover_historico(db.connection())
        assert _contagens(db) == [0, 0, 0, 0]


def test_notas_da_apresentacao_tem_o_desfecho_prometido():
    resultado = decisoes_offline()
    assert len(resultado) == 40
    assert all((v["real"] is not None) == (v["esperado"] == "regra") for v in resultado.values())
