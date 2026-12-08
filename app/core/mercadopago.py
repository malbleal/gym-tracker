"""Integracao com o Mercado Pago (PIX e cartao recorrente) via REST.

Porta direta do lib/mercadopago.ts do app original. Credenciais ficam em
variaveis de ambiente (MERCADOPAGO_ACCESS_TOKEN / MERCADOPAGO_WEBHOOK_SECRET)
— nunca no cliente.
"""

import hashlib
import hmac

import requests

from app.core.config import settings

MP_BASE = "https://api.mercadopago.com"


class MercadoPagoError(Exception):
    def __init__(self, message: str, data=None, status_code: int = 0):
        super().__init__(message)
        self.data = data or {}
        self.status_code = status_code


def mp_access_token() -> str:
    return settings.mercadopago_access_token or ""


def mp_configured() -> bool:
    return bool(mp_access_token())


def _mp_fetch(
    path: str,
    *,
    method: str = "GET",
    payload: dict | None = None,
    idempotency_key: str | None = None,
) -> dict:
    headers = {
        "Authorization": f"Bearer {mp_access_token()}",
        "Content-Type": "application/json",
    }
    if idempotency_key:
        headers["X-Idempotency-Key"] = idempotency_key
    res = requests.request(method, f"{MP_BASE}{path}", json=payload, headers=headers, timeout=30)
    try:
        data = res.json()
    except ValueError:
        data = {}
    if not res.ok:
        raise MercadoPagoError(
            data.get("message") or f"Erro Mercado Pago ({res.status_code})",
            data=data,
            status_code=res.status_code,
        )
    return data


def create_pix_payment(
    *,
    amount_cents: int,
    email: str,
    first_name: str,
    cpf: str | None,
    description: str,
    external_ref: str,
    notification_url: str,
    idempotency_key: str,
) -> dict:
    """Cobranca PIX avulsa (um ciclo). Sem recorrencia nativa: nova cobranca a cada ciclo."""
    body: dict = {
        "transaction_amount": round(amount_cents / 100, 2),
        "payment_method_id": "pix",
        "description": description,
        "external_reference": external_ref,
        "notification_url": notification_url,
        "payer": {"email": email, "first_name": first_name},
    }
    if cpf and len(cpf) == 11 and cpf.isdigit():
        body["payer"]["identification"] = {"type": "CPF", "number": cpf}
    data = _mp_fetch("/v1/payments", method="POST", payload=body, idempotency_key=idempotency_key)
    tx = (data.get("point_of_interaction") or {}).get("transaction_data") or {}
    return {
        "id": str(data.get("id") or ""),
        "status": data.get("status") or "pending",
        "qrCodeBase64": tx.get("qr_code_base64"),
        "copyPaste": tx.get("qr_code"),
        "ticketUrl": tx.get("ticket_url"),
        "raw": data,
    }


def create_card_preapproval(
    *,
    amount_cents: int,
    email: str,
    external_ref: str,
    back_url: str,
    notification_url: str,
    reason: str,
) -> dict:
    """Assinatura recorrente de cartao (preapproval). Retorna init_point para o aluno informar o cartao."""
    body = {
        "reason": reason,
        "external_reference": external_ref,
        "payer_email": email,
        "back_url": back_url,
        "notification_url": notification_url,
        "auto_recurring": {
            "frequency": 1,
            "frequency_type": "months",
            "transaction_amount": round(amount_cents / 100, 2),
            "currency_id": "BRL",
        },
        "status": "pending",
    }
    data = _mp_fetch("/preapproval", method="POST", payload=body)
    return {
        "id": str(data.get("id") or ""),
        "initPoint": data.get("init_point") or data.get("sandbox_init_point"),
        "status": data.get("status") or "pending",
        "raw": data,
    }


def get_payment(payment_id: str) -> dict:
    return _mp_fetch(f"/v1/payments/{payment_id}")


def get_preapproval(preapproval_id: str) -> dict:
    return _mp_fetch(f"/preapproval/{preapproval_id}")


def cancel_preapproval(preapproval_id: str) -> dict:
    return _mp_fetch(f"/preapproval/{preapproval_id}", method="PUT", payload={"status": "cancelled"})


def map_payment_status(mp_status: str) -> str:
    """Mapeia status do Mercado Pago para o enum interno de PaymentStatus."""
    return {
        "approved": "CONFIRMED",
        "rejected": "REFUSED",
        "cancelled": "CANCELED",
        "refunded": "REFUNDED",
        "charged_back": "REFUNDED",
    }.get(mp_status or "", "PENDING")


def verify_webhook_signature(x_signature: str | None, x_request_id: str | None, data_id: str | None) -> bool:
    """Verifica a assinatura do webhook (x-signature) conforme especificacao do Mercado Pago."""
    secret = settings.mercadopago_webhook_secret
    if not secret or not x_signature:
        return False

    parts: dict[str, str] = {}
    for kv in x_signature.split(","):
        idx = kv.find("=")
        if idx > -1:
            parts[kv[:idx].strip()] = kv[idx + 1:].strip()
    ts = parts.get("ts")
    v1 = parts.get("v1")
    if not ts or not v1:
        return False

    # data.id alfanumerico deve ser convertido para minusculas no manifesto
    manifest = f"id:{(data_id or '').lower()};request-id:{x_request_id or ''};ts:{ts};"
    expected = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    try:
        return hmac.compare_digest(expected, v1)
    except Exception:
        return False
