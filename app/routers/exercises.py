from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models import Exercise, Role, User, WorkoutPlanExercise
from app.schemas.exercise import ExerciseCreate, ExerciseUpdate

router = APIRouter(prefix="/exercises", tags=["Exercícios"])


def serialize_exercise(ex: Exercise) -> dict:
    return {
        "id": ex.id,
        "name": ex.name,
        "muscleGroup": ex.muscle_group,
        "description": ex.description,
        "videoUrl": ex.video_url,
        "ownerId": ex.owner_id,
        "archived": ex.archived,
        "createdAt": ex.created_at.isoformat() if ex.created_at else None,
    }


def visibility_filter(user: User):
    # ADMIN: biblioteca global + bibliotecas de todos os professores.
    # PROFESSOR: biblioteca global + os proprios exercicios.
    # ALUNO: somente a biblioteca global.
    if user.role == Role.ADMIN:
        return or_(
            Exercise.owner_id.is_(None),
            Exercise.owner.has(User.role == Role.PROFESSOR),
        )
    if user.role == Role.PROFESSOR:
        return or_(Exercise.owner_id.is_(None), Exercise.owner_id == user.id)
    return Exercise.owner_id.is_(None)


def can_manage(user: User, ex: Exercise) -> bool:
    # ADMIN gerencia os exercicios globais; professor gerencia os proprios.
    if user.role == Role.ADMIN:
        return ex.owner_id is None
    return ex.owner_id == user.id


@router.get("")
def list_exercises(
    group: Optional[str] = Query(default=None),
    search: Optional[str] = Query(default=None),
    scope: Optional[str] = Query(default=None),
    includeArchived: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    q = db.query(Exercise)

    if scope == "mine":
        # Biblioteca gerenciada pelo proprio usuario:
        # ADMIN -> global do app | PROFESSOR -> a dele
        if user.role == Role.ADMIN:
            q = q.filter(Exercise.owner_id.is_(None))
        else:
            q = q.filter(Exercise.owner_id == user.id)
    else:
        q = q.filter(visibility_filter(user))

    if not includeArchived:
        q = q.filter(Exercise.archived.is_(False))
    if group and group != "Todos":
        q = q.filter(Exercise.muscle_group == group)
    if search:
        q = q.filter(Exercise.name.ilike(f"%{search}%"))

    items = q.order_by(Exercise.muscle_group.asc(), Exercise.name.asc()).all()
    return [serialize_exercise(e) for e in items]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_exercise(
    payload: ExerciseCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role not in (Role.ADMIN, Role.PROFESSOR):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Apenas professores podem criar exercícios."
        )

    name = (payload.name or "").strip()
    muscle_group = (payload.muscleGroup or "").strip()
    if not name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Nome obrigatório")
    if not muscle_group:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Grupo muscular obrigatório")

    exercise = Exercise(
        name=name,
        muscle_group=muscle_group,
        description=(payload.description or "").strip() or None,
        video_url=(payload.videoUrl or "").strip() or None,
        # ADMIN cria exercicios globais (biblioteca padrao); PROFESSOR cria na sua.
        owner_id=None if user.role == Role.ADMIN else user.id,
    )
    db.add(exercise)
    db.commit()
    db.refresh(exercise)
    return serialize_exercise(exercise)


@router.put("/{exercise_id}")
def update_exercise(
    exercise_id: str,
    payload: ExerciseUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    ex = db.get(Exercise, exercise_id)
    if not ex:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Não encontrado")
    if not can_manage(user, ex):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Você só pode editar seus próprios exercícios."
        )

    provided = payload.model_fields_set
    if "name" in provided and (payload.name or "").strip():
        ex.name = payload.name.strip()
    if "muscleGroup" in provided and (payload.muscleGroup or "").strip():
        ex.muscle_group = payload.muscleGroup.strip()
    if "description" in provided:
        ex.description = (payload.description or "").strip() or None
    if "videoUrl" in provided:
        ex.video_url = (payload.videoUrl or "").strip() or None

    db.commit()
    db.refresh(ex)
    return serialize_exercise(ex)


@router.delete("/{exercise_id}")
def delete_exercise(
    exercise_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    ex = db.get(Exercise, exercise_id)
    if not ex:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Não encontrado")
    if not can_manage(user, ex):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Você só pode remover seus próprios exercícios."
        )

    used_count = (
        db.query(WorkoutPlanExercise)
        .filter(WorkoutPlanExercise.exercise_id == ex.id)
        .count()
    )
    if used_count > 0:
        # Usado em fichas: arquiva para preservar a integridade referencial.
        ex.archived = True
        db.commit()
        db.refresh(ex)
        return {"ok": True, "archived": True, "exercise": serialize_exercise(ex)}

    db.delete(ex)
    db.commit()
    return {"ok": True, "archived": False}


@router.patch("/{exercise_id}")
def set_archived(
    exercise_id: str,
    payload: ExerciseUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    ex = db.get(Exercise, exercise_id)
    if not ex:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Não encontrado")
    if not can_manage(user, ex):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Não autorizado")

    ex.archived = payload.archived is True
    db.commit()
    db.refresh(ex)
    return serialize_exercise(ex)
