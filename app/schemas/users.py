from pydantic import BaseModel


class ProfessorLinkIn(BaseModel):
    action: str = "validate"
    code: str = ""


class LinkDecisionIn(BaseModel):
    decision: str  # "accept" | "reject"


class AdminActionIn(BaseModel):
    action: str
    new_role: str | None = None
    new_password: str | None = None
    period: str | None = None  # set_plan: FREE | MONTHLY | QUARTERLY | YEARLY
    teacher_type: str | None = None  # set_teacher_type: PARCERIA | PRO (Lote 15a)


class AnuncioIn(BaseModel):
    """Aviso coletivo do ADMIN (Lote 17): mão única, sem resposta."""
    title: str
    body: str = ""
    audience: str = "todos"  # todos | alunos | professores