from pydantic import BaseModel

PERIODOS = ("MONTHLY", "QUARTERLY", "YEARLY")


class CheckoutIn(BaseModel):
    method: str = "PIX"
    period: str = "MONTHLY"


class ProPriceIn(BaseModel):
    proPriceCents: float
    plan: str = "MONTHLY"
    kind: str = "ALUNO"  # ALUNO = Pro do aluno | PROFESSOR = plano Professor PRO