from typing import Optional

from pydantic import BaseModel


class ExerciseCreate(BaseModel):
    name: str = ""
    muscleGroup: str = ""
    description: Optional[str] = None
    videoUrl: Optional[str] = None


class ExerciseUpdate(BaseModel):
    name: Optional[str] = None
    muscleGroup: Optional[str] = None
    description: Optional[str] = None
    videoUrl: Optional[str] = None
    archived: Optional[bool] = None
