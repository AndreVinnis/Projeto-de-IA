from typing import AsyncGenerator, Optional, Union

from fastapi import Depends, HTTPException, Request, status
from fastapi_users import BaseUserManager, FastAPIUsers, IntegerIDMixin, InvalidPasswordException, schemas
from fastapi_users.authentication import (
    AuthenticationBackend,
    BearerTransport,
    CookieTransport,
    JWTStrategy,
)
from fastapi_users.db import SQLAlchemyUserDatabase
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_async_session
from app.models.models import RoleUsuario, Usuario
from app.workers.tasks import enviar_email_redefinicao_senha, enviar_notificacao_novo_cadastro


async def get_user_db(session: AsyncSession = Depends(get_async_session)):
    yield SQLAlchemyUserDatabase(session, Usuario)


TAMANHO_MINIMO_SENHA = 8


class UserManager(IntegerIDMixin, BaseUserManager[Usuario, int]):
    reset_password_token_secret = settings.secret_key
    verification_token_secret = settings.secret_key

    async def validate_password(
        self, password: str, user: Union[schemas.UC, Usuario]
    ) -> None:
        # O fastapi-users não impõe regra nenhuma por padrão. Vale no cadastro,
        # na redefinição por e-mail e no PATCH /users/me. O mínimo é o mesmo
        # que o React já exige (minLength=8 em CriarConta/RedefinirSenha).
        if len(password) < TAMANHO_MINIMO_SENHA:
            raise InvalidPasswordException(
                reason=f"A senha precisa ter pelo menos {TAMANHO_MINIMO_SENHA} caracteres."
            )
        if user.email and user.email.lower() in password.lower():
            raise InvalidPasswordException(reason="A senha não pode conter o e-mail.")

    async def update(
        self,
        user_update: schemas.UU,
        user: Usuario,
        safe: bool = False,
        request: Optional[Request] = None,
    ) -> Usuario:
        # safe=True é o PATCH /users/me (o próprio usuário). safe=False só
        # viria da rota de superusuário PATCH /users/{id}, que
        # app/api/routes_auth.py não monta (ali o alvo pode ser o próprio
        # superusuário, e esta checagem não rodaria).
        if safe:
            await self._exigir_senha_atual(user_update, user)
        return await super().update(user_update, user, safe=safe, request=request)

    async def _exigir_senha_atual(self, user_update: schemas.UU, user: Usuario) -> None:
        """
        Trocar senha ou e-mail exige a senha atual. Sem isso, uma sessão
        roubada vira tomada da conta: troca a senha direto, ou troca o e-mail
        e pede o link de redefinição de senha no endereço novo. Nome não
        exige. 400, nunca 401: o React trata 401 como sessão expirada.
        """
        campos = user_update.create_update_dict()
        troca_senha = campos.get("password") is not None
        troca_email = (
            campos.get("email") is not None and campos["email"].lower() != user.email.lower()
        )
        if not (troca_senha or troca_email):
            return

        # Import tardio: limite_taxa importa este módulo (usuario_atual_ativo).
        from app.core import limite_taxa

        # Conta toda tentativa, certa ou errada: com uma sessão roubada, é
        # este o caminho para adivinhar a senha atual por força bruta.
        limite_taxa.verificar(
            f"limite:senha_atual:{user.id}", settings.limite_senha_atual_por_usuario, 15 * 60
        )

        senha_atual = getattr(user_update, "senha_atual", None)
        if not senha_atual:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Informe a senha atual para trocar a senha ou o e-mail.",
            )
        valida, _ = self.password_helper.verify_and_update(senha_atual, user.hashed_password)
        if not valida:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Senha atual incorreta."
            )

    async def on_after_register(self, user: Usuario, request: Optional[Request] = None) -> None:
        # O router de registro do fastapi-users cria o usuário com
        # is_active=True (create com safe=True). Aqui a gente desliga na
        # marra -- só volta a True quando um administrador aprova o cadastro
        # (status_cadastro já nasce "pendente" pelo default da coluna).
        await self.user_db.update(user, {"is_active": False})
        enviar_notificacao_novo_cadastro.delay(user.id)

    async def on_after_forgot_password(
        self, user: Usuario, token: str, request: Optional[Request] = None
    ) -> None:
        # Mesmo padrão de on_after_register: o envio de e-mail (SMTP
        # síncrono) não deve rodar dentro da request assíncrona do
        # fastapi-users -- delega pro worker.
        enviar_email_redefinicao_senha.delay(user.id, token)


async def get_user_manager(
    user_db: SQLAlchemyUserDatabase = Depends(get_user_db),
) -> AsyncGenerator[UserManager, None]:
    yield UserManager(user_db)


# Bearer no header, sem cookie -- usado pelo Streamlit (frontend/api_client.py)
# e pelos testes. O frontend React (web/) migrou para cookie_backend, abaixo.
bearer_transport = BearerTransport(tokenUrl="api/auth/jwt/login")

# Nome do cookie de sessão do frontend React -- compartilhado com
# app/core/csrf.py e app/core/sessao_deslizante.py (que precisam saber se
# uma requisição carrega este cookie, sem reimportar todo este módulo).
NOME_COOKIE_SESSAO = "sessao_nfe"

cookie_transport = CookieTransport(
    cookie_name=NOME_COOKIE_SESSAO,
    cookie_max_age=settings.cookie_max_age_segundos,
    cookie_secure=settings.cookie_secure,
    cookie_httponly=True,
    cookie_samesite=settings.cookie_samesite,
)


def get_jwt_strategy() -> JWTStrategy:
    return JWTStrategy(secret=settings.secret_key, lifetime_seconds=3600)


def get_cookie_jwt_strategy() -> JWTStrategy:
    return JWTStrategy(secret=settings.secret_key, lifetime_seconds=settings.cookie_max_age_segundos)


auth_backend = AuthenticationBackend(
    name="jwt",
    transport=bearer_transport,
    get_strategy=get_jwt_strategy,
)

cookie_backend = AuthenticationBackend(
    name="cookie",
    transport=cookie_transport,
    get_strategy=get_cookie_jwt_strategy,
)

fastapi_users = FastAPIUsers[Usuario, int](get_user_manager, [auth_backend, cookie_backend])

usuario_atual_ativo = fastapi_users.current_user(active=True)


PAPEIS_ADMINISTRATIVOS = (RoleUsuario.ADMINISTRADOR, RoleUsuario.SUPERADMINISTRADOR)


async def requer_administrador(usuario: Usuario = Depends(usuario_atual_ativo)) -> Usuario:
    # O superadministrador tem todos os acessos do administrador.
    if usuario.role not in PAPEIS_ADMINISTRATIVOS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso restrito a administradores.",
        )
    return usuario


async def requer_superadministrador(usuario: Usuario = Depends(usuario_atual_ativo)) -> Usuario:
    if usuario.role != RoleUsuario.SUPERADMINISTRADOR:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso restrito a superadministradores.",
        )
    return usuario


def pode_bloquear(ator: Usuario, alvo: Usuario) -> bool:
    """
    Superadministrador bloqueia/desbloqueia comum e administrador, nunca outro
    superadministrador; administrador, só usuário comum. A recusa de agir
    sobre a própria conta fica na rota.
    """
    if ator.role == RoleUsuario.SUPERADMINISTRADOR:
        return alvo.role != RoleUsuario.SUPERADMINISTRADOR
    if ator.role == RoleUsuario.ADMINISTRADOR:
        return alvo.role == RoleUsuario.COMUM
    return False
