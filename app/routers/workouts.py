from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session, selectinload

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models import (
    Exercise,
    PlanType,
    Role,
    SubStatus,
    Subscription,
    User,
    WorkoutPlan,
    WorkoutPlanExercise,
    WorkoutSession,
    WorkoutSessionSet,
)
from app.schemas.workout import PlanCreate, PlanUpdate, SessionCreate

router = APIRouter(tags=["Treinos"])

PLAN_LIMITS = {PlanType.FREE: 3, PlanType.PRO: 10}

# Deduplicacao de sessoes: reenvios da mesma ficha dentro desta janela
# (duplo clique, reenvio do navegador) nao gravam uma segunda sessao.
JANELA_DEDUP = timedelta(seconds=45)


def effective_plan_type(sub: Subscription | None) -> PlanType:
    """Plano efetivo do aluno: PRO ativo no periodo, ou CANCELED ainda dentro do periodo pago."""
    if not sub:
        return PlanType.FREE
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    within_period = sub.current_period_end is None or sub.current_period_end > now
    is_pro_active = sub.plan == PlanType.PRO and sub.status == SubStatus.ACTIVE and within_period
    is_pro_grace = (
        sub.plan == PlanType.PRO
        and sub.status == SubStatus.CANCELED
        and sub.current_period_end is not None
        and sub.current_period_end > now
    )
    return PlanType.PRO if (is_pro_active or is_pro_grace) else PlanType.FREE


def can_manage_student(db: Session, user: User, student_id: str | None) -> bool:
    """Criar/listar fichas de um aluno: ele mesmo, ADMIN, ou o professor vinculado a ele."""
    if student_id is None or student_id == user.id:
        return True
    if user.role == Role.ADMIN:
        return True
    if user.role == Role.PROFESSOR:
        student = db.get(User, student_id)
        return bool(student and student.teacher_id == user.id)
    return False


def can_access_plan(plan: WorkoutPlan, user: User) -> bool:
    """Ver/editar/excluir uma ficha: dono, quem criou, ou ADMIN."""
    return user.role == Role.ADMIN or plan.student_id == user.id or plan.created_by_id == user.id


def get_plan_or_404(db: Session, plan_id: str) -> WorkoutPlan:
    plan = (
        db.query(WorkoutPlan)
        .options(
            selectinload(WorkoutPlan.exercises).selectinload(WorkoutPlanExercise.exercise),
        )
        .filter(WorkoutPlan.id == plan_id)
        .first()
    )
    if not plan:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Não encontrado")
    return plan


def validate_exercises(db: Session, items) -> list[WorkoutPlanExercise]:
    result = []
    for i, e in enumerate(items):
        if not db.get(Exercise, e.exerciseId):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, f"Exercício inválido: {e.exerciseId}"
            )
        result.append(
            WorkoutPlanExercise(
                order=i,
                sets=e.sets,
                reps=e.reps,
                weight=e.weight,
                rest_seconds=e.restSeconds,
                notes=(e.notes or "").strip() or None,
                exercise_id=e.exerciseId,
            )
        )
    return result


def serialize_plan_exercise(pe: WorkoutPlanExercise) -> dict:
    return {
        "id": pe.id,
        "order": pe.order,
        "sets": pe.sets,
        "reps": pe.reps,
        "weight": pe.weight,
        "restSeconds": pe.rest_seconds,
        "notes": pe.notes,
        "exerciseId": pe.exercise_id,
        "exercise": {
            "id": pe.exercise.id,
            "name": pe.exercise.name,
            "muscleGroup": pe.exercise.muscle_group,
        } if pe.exercise else None,
    }


def serialize_plan(plan: WorkoutPlan, sessions_count: int = 0) -> dict:
    return {
        "id": plan.id,
        "name": plan.name,
        "notes": plan.notes,
        "studentId": plan.student_id,
        "createdById": plan.created_by_id,
        "createdAt": plan.created_at.isoformat() if plan.created_at else None,
        "updatedAt": plan.updated_at.isoformat() if plan.updated_at else None,
        "exercises": [serialize_plan_exercise(pe) for pe in plan.exercises],
        "_count": {"sessions": sessions_count},
    }


def serialize_session(s: WorkoutSession) -> dict:
    return {
        "id": s.id,
        "startedAt": s.started_at.isoformat() if s.started_at else "",
        "finishedAt": s.finished_at.isoformat() if s.finished_at else None,
        "durationMin": s.duration_min,
        "planId": s.plan_id,
        "plan": {"id": s.plan.id, "name": s.plan.name} if s.plan else None,
        "sets": [
            {
                "id": st.id,
                "setNumber": st.set_number,
                "reps": st.reps,
                "weight": st.weight,
                "completed": st.completed,
                "exerciseName": st.exercise_name,
                "muscleGroup": st.muscle_group,
            }
            for st in sorted(s.sets, key=lambda x: x.set_number)
        ],
    }


@router.get("/plans")
def list_plans(
    studentId: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    target = studentId or user.id
    if target != user.id and not can_manage_student(db, user, target):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Sem permissão para ver as fichas deste aluno."
        )

    plans = (
        db.query(WorkoutPlan)
        .options(
            selectinload(WorkoutPlan.exercises).selectinload(WorkoutPlanExercise.exercise),
            selectinload(WorkoutPlan.sessions),
        )
        .filter(WorkoutPlan.student_id == target)
        .order_by(WorkoutPlan.updated_at.desc())
        .all()
    )
    return [serialize_plan(p, sessions_count=len(p.sessions)) for p in plans]


@router.post("/plans", status_code=201)
def create_plan(
    payload: PlanCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nome obrigatório")

    target_student = payload.studentId or user.id
    if not can_manage_student(db, user, target_student):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Você não pode criar fichas para este aluno."
        )

    # Limite de fichas vale para o ALUNO dono da ficha, mesmo quando quem cria é o professor/ADMIN.
    # Lote 15a: professor e ADMIN têm fichas ILIMITADAS no próprio perfil — é a base para
    # clonar/adaptar fichas e atribuir a alunos depois. Para alunos, mantém Free=3/Pro=10.
    ilimitado = target_student == user.id and user.role in (Role.PROFESSOR, Role.ADMIN)
    if not ilimitado:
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

    plan = WorkoutPlan(
        name=name,
        notes=(payload.notes or "").strip() or None,
        student_id=target_student,
        created_by_id=user.id,
        exercises=validate_exercises(db, payload.exercises),
    )
    db.add(plan)
    db.commit()
    db.refresh(plan)
    return serialize_plan(plan, sessions_count=0)


@router.get("/plans/{plan_id}")
def get_plan(
    plan_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    plan = get_plan_or_404(db, plan_id)
    if not can_access_plan(plan, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Não encontrado")
    sessions_count = db.query(WorkoutSession).filter(WorkoutSession.plan_id == plan.id).count()
    return serialize_plan(plan, sessions_count=sessions_count)


@router.put("/plans/{plan_id}")
def update_plan(
    plan_id: str,
    payload: PlanUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    plan = get_plan_or_404(db, plan_id)
    if not can_access_plan(plan, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Não encontrado")

    if payload.name is not None and payload.name.strip():
        plan.name = payload.name.strip()
    if payload.notes is not None:
        plan.notes = payload.notes.strip() or None
    if payload.exercises is not None:
        plan.exercises = validate_exercises(db, payload.exercises)

    db.commit()
    db.refresh(plan)
    sessions_count = db.query(WorkoutSession).filter(WorkoutSession.plan_id == plan.id).count()
    return serialize_plan(plan, sessions_count=sessions_count)


@router.delete("/plans/{plan_id}")
def delete_plan(
    plan_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    plan = get_plan_or_404(db, plan_id)
    if not can_access_plan(plan, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Não encontrado")
    db.delete(plan)  # cascata: itens da ficha e sessoes registradas
    db.commit()
    return {"ok": True}


@router.get("/sessions")
def list_sessions(
    student_id: str | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # Por padrao, somente as sessoes do proprio usuario. Professor e ADMIN
    # podem consultar as de um aluno (mesma regra do GET /alunos/{id}:
    # professor ve apenas alunos vinculados a ele; ADMIN ve qualquer aluno).
    alvo = user.id
    if student_id and student_id != user.id:
        if user.role not in (Role.PROFESSOR, Role.ADMIN):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Não autorizado")
        student = db.get(User, student_id)
        if not student:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Aluno não encontrado")
        if user.role != Role.ADMIN and student.teacher_id != user.id:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Aluno não vinculado a você.")
        alvo = student.id

    sessions = (
        db.query(WorkoutSession)
        .join(WorkoutPlan, WorkoutSession.plan_id == WorkoutPlan.id)
        .options(selectinload(WorkoutSession.sets), selectinload(WorkoutSession.plan))
        .filter(WorkoutPlan.student_id == alvo)
        .order_by(WorkoutSession.started_at.desc())
        .all()
    )
    return [serialize_session(s) for s in sessions]


@router.post("/sessions", status_code=201)
def create_session(
    payload: SessionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Registra o treino concluido (rota que faltava na migracao do Lote 3).

    Somente o proprio aluno grava na ficha dele. Ficha inexistente ou de
    terceiro responde 404 — o mesmo codigo que a web ja trata com a mensagem
    amigavel. Reenvio da mesma ficha dentro da janela de deduplicacao devolve
    a sessao ja gravada, sem criar uma segunda identica.
    """
    plan = db.get(WorkoutPlan, payload.planId)
    if not plan or plan.student_id != user.id:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "Ficha não encontrada ou você não é o dono dela."
        )

    if not payload.sets:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nenhuma série informada.")

    agora = datetime.now(timezone.utc).replace(tzinfo=None)

    # Deduplicacao (JANELA_DEDUP): duplo clique ou reenvio do navegador nao grava duas sessoes.
    recente = (
        db.query(WorkoutSession)
        .filter(
            WorkoutSession.plan_id == plan.id,
            WorkoutSession.started_at >= agora - JANELA_DEDUP,
        )
        .order_by(WorkoutSession.started_at.desc())
        .first()
    )
    if recente:
        return JSONResponse(status_code=200, content=serialize_session(recente))

    sessao = WorkoutSession(
        plan_id=plan.id,
        started_at=agora,
        finished_at=agora,
        duration_min=payload.durationMin,
        sets=[
            WorkoutSessionSet(
                set_number=max(1, s.setNumber),
                reps=max(0, s.reps),
                weight=max(0.0, s.weight),
                completed=s.completed,
                exercise_name=(s.exerciseName or "").strip() or "Exercício",
                muscle_group=(s.muscleGroup or "").strip(),
            )
            for s in payload.sets
        ],
    )
    db.add(sessao)
    db.commit()
    db.refresh(sessao)
    return serialize_session(sessao)