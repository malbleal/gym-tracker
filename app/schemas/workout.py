from pydantic import BaseModel


class PlanExerciseIn(BaseModel):
    exerciseId: str
    sets: int = 3
    reps: int = 12
    weight: float = 0
    restSeconds: int | None = None
    notes: str | None = None


class PlanCreate(BaseModel):
    name: str
    notes: str | None = None
    studentId: str | None = None
    exercises: list[PlanExerciseIn] = []


class PlanUpdate(BaseModel):
    name: str | None = None
    notes: str | None = None
    exercises: list[PlanExerciseIn] | None = None


class SessionSetIn(BaseModel):
    setNumber: int = 1
    reps: int = 0
    weight: float = 0
    completed: bool = True
    exerciseName: str = ""
    muscleGroup: str = ""


class SessionCreate(BaseModel):
    planId: str
    durationMin: int | None = None
    sets: list[SessionSetIn] = []
