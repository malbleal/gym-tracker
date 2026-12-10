from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.security import create_access_token, hash_password, verify_password
from app.models import AccountStatus, PlanType, Role, SubStatus, Subscription, User
from app.schemas.auth import LoginIn, SignupIn

router = APIRouter(prefix="/auth", tags=["Autenticacao"])


def user_payload(user: User) -> dict:
    return {
        "id": user.id,
        "name": user.name,
        "email": user.email,
        "role": user.role.value,
        "status": user.status.value,
        "emailVerified": user.email_verified.isoformat() if user.email_verified else None,
        "plan": user.subscription.plan.value if user.subscription else None,
        "tipoProfessor": user.tipo_professor,  # Lote 15a: so faz sentido para PROFESSOR
    }


@router.post("/signup", status_code=status.HTTP_201_CREATED)
def signup(payload: SignupIn, db: Session = Depends(get_db)):
    # Obs: sem confirmacao de e-mail (requisito do projeto) - o cadastro ja permite login.
    if db.query(User).filter(User.email == payload.email).first():
        raise HTTPException(status.HTTP_409_CONFLICT, "Ja existe uma conta com este e-mail.")

    admin = (
        db.query(User)
        .filter(User.role == Role.ADMIN, User.status == AccountStatus.ACTIVE)
        .order_by(User.created_at.asc())
        .first()
    )

    user = User(
        name=payload.name,
        email=payload.email,
        cpf=payload.cpf,
        phone=payload.phone,
        password_hash=hash_password(payload.password),
        role=Role.ALUNO,
        status=AccountStatus.ACTIVE,
        teacher_id=admin.id if admin else None,
    )
    db.add(user)
    db.flush()
    db.add(Subscription(user_id=user.id, plan=PlanType.FREE, status=SubStatus.ACTIVE))
    db.commit()
    db.refresh(user)

    return {"ok": True, "message": "Cadastro realizado! Voce ja pode fazer login.", "id": user.id}


@router.post("/login")
def login(payload: LoginIn, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email.lower().strip()).first()
    if not user or not verify_password(payload.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Credenciais invalidas")
    if user.status != AccountStatus.ACTIVE:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Conta desativada. Entre em contato com o administrador."
        )
    return {
        "access_token": create_access_token(user.id, user.role.value),
        "token_type": "bearer",
        "user": user_payload(user),
    }


@router.get("/me")
def me(current_user: User = Depends(get_current_user)):
    return user_payload(current_user)