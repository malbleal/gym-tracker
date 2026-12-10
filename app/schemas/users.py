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