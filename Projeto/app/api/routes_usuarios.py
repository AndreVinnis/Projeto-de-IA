import secrets
import string

from fastapi import APIRouter, Body, Depends, HTTPException
from fastapi.responses import JSONResponse
from fastapi_users.password import PasswordHelper
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.api.routes_auth import efetivar_decisao_cadastro
from app.core.auth import pode_bloquear, requer_administrador, requer_superadministrador
from app.core.database import SessionLocal
from app.models.models import LogAuditoria, RoleUsuario, StatusCadastro, Usuario

router = APIRouter()


def _serializar(usuario: Usuario) -> dict:
    return {
        "id": usuario.id,
        "nome": usuario.nome,
        "email": usuario.email,
        "role": usuario.role.value,
        "status_cadastro": usuario.status_cadastro.value,
        "is_active": usuario.is_active,
        # Bloqueado = cadastro aprovado e desativado (pendente também tem
        # is_active=False, mas não é bloqueio).
        "bloqueado": usuario.status_cadastro == StatusCadastro.APROVADO and not usuario.is_active,
        "criado_em": usuario.criado_em,
    }


@router.get("")
async def listar_usuarios(
    role: str | None = None,
    status_cadastro: str | None = None,
    busca: str | None = None,
    limit: int = 50,
    offset: int = 0,
    admin: Usuario = Depends(requer_administrador),
):
    """
    Lista os usuários do sistema (não escopado por caso -- RBAC é global, ver
    decisão de 2026-09-05 na documentação do projeto). Alimenta tanto a aba
    "Usuários" de Configurações (filtro por papel/status/busca) quanto a tela
    de Aprovação de Cadastros (filtro por status_cadastro apenas).
    """
    db: Session = SessionLocal()
    try:
        query = db.query(Usuario)

        if role is not None:
            try:
                role_enum = RoleUsuario(role)
            except ValueError:
                raise HTTPException(status_code=400, detail=f"Papel inválido: {role}")
            query = query.filter(Usuario.role == role_enum)

        if status_cadastro is not None and status_cadastro != "todos":
            try:
                status_enum = StatusCadastro(status_cadastro)
            except ValueError:
                raise HTTPException(status_code=400, detail=f"Status inválido: {status_cadastro}")
            query = query.filter(Usuario.status_cadastro == status_enum)

        if busca is not None:
            termo = f"%{busca}%"
            query = query.filter(or_(Usuario.nome.ilike(termo), Usuario.email.ilike(termo)))

        total = query.count()
        resultados = query.order_by(Usuario.criado_em.desc()).offset(offset).limit(limit).all()
        return {"itens": [_serializar(u) for u in resultados], "total": total}
    finally:
        db.close()


@router.patch("/{usuario_id}")
async def editar_usuario(
    usuario_id: int,
    role: str = Body(..., embed=True),
    superadmin: Usuario = Depends(requer_superadministrador),
):
    """
    Altera o papel de acesso de um usuário (só superadministrador). Não vale
    sobre a própria conta: evita o autorrebaixamento que deixaria o sistema
    sem quem possa reverter. Ativar/desativar tem rota própria
    (bloquear/desbloquear), com a regra de quem pode bloquear quem.
    """
    try:
        role_enum = RoleUsuario(role)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Papel inválido: {role}")

    _recusar_propria_conta(usuario_id, superadmin, "não é possível alterar o próprio papel")

    db: Session = SessionLocal()
    try:
        usuario_alvo = _obter_alvo(db, usuario_id)
        _recusar_alvo_superadmin(usuario_alvo, "alterar o papel de")

        # Cadastro pendente/reprovado ainda não teve o e-mail conferido por
        # ninguém: o papel só muda depois da aprovação.
        if usuario_alvo.status_cadastro != StatusCadastro.APROVADO:
            raise HTTPException(
                status_code=400, detail="só é possível alterar o papel de cadastros aprovados"
            )

        if role_enum != usuario_alvo.role:
            db.add(
                LogAuditoria(
                    usuario_id=superadmin.id,
                    acao="alteracao_papel_usuario",
                    resultado_resumo=(
                        f"Papel do usuário {usuario_id} ({usuario_alvo.email}) alterado: "
                        f"'{usuario_alvo.role.value}'->'{role_enum.value}'"
                    ),
                )
            )
            usuario_alvo.role = role_enum

        db.commit()
        return _serializar(usuario_alvo)
    finally:
        db.close()


def _recusar_propria_conta(usuario_id: int, ator: Usuario, detalhe: str) -> None:
    if usuario_id == ator.id:
        raise HTTPException(status_code=400, detail=detalhe)


def _recusar_alvo_superadmin(usuario_alvo: Usuario, acao: str) -> None:
    """
    Um superadministrador não mexe em outro: nem papel, nem senha, nem
    bloqueio (este último via pode_bloquear). Sem isso, rebaixar e depois
    bloquear contornaria a regra. Rebaixar um superadministrador só pelo banco.
    """
    if usuario_alvo.role == RoleUsuario.SUPERADMINISTRADOR:
        raise HTTPException(
            status_code=403, detail=f"Não é possível {acao} outro superadministrador."
        )


def _obter_alvo(db: Session, usuario_id: int) -> Usuario:
    # FOR UPDATE: a regra depende do papel do alvo, e uma troca de papel
    # concorrente não pode passar entre a checagem e a gravação.
    usuario_alvo = db.query(Usuario).filter(Usuario.id == usuario_id).with_for_update().one_or_none()
    if usuario_alvo is None:
        raise HTTPException(status_code=404, detail="usuário não encontrado")
    return usuario_alvo


def _alterar_bloqueio(usuario_id: int, ator: Usuario, bloquear: bool) -> dict:
    """
    Bloquear é is_active=False num cadastro já aprovado (pendente e reprovado
    seguem o fluxo de aprovação). Como usuario_atual_ativo recarrega o usuário
    a cada request, o bloqueio derruba as sessões abertas na hora.
    """
    _recusar_propria_conta(usuario_id, ator, "não é possível bloquear ou desbloquear a própria conta")

    db: Session = SessionLocal()
    try:
        usuario_alvo = _obter_alvo(db, usuario_id)

        if not pode_bloquear(ator, usuario_alvo):
            raise HTTPException(
                status_code=403,
                detail=(
                    "Não é possível bloquear ou desbloquear outro superadministrador."
                    if usuario_alvo.role == RoleUsuario.SUPERADMINISTRADOR
                    else "Administradores só podem bloquear ou desbloquear usuários comuns."
                ),
            )
        if usuario_alvo.status_cadastro != StatusCadastro.APROVADO:
            raise HTTPException(
                status_code=400,
                detail="só é possível bloquear ou desbloquear cadastros aprovados",
            )

        # Já no estado pedido: nada muda, nada vai para o log.
        if usuario_alvo.is_active == bloquear:
            usuario_alvo.is_active = not bloquear
            db.add(
                LogAuditoria(
                    usuario_id=ator.id,
                    acao="bloqueio_usuario" if bloquear else "desbloqueio_usuario",
                    resultado_resumo=(
                        f"Usuário {usuario_id} ({usuario_alvo.email}) "
                        f"{'bloqueado' if bloquear else 'desbloqueado'}"
                    ),
                )
            )

        db.commit()
        return _serializar(usuario_alvo)
    finally:
        db.close()


@router.post("/{usuario_id}/bloquear")
async def bloquear_usuario(usuario_id: int, admin: Usuario = Depends(requer_administrador)):
    return _alterar_bloqueio(usuario_id, admin, bloquear=True)


@router.post("/{usuario_id}/desbloquear")
async def desbloquear_usuario(usuario_id: int, admin: Usuario = Depends(requer_administrador)):
    return _alterar_bloqueio(usuario_id, admin, bloquear=False)


# Sem caracteres que se confundem ao ler/ditar a senha (0/O/o, 1/l/I).
ALFABETO_SENHA_TEMPORARIA = "".join(
    c for c in string.ascii_letters + string.digits if c not in "0Oo1lI"
)
TAMANHO_SENHA_TEMPORARIA = 8


def gerar_senha_temporaria() -> str:
    """Senha aleatória (secrets) com ao menos uma letra e um dígito."""
    while True:
        senha = "".join(
            secrets.choice(ALFABETO_SENHA_TEMPORARIA) for _ in range(TAMANHO_SENHA_TEMPORARIA)
        )
        if any(c.isalpha() for c in senha) and any(c.isdigit() for c in senha):
            return senha


# def síncrono: o hash da senha e o banco são bloqueantes, e o FastAPI roda
# rota síncrona no threadpool, fora do event loop.
@router.post("/{usuario_id}/redefinir-senha")
def redefinir_senha_usuario(
    usuario_id: int,
    superadmin: Usuario = Depends(requer_superadministrador),
):
    """
    Gera uma senha nova para o usuário e a devolve uma única vez ao
    superadministrador. A senha nunca vai para o log de auditoria. As
    sessões já abertas do alvo não caem (a JWTStrategy não invalida token na
    troca de senha, e a sessão deslizante renova o cookie enquanto houver
    uso). Bloquear corta o acesso enquanto durar, mas o cookie antigo volta
    a valer se a conta for desbloqueada antes de ele expirar.
    """
    _recusar_propria_conta(
        usuario_id, superadmin, "para trocar a própria senha, use a aba Perfil"
    )

    db: Session = SessionLocal()
    try:
        usuario_alvo = _obter_alvo(db, usuario_id)
        _recusar_alvo_superadmin(usuario_alvo, "redefinir a senha de")

        senha = gerar_senha_temporaria()
        usuario_alvo.hashed_password = PasswordHelper().hash(senha)
        db.add(
            LogAuditoria(
                usuario_id=superadmin.id,
                acao="redefinicao_senha_usuario",
                resultado_resumo=f"Senha do usuário {usuario_id} ({usuario_alvo.email}) redefinida",
            )
        )
        db.commit()

        return JSONResponse(
            {"usuario_id": usuario_id, "senha_temporaria": senha},
            headers={"Cache-Control": "no-store"},
        )
    finally:
        db.close()


def _decidir_cadastro(db: Session, usuario_id: int, admin_id: int, aprovado: bool) -> dict:
    """
    Fluxo compartilhado por aprovar/reprovar, unitário ou em lote -- mesmo
    espírito de _revisar em app/api/routes_produtos.py. Não commita.
    """
    usuario_alvo = db.get(Usuario, usuario_id)
    if usuario_alvo is None:
        return {"status": "erro", "motivo": "usuário não encontrado", "usuario_id": usuario_id}

    if usuario_alvo.status_cadastro != StatusCadastro.PENDENTE:
        return {"status": "erro", "motivo": "cadastro não está pendente", "usuario_id": usuario_id}

    efetivar_decisao_cadastro(db, usuario_alvo, admin_id, aprovado)
    return {"status": "ok", "usuario_id": usuario_id}


@router.post("/{usuario_id}/aprovar")
async def aprovar_usuario(usuario_id: int, admin: Usuario = Depends(requer_administrador)):
    db: Session = SessionLocal()
    try:
        resultado = _decidir_cadastro(db, usuario_id, admin.id, aprovado=True)
        db.commit()
        return resultado
    finally:
        db.close()


@router.post("/{usuario_id}/reprovar")
async def reprovar_usuario(usuario_id: int, admin: Usuario = Depends(requer_administrador)):
    db: Session = SessionLocal()
    try:
        resultado = _decidir_cadastro(db, usuario_id, admin.id, aprovado=False)
        db.commit()
        return resultado
    finally:
        db.close()


@router.post("/aprovar-lote")
async def aprovar_usuarios_lote(
    ids: list[int] = Body(..., embed=True),
    admin: Usuario = Depends(requer_administrador),
):
    db: Session = SessionLocal()
    try:
        resultados = [_decidir_cadastro(db, usuario_id, admin.id, aprovado=True) for usuario_id in ids]
        db.commit()
        return {"resultados": resultados}
    finally:
        db.close()


@router.post("/reprovar-lote")
async def reprovar_usuarios_lote(
    ids: list[int] = Body(..., embed=True),
    admin: Usuario = Depends(requer_administrador),
):
    db: Session = SessionLocal()
    try:
        resultados = [_decidir_cadastro(db, usuario_id, admin.id, aprovado=False) for usuario_id in ids]
        db.commit()
        return {"resultados": resultados}
    finally:
        db.close()
