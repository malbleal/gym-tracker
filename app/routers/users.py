import random
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_
from sqlalchemy.orm import Session, selectinload

from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.security import hash_password
from app.models import (
    AccountStatus,
    PlanType,
    Role,
    Subscription,
    SubStatus,
    User,
    WorkoutPlan,
    WorkoutPlanExercise,
)
from app.routers.subscriptions import PERIODO_MESES, add_months
from app.routers.workouts import serialize_plan
from app.schemas.users import AdminActionIn, ProfessorLinkIn

router = APIRouter(tags=["Usuários"])

# Sem caracteres ambíguos (0/1/I/O), igual ao lib/codes.ts do app original
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_teacher_code(db: Session) -> str:
    """GYM-XXXXXX único no banco (15 tentativas + fallback de 8, como no original)."""
    for _ in range(15):
        code = "GYM-" + "".join(random.choice(CODE_ALPHABET) for _ in range(6))
        if not db.query(User).filter(User.teacher_code == code).first():
            return code
    return "GYM-" + "".join(random.choice(CODE_ALPHABET) for _ in range(8))


def serialize_teacher_ref(u: User | None) -> dict | None:
    return {"id": u.id, "name": u.name, "role": u.role.value} if u else None


def serialize_subscription(sub) -> dict | None:
    if not sub:
        return None
    return {
        "plan": sub.plan.value,
        "status": sub.status.value,
        "currentPeriodEnd": sub.current_period_end.isoformat() if sub.current_period_end else None,
    }


def serialize_student_summary(u: User) -> dict:
    return {
        "id": u.id,
        "name": u.name,
        "email": u.email,
        "status": u.status.value,
        "createdAt": u.created_at.isoformat() if u.created_at else None,
        "subscription": serialize_subscription(u.subscription),
        "_count": {"plansAsStudent": len(u.plans_as_student)},
    }


def serialize_user_full(u: User) -> dict:
    return {
        "id": u.id,
        "name": u.name,
        "email": u.email,
        "cpf": u.cpf,
        "phone": u.phone,
        "role": u.role.value,
        "status": u.status.value,
        "emailVerified": u.email_verified.isoformat() if u.email_verified else None,
        "teacherCode": u.teacher_code,
        "teacherCodeActive": u.teacher_code_active,
        "teacherId": u.teacher_id,
        "createdAt": u.created_at.isoformat() if u.created_at else None,
        "teacher": serialize_teacher_ref(u.teacher),
        "subscription": serialize_subscription(u.subscription),
        "_count": {"students": len(u.students), "plansAsStudent": len(u.plans_as_student)},
    }


def require_staff(user: User) -> None:
    if user.role not in (Role.PROFESSOR, Role.ADMIN):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Não autorizado")


@router.get("/alunos")
def list_students(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Alunos vinculados ao professor (ou ao ADMIN) autenticado."""
    require_staff(user)
    students = (
        db.query(User)
        .options(selectinload(User.subscription), selectinload(User.plans_as_student))
        .filter(User.teacher_id == user.id, User.role == Role.ALUNO)
        .order_by(User.name.asc())
        .all()
    )
    return [serialize_student_summary(s) for s in students]


@router.get("/alunos/{student_id}")
def student_detail(student_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Detalhes de um aluno vinculado + as fichas dele. ADMIN acessa qualquer aluno."""
    require_staff(user)
    student = db.query(User).options(selectinload(User.subscription)).filter(User.id == student_id).first()
    if not student:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Aluno não encontrado")
    if user.role != Role.ADMIN and student.teacher_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Aluno não vinculado a você.")

    plans = (
        db.query(WorkoutPlan)
        .options(
            selectinload(WorkoutPlan.exercises).selectinload(WorkoutPlanExercise.exercise),
            selectinload(WorkoutPlan.sessions),
        )
        .filter(WorkoutPlan.student_id == student.id)
        .order_by(WorkoutPlan.updated_at.desc())
        .all()
    )
    return {
        "student": {
            "id": student.id,
            "name": student.name,
            "email": student.email,
            "status": student.status.value,
            "role": student.role.value,
            "teacherId": student.teacher_id,
            "subscription": serialize_subscription(student.subscription),
        },
        "plans": [serialize_plan(p, sessions_count=len(p.sessions)) for p in plans],
    }


@router.get("/meu-professor")
def my_teacher(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Situação atual do vínculo do aluno com seu professor."""
    teacher_ref = None
    if user.teacher_id:
        t = db.query(User).filter(User.id == user.teacher_id).first()
        teacher_ref = serialize_teacher_ref(t)
    return {
        "teacher": teacher_ref,
        "linkedToAdmin": teacher_ref is None or teacher_ref["role"] == "ADMIN",
        "role": user.role.value,
    }


@router.post("/meu-professor")
def link_teacher(
    payload: ProfessorLinkIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Aluno valida ou efetiva a transferência de vínculo pelo código do professor."""
    if user.role != Role.ALUNO:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Apenas alunos podem vincular-se a um professor.")

    code = (payload.code or "").strip().upper()
    if not code:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Informe o código do professor.")

    if payload.action not in ("validate", "transfer"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ação inválida")

    teacher = db.query(User).filter(User.teacher_code == code).first()
    if not teacher or teacher.role != Role.PROFESSOR:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Código inválido. Verifique com seu professor.")
    if teacher.status != AccountStatus.ACTIVE or not teacher.teacher_code_active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Este professor não está disponível no momento.")
    if teacher.id == user.teacher_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Você já está vinculado a este professor.")

    if payload.action == "validate":
        return {"ok": True, "teacher": {"id": teacher.id, "name": teacher.name}}
    if payload.action == "transfer":
        # Transferir não apaga fichas nem histórico: tudo fica ligado por studentId.
        user.teacher_id = teacher.id
        db.commit()
        return {"ok": True, "teacher": {"id": teacher.id, "name": teacher.name}}
    raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ação inválida")


@router.get("/admin/users")
def admin_list_users(
    search: str | None = Query(None),
    role: str | None = Query(None),
    status_filter: str | None = Query(None, alias="status"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Lista de usuários com busca e filtros — somente ADMIN."""
    if user.role != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Não autorizado")

    query = db.query(User).options(
        selectinload(User.teacher),
        selectinload(User.subscription),
        selectinload(User.students),
        selectinload(User.plans_as_student),
    )
    if role in ("ADMIN", "PROFESSOR", "ALUNO"):
        query = query.filter(User.role == Role[role])
    if status_filter in ("ACTIVE", "INACTIVE"):
        query = query.filter(User.status == AccountStatus[status_filter])
    if search and search.strip():
        termo = search.strip()
        digitos = re.sub(r"\D", "", termo)
        condicoes = [User.name.ilike(f"%{termo}%"), User.email.ilike(f"%{termo}%")]
        if digitos:
            condicoes.append(User.cpf.like(f"%{digitos}%"))
        query = query.filter(or_(*condicoes))

    users = query.order_by(User.role.asc(), User.created_at.desc()).all()
    return [serialize_user_full(u) for u in users]


@router.patch("/admin/users/{user_id}")
def admin_user_action(
    user_id: str,
    payload: AdminActionIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Ações administrativas sobre um usuário — somente ADMIN."""
    if user.role != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Não autorizado")

    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Usuário não encontrado")

    action = payload.action
    # Uma conta ADMIN não pode ser rebaixada, desativada, ter papel, senha ou plano alterados
    if target.role == Role.ADMIN and action in (
        "promote", "demote", "activate", "deactivate", "set_role", "reset_password", "set_plan",
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Não é permitido alterar uma conta ADMIN.")

    if action == "promote":
        if target.role == Role.PROFESSOR:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Usuário já é professor.")
        target.role = Role.PROFESSOR
        target.teacher_code = target.teacher_code or generate_teacher_code(db)
        target.teacher_code_active = True
    elif action == "demote":
        if target.role != Role.PROFESSOR:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Usuário não é professor.")
        # Rebaixa para ALUNO; alunos vinculados são preservados (podem se revincular depois)
        target.role = Role.ALUNO
        target.teacher_code_active = False
    elif action == "activate":
        target.status = AccountStatus.ACTIVE
    elif action == "deactivate":
        target.status = AccountStatus.INACTIVE
    elif action == "regenerate_code":
        if target.role != Role.PROFESSOR:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Apenas professores possuem código.")
        target.teacher_code = generate_teacher_code(db)
        target.teacher_code_active = True
    elif action == "toggle_code":
        if target.role != Role.PROFESSOR:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Apenas professores possuem código.")
        target.teacher_code_active = not target.teacher_code_active
    elif action == "set_role":
        if payload.new_role not in ("ALUNO", "PROFESSOR", "ADMIN"):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Papel inválido.")
        novo = Role[payload.new_role]
        if novo != target.role:
            target.role = novo
            if novo == Role.PROFESSOR:
                target.teacher_code = target.teacher_code or generate_teacher_code(db)
                target.teacher_code_active = True
            elif novo == Role.ALUNO:
                target.teacher_code_active = False
    elif action == "set_plan":
        # Concessao manual do plano pelo ADMIN. O Pro manual vale ate o fim do periodo
        # escolhido, contado a partir de agora; depois o retorno ao Free e automatico
        # (avaliado na leitura, sem job). FREE rebaixa na hora.
        periodo = (payload.period or "").upper()
        if periodo not in ("FREE",) + tuple(PERIODO_MESES):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Plano inválido.")

        agora = datetime.now(timezone.utc).replace(tzinfo=None)
        sub = db.query(Subscription).filter(Subscription.user_id == target.id).first()
        if periodo == "FREE":
            if sub:
                sub.plan = PlanType.FREE
                sub.status = SubStatus.ACTIVE
                sub.current_period_end = None
                sub.gateway_sub_id = None
        else:
            if not sub:
                sub = Subscription(user_id=target.id)
                db.add(sub)
            sub.plan = PlanType.PRO
            sub.status = SubStatus.ACTIVE
            sub.gateway = "manual"
            sub.gateway_sub_id = None
            sub.current_period_end = add_months(agora, PERIODO_MESES[periodo])
    elif action == "reset_password":
        nova = payload.new_password or ""
        if len(nova) < 6:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "A nova senha deve ter pelo menos 6 caracteres.")
        target.password_hash = hash_password(nova)
    else:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ação inválida")

    db.commit()
    db.refresh(target)
    return serialize_user_full(target)