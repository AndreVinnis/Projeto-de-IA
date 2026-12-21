"""
Garante os dados de demonstração do clone universitário (administrador, caso das
notas sintéticas, e o histórico de 100 notas com canônicos e vocabulário ativo,
ver `semear_demonstracao.py`). Idempotente: roda a cada início do container `api`
e só cria o que não existir. Mesmos dados da migration `c8a3e5f1d7b4`.

    docker compose exec api python -m app.scripts.garantir_demonstracao
"""

from fastapi_users.password import PasswordHelper

from app.core.database import SessionLocal
from app.models.models import ClienteCaso, RoleUsuario, StatusCadastro, Usuario
from app.scripts.semear_demonstracao import semear_historico

EMAIL_ADMIN = "usuarioadmin@email.com"
SENHA_ADMIN = "12345678"
NOME_CASO = "CLIENTE EXEMPLO LTDA"
IDENTIFICACAO_CASO = "Caso de demonstração"
CNPJ_CASO = "98765432000198"


def garantir() -> list[str]:
    criados: list[str] = []
    db = SessionLocal()
    try:
        if db.query(Usuario).filter_by(email=EMAIL_ADMIN).first() is None:
            db.add(Usuario(
                nome="Administrador de demonstração",
                email=EMAIL_ADMIN,
                hashed_password=PasswordHelper().hash(SENHA_ADMIN),
                role=RoleUsuario.ADMINISTRADOR,
                status_cadastro=StatusCadastro.APROVADO,
                is_active=True,
                is_superuser=True,
                is_verified=True,
            ))
            criados.append(f"usuário {EMAIL_ADMIN}")
        if db.query(ClienteCaso).filter_by(nome_cliente=NOME_CASO, cnpj_cliente=CNPJ_CASO).first() is None:
            db.add(ClienteCaso(
                nome_cliente=NOME_CASO, identificacao_caso=IDENTIFICACAO_CASO, cnpj_cliente=CNPJ_CASO,
            ))
            criados.append(f"caso {NOME_CASO}")
        db.flush()
        semeado = semear_historico(db.connection())
        if semeado["notas"]:
            criados.append(f"{semeado['notas']} notas de histórico")
        if semeado["canonicos"]:
            criados.append(f"{semeado['canonicos']} canônicos")
        if semeado["regras"]:
            criados.append(f"{semeado['regras']} regras de vocabulário")
        db.commit()
    finally:
        db.close()
    return criados


if __name__ == "__main__":
    criados = garantir()
    print("Demonstração: criado " + ", ".join(criados) if criados else "Demonstração: já existia, nada a criar.")
