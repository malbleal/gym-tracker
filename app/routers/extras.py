"""Rotas auxiliares dos Lotes 15a/15b: clonar ficha e solicitar o plano Professor PRO.

Arquivo separado de workouts.py e subscriptions.py de proposito: as rotas novas
entram por aqui e sao incluidas em app/main.py, sem tocar no que ja esta validado.
"""
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models import (
    Notification,
    PlanType,
    Role,
    Subscription,
    User,
    WorkoutPlan,
    WorkoutPlanExercise,
)
from app.routers.workouts import (
    PLAN_LIMITS,
    can_access_plan,
    can_manage_student,
    effective_plan_type,
    get_plan_or_404,
    serialize_plan,
)

router = APIRouter(tags=["Treinos"])

TITULO_SOLICITACAO_PRO = "Solicitação do plano Professor PRO"


class PlanCloneIn(BaseModel):
    nome: str | None = None
    studentId: str | None = None


@router.post("/plans/{plan_id}/clonar", status_code=201)
def clonar_plan(
    plan_id: str,
    payload: PlanCloneIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Copia a ficha (nome, notas e exercicios, na mesma ordem e cargas) para o
    mesmo dono ou para um aluno vinculado. (Lote 15b)"""
    plan = get_plan_or_404(db, plan_id)
    if not can_access_plan(plan, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Não encontrado")

    target_student = payload.studentId or plan.student_id or user.id
    if not can_manage_student(db, user, target_student):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Você não pode criar fichas para este aluno."
        )
    target = db.get(User, target_student)
    if not target:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Aluno não encontrado")

    # Limite de fichas vale para o dono da ficha nova; professor e ilimitado (Lote 15a)
    if target.role != Role.PROFESSOR:
        count = db.query(WorkoutPlan).filter(WorkoutPlan.student_id == target_student).count()
        sub = db.query(Subscription).filter(Subscription.user_id == target_student).first()
        plan_type = effective_plan_type(sub)
        limit = PLAN_LIMITS[plan_type]
        if count >= limit:
            if plan_type == PlanType.FREE:
                msg = (
                    f"Você atingiu o limite de {limit} fichas do plano Free. Conheça o plano Pro para criar até {PLAN_LIMITS[PlanType.PRO]} fichas."
                    if target_student == user.id
                    else f"Este aluno atingiu o limite de {limit} fichas do plano Free. Ele precisa assinar o Pro para ter até {PLAN_LIMITS[PlanType.PRO]} fichas."
                )
            else:
                msg = f"Limite de {limit} fichas do plano Pro atingido."
            return JSONResponse(
                status_code=403,
                content={
                    "error": msg,
                    "limitReached": True,
                    "plan": plan_type.value,
                    "limit": limit,
                    "count": count,
                },
            )

    nome = (payload.nome or "").strip() or f"{plan.name} (cópia)"
    novo = WorkoutPlan(
        name=nome,
        notes=plan.notes,
        student_id=target_student,
        created_by_id=user.id,
        exercises=[
            WorkoutPlanExercise(
                order=pe.order,
                sets=pe.sets,
                reps=pe.reps,
                weight=pe.weight,
                rest_seconds=pe.rest_seconds,
                notes=pe.notes,
                exercise_id=pe.exercise_id,
            )
            for pe in plan.exercises
        ],
    )
    db.add(novo)
    db.commit()
    db.refresh(novo)
    return serialize_plan(novo, sessions_count=0)


@router.post("/professor-pro/solicitar")
def solicitar_professor_pro(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Professor Parceria pede a ativacao do Professor PRO; os ADMINs recebem
    uma notificacao no sininho. Sem cobranca por enquanto — o preco proprio do
    plano sera definido quando o Mercado Pago for ligado. (Lote 15a)"""
    if user.role != Role.PROFESSOR:
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Apenas professores podem solicitar o plano Professor PRO.",
        )
    if (user.tipo_professor or "PARCERIA") == "PRO":
        return {"ok": True, "message": "Você já é Professor PRO."}

    pendente = (
        db.query(Notification)
        .join(User, Notification.user_id == User.id)
        .filter(
            User.role == Role.ADMIN,
            Notification.read_at.is_(None),
            Notification.title == TITULO_SOLICITACAO_PRO,
            Notification.body.like(f"%{user.email}%"),
        )
        .first()
    )
    if pendente:
        return {"ok": True, "message": "Você já tem uma solicitação aguardando o administrador."}

    admins = db.query(User).filter(User.role == Role.ADMIN).all()
    if not admins:
        return {"ok": True, "message": "Nenhum administrador encontrado para notificar."}

    db.add_all(
        Notification(
            user_id=admin.id,
            title=TITULO_SOLICITACAO_PRO,
            body=f"{user.name} ({user.email}) solicitou a ativação do plano Professor PRO.",
            url="/admin/usuarios",
        )
        for admin in admins
    )
    db.commit()
    return {"ok": True, "message": "Solicitação registrada! O administrador recebeu um aviso e vai analisar."}
