from pydantic import BaseModel


class CheckoutIn(BaseModel):
    method: str = "PIX"


class ProPriceIn(BaseModel):
    proPriceCents: float
