from pydantic import BaseModel


class ProfessorLinkIn(BaseModel):
    action: str = "validate"
    code: str = ""


class AdminActionIn(BaseModel):
    action: str
