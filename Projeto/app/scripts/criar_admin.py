"""
Cria o primeiro usuário administrador direto no banco, já aprovado.

Necessário porque, no fluxo normal, só um administrador já aprovado pode
aprovar novos cadastros -- alguém precisa existir antes desse ciclo começar.

Uso:
    docker compose exec api python -m app.scripts.criar_admin --nome "Ana" --email ana@escritorio.com

Com --superadmin, cria um superadministrador. Se o e-mail já existir e o
cadastro já estiver aprovado, a conta é promovida (após confirmação, sem
trocar a senha). Cadastro pendente ou reprovado é recusado: o cadastro
público não verifica a posse do e-mail, e promover essa conta entregaria o
papel a quem a criou.
    docker compose exec api python -m app.scripts.criar_admin --nome "Ana" --email ana@escritorio.com --superadmin
"""

import argparse
import getpass

from fastapi_users.password import PasswordHelper

from app.core.auth import TAMANHO_MINIMO_SENHA
from app.core.database import SessionLocal
from app.models.models import RoleUsuario, StatusCadastro, Usuario


def promover_superadmin(email: str) -> bool:
    """Promove uma conta existente. Devolve False se o e-mail não existir."""
    db = SessionLocal()
    try:
        existente = db.query(Usuario).filter_by(email=email).first()
        if existente is None:
            return False
        if existente.status_cadastro != StatusCadastro.APROVADO:
            raise SystemExit(
                f"O cadastro de {email} está {existente.status_cadastro.value}. Só um cadastro "
                "já aprovado pode ser promovido (o cadastro público não verifica a posse do e-mail)."
            )

        print(
            f"Conta existente: {existente.nome} <{existente.email}>, papel "
            f"{existente.role.value}, {'ativa' if existente.is_active else 'bloqueada'}, "
            f"criada em {existente.criado_em}."
        )
        if input("Promover esta conta a superadministrador? [s/N] ").strip().lower() != "s":
            raise SystemExit("Promoção cancelada.")

        existente.role = RoleUsuario.SUPERADMINISTRADOR
        existente.is_active = True
        db.commit()
        print(f"Usuário {email} promovido a superadministrador.")
        return True
    finally:
        db.close()


def criar_admin(nome: str, email: str, senha: str, superadmin: bool = False) -> None:
    db = SessionLocal()
    try:
        existente = db.query(Usuario).filter_by(email=email).first()
        if existente:
            raise SystemExit(f"Já existe um usuário com o e-mail {email}.")

        password_helper = PasswordHelper()
        usuario = Usuario(
            nome=nome,
            email=email,
            hashed_password=password_helper.hash(senha),
            role=RoleUsuario.SUPERADMINISTRADOR if superadmin else RoleUsuario.ADMINISTRADOR,
            status_cadastro=StatusCadastro.APROVADO,
            is_active=True,
            is_superuser=True,
            is_verified=True,
        )
        db.add(usuario)
        db.commit()
        papel = "Superadministrador" if superadmin else "Administrador"
        print(f"{papel} {email} criado com sucesso.")
    finally:
        db.close()


def email_contido(email: str, senha: str) -> bool:
    return email.lower() in senha.lower()


def main() -> None:
    parser = argparse.ArgumentParser(description="Cria o primeiro usuário administrador.")
    parser.add_argument("--nome", required=True)
    parser.add_argument("--email", required=True)
    parser.add_argument(
        "--superadmin",
        action="store_true",
        help="cria um superadministrador (ou promove a conta já aprovada com esse e-mail)",
    )
    args = parser.parse_args()

    if args.superadmin and promover_superadmin(args.email):
        return

    senha = getpass.getpass("Senha do administrador: ")
    confirmacao = getpass.getpass("Confirme a senha: ")
    if senha != confirmacao:
        raise SystemExit("As senhas não coincidem.")
    # Mesma regra do UserManager.validate_password (app/core/auth.py), que
    # este script não passa por usar o PasswordHelper direto.
    if len(senha) < TAMANHO_MINIMO_SENHA or email_contido(args.email, senha):
        raise SystemExit(
            f"A senha precisa ter pelo menos {TAMANHO_MINIMO_SENHA} caracteres "
            "e não pode conter o e-mail."
        )

    criar_admin(args.nome, args.email, senha, superadmin=args.superadmin)


if __name__ == "__main__":
    main()
