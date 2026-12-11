import calendar
import json
import math
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.app_settings import (
    SETTING_PROF_PRICE_MONTHLY,
    SETTING_PROF_PRICE_QUARTERLY,
    SETTING_PROF_PRICE_YEARLY,
    SETTING_PRO_PRICE_MONTHLY,
    SETTING_PRO_PRICE_QUARTERLY,
    SETTING_PRO_PRICE_YEARLY,
    get_prof_prices_cents,
    get_pro_prices_cents,
    set_setting,
)
from app.core.config import settings
from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.mercadopago import (
    cancel_preapproval,
    create_card_preapproval,
    create_pix_payment,
    get_payment,
    get_preapproval,
    map_payment_status,
    mp_configured,
    verify_webhook_signature,
)
from app.models import (
    Payment,
    PaymentMethod,
    PaymentStatus,
    PlanType,
    Role,
    Subscription,
    SubStatus,
    User,
    WorkoutPlan,
)
from app.routers.workouts import PLAN_LIMITS, effective_plan_type
from app.schemas.subscription import CheckoutIn, ProPriceIn

router = APIRouter(tags=["Assinaturas"])

# Periodos de cobranca do Pro: meses de acesso por periodo
PERIODO_MESES = {"MONTHLY": 1, "QUARTERLY": 3, "YEARLY": 12}
PERIODO_ROTULO = {"MONTHLY": "mensal", "QUARTERLY": "trimestral", "YEARLY": "anual"}


def add_months(dt: datetime, months: int) -> datetime:
    """Equivalente a setMonth do JS, seguro em fim de mes (31/01 + 1 -> 28/02)."""
    total = dt.month - 1 + months
    year = dt.year + total // 12
    month = total % 12 + 1
    day = min(dt.day, calendar.monthrange(year, month)[1])
    return dt.replace(year=year, month=month, day=day)


def add_one_month(dt: datetime) -> datetime:
    """Mantido por compatibilidade com os scripts."""
    return add_months(dt, 1)


def _meses_do_ref(external_ref: str | None) -> int:
    """Periodo gravado no sufixo do external_ref (sub_<uid>_<ts>_<PERIOD>). Padrao: mensal."""
    if external_ref:
        partes = external_ref.split("_")
        if partes and partes[-1].upper() in PERIODO_MESES:
            return PERIODO_MESES[partes[-1].upper()]
    return 1


def activate_pro(db: Session, user_id: str, months: int = 1) -> None:
    """Libera o Pro por `months` meses. Se o Pro ainda estiver valendo, o novo periodo
    comeca no fim do atual (renovacao feita antes de vencer empilha, nao perde dias).
    Quem paga e PROFESSOR vira Professor PRO na hora — sem solicitar ao ADMIN."""
    agora = datetime.now(timezone.utc).replace(tzinfo=None)
    sub = db.query(Subscription).filter(Subscription.user_id == user_id).first()
    base = agora
    if sub and sub.plan == PlanType.PRO and sub.current_period_end and sub.current_period_end > agora:
        base = sub.current_period_end
    if not sub:
        sub = Subscription(user_id=user_id)
        db.add(sub)
    sub.plan = PlanType.PRO
    sub.status = SubStatus.ACTIVE
    sub.gateway = "mercadopago"
    sub.current_period_end = add_months(base, months)
    pagador = db.get(User, user_id)
    if pagador and pagador.role == Role.PROFESSOR and (pagador.tipo_professor or "PARCERIA") != "PRO":
        pagador.tipo_professor = "PRO"  # pagou, e PRO: o Parceria so o ADMIN atribui
    db.commit()


def _checkout_falhou() -> JSONResponse:
    return JSONResponse(
        status_code=500,
        content={"error": "Não foi possível iniciar o pagamento. Tente novamente."},
    )


@router.get("/assinatura")
def minha_assinatura(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Situacao da assinatura do usuario logado + uso de fichas + precos do Pro e do Professor PRO."""
    sub = db.query(Subscription).filter(Subscription.user_id == user.id).first()
    eff = effective_plan_type(sub)
    count = db.query(WorkoutPlan).filter(WorkoutPlan.student_id == user.id).count()

    # Ultimo pagamento PIX pendente (para retomar exibicao do QR, se houver)
    pending_pix = (
        db.query(Payment)
        .filter(
            Payment.user_id == user.id,
            Payment.method == PaymentMethod.PIX,
            Payment.status == PaymentStatus.PENDING,
        )
        .order_by(Payment.created_at.desc())
        .first()
    )

    return {
        "plan": eff.value,
        "status": sub.status.value if sub else "ACTIVE",
        "subscriptionPlan": sub.plan.value if sub else "FREE",
        "currentPeriodEnd": sub.current_period_end.isoformat() if sub and sub.current_period_end else None,
        "count": count,
        "limit": PLAN_LIMITS[eff],
        "limits": {"FREE": PLAN_LIMITS[PlanType.FREE], "PRO": PLAN_LIMITS[PlanType.PRO]},
        "prices": get_pro_prices_cents(db),
        "profPrices": get_prof_prices_cents(db),
        "proPriceCents": get_pro_prices_cents(db)["MONTHLY"],
        "paymentsConfigured": mp_configured(),
        "pendingPix": {
            "id": pending_pix.id,
            "qrCode": pending_pix.pix_qr_code,
            "copyPaste": pending_pix.pix_copy_paste,
            "amountCents": pending_pix.amount_cents,
        }
        if pending_pix
        else None,
    }


@router.post("/assinatura/checkout")
def checkout(
    payload: CheckoutIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Inicia a contratacao do Pro (PIX mensal/trimestral/anual ou cartao mensal).
    Professor contrata o Professor PRO (preco proprio); aluno, o Pro de aluno.
    O Pro SO e liberado quando o pagamento e confirmado (webhook ou polling)."""
    eh_professor = user.role == Role.PROFESSOR
    nome_plano = "Professor PRO" if eh_professor else "Pro"

    method = "CARD" if payload.method == "CARD" else "PIX"
    periodo = (payload.period or "MONTHLY").upper()
    if periodo not in PERIODO_MESES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Período inválido.")
    months = PERIODO_MESES[periodo]

    if method == "CARD" and periodo != "MONTHLY":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "No cartão a cobrança recorrente é mensal. Para trimestral e anual, use o PIX.",
        )

    sub = db.query(Subscription).filter(Subscription.user_id == user.id).first()
    if effective_plan_type(sub) == PlanType.PRO:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"Você já possui o plano {nome_plano} ativo."
        )

    precos = get_prof_prices_cents(db) if eh_professor else get_pro_prices_cents(db)
    price_cents = precos.get(periodo)
    if price_cents is None or price_cents <= 0:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"O preço do plano {nome_plano} ainda não foi definido. Contate o administrador.",
        )

    if not mp_configured():
        return JSONResponse(
            status_code=503,
            content={
                "error": "Os pagamentos ainda não foram configurados. Tente novamente em breve.",
                "notConfigured": True,
            },
        )

    # Garante a assinatura (como PENDING ate a confirmacao)
    if sub:
        sub.status = SubStatus.PENDING
        sub.gateway = "mercadopago"
    else:
        sub = Subscription(
            user_id=user.id,
            plan=PlanType.FREE,
            status=SubStatus.PENDING,
            gateway="mercadopago",
        )
        db.add(sub)
    db.commit()
    db.refresh(sub)

    external_ref = f"sub_{user.id}_{int(datetime.now().timestamp() * 1000)}_{periodo}"
    notification_url = f"{settings.api_base_url.rstrip('/')}/webhooks/mercadopago"
    descricao = f"GymTracker {nome_plano} - plano {PERIODO_ROTULO[periodo]}"

    if method == "PIX":
        try:
            pix = create_pix_payment(
                amount_cents=price_cents,
                email=user.email,
                first_name=(user.name or "Aluno").split(" ")[0],
                cpf=user.cpf,
                description=descricao,
                external_ref=external_ref,
                notification_url=notification_url,
                idempotency_key=external_ref,
            )
        except Exception:
            return _checkout_falhou()

        payment = Payment(
            user_id=user.id,
            subscription_id=sub.id,
            amount_cents=price_cents,
            method=PaymentMethod.PIX,
            status=PaymentStatus.PENDING,
            gateway="mercadopago",
            gateway_payment_id=pix["id"] or None,
            external_ref=external_ref,
            pix_qr_code=pix["qrCodeBase64"],
            pix_copy_paste=pix["copyPaste"],
        )
        db.add(payment)
        db.commit()
        return {
            "method": "PIX",
            "period": periodo,
            "paymentId": payment.id,
            "qrCode": pix["qrCodeBase64"],
            "copyPaste": pix["copyPaste"],
            "amountCents": price_cents,
        }

    # Cartao: assinatura recorrente mensal (preapproval) — redireciona para o init_point
    back_url = f"{settings.app_base_url.rstrip('/')}/minha-assinatura?status=retorno"
    try:
        pre = create_card_preapproval(
            amount_cents=price_cents,
            email=user.email,
            external_ref=external_ref,
            back_url=back_url,
            notification_url=notification_url,
            reason=descricao,
        )
    except Exception:
        return _checkout_falhou()

    sub.gateway_sub_id = pre["id"] or None
    sub.gateway = "mercadopago"
    db.commit()

    payment = Payment(
        user_id=user.id,
        subscription_id=sub.id,
        amount_cents=price_cents,
        method=PaymentMethod.CARD,
        status=PaymentStatus.PENDING,
        gateway="mercadopago",
        gateway_payment_id=(
            f"preapproval_{pre['id']}_{int(datetime.now().timestamp() * 1000)}" if pre["id"] else None
        ),
        external_ref=external_ref,
    )
    db.add(payment)
    db.commit()
    return {"method": "CARD", "period": periodo, "initPoint": pre["initPoint"]}


@router.get("/assinatura/payment/{payment_id}")
def status_pagamento(
    payment_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Consulta o status de um pagamento (polling do PIX). A liberacao do Pro ocorre no webhook."""
    payment = db.query(Payment).filter(Payment.id == payment_id).first()
    if not payment or payment.user_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Não encontrado")

    # Se ainda pendente, tenta uma consulta de reforco ao gateway (defesa extra alem do webhook)
    if payment.status == PaymentStatus.PENDING and payment.gateway_payment_id and mp_configured():
        try:
            mp = get_payment(payment.gateway_payment_id)
            mapped = map_payment_status(mp.get("status") or "pending")
            if mapped != "PENDING":
                payment.status = PaymentStatus(mapped)
                if mapped == "CONFIRMED":
                    activate_pro(db, user.id, _meses_do_ref(payment.external_ref))
                else:
                    db.commit()
        except Exception:
            pass  # ignora falha de consulta pontual; webhook e a fonte autoritativa

    sub = db.query(Subscription).filter(Subscription.user_id == user.id).first()
    eff = effective_plan_type(sub)
    return {"status": payment.status.value, "plan": eff.value}


@router.post("/assinatura/cancel")
def cancelar_assinatura(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Cancela a assinatura. Mantem o Pro ate o fim do periodo pago (downgrade ocorre depois)."""
    sub = db.query(Subscription).filter(Subscription.user_id == user.id).first()
    if not sub or sub.plan != PlanType.PRO:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Você não possui uma assinatura Pro ativa.")

    # Cancela a recorrencia de cartao no gateway, se houver
    if sub.gateway_sub_id and mp_configured():
        try:
            cancel_preapproval(sub.gateway_sub_id)
        except Exception:
            print("Falha ao cancelar preapproval no gateway")

    sub.status = SubStatus.CANCELED
    db.commit()
    return {
        "ok": True,
        "message": "Assinatura cancelada. Você mantém o Pro até o fim do período pago.",
    }


@router.get("/admin/settings")
def admin_get_settings(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Configuracoes gerais do app (somente ADMIN): precos do Pro e do Professor PRO."""
    if user.role != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Acesso negado")
    precos = get_pro_prices_cents(db)
    return {
        "proPriceCents": precos["MONTHLY"],
        "prices": precos,
        "profPrices": get_prof_prices_cents(db),
        "limits": {"FREE": PLAN_LIMITS[PlanType.FREE], "PRO": PLAN_LIMITS[PlanType.PRO]},
    }


@router.put("/admin/settings")
def admin_put_settings(
    payload: ProPriceIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if user.role != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Acesso negado")

    plano = (payload.plan or "MONTHLY").upper()
    if plano not in PERIODO_MESES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Plano inválido")

    tipo = (payload.kind or "ALUNO").upper()
    if tipo not in ("ALUNO", "PROFESSOR"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Tipo de plano inválido")

    cents = payload.proPriceCents
    if not math.isfinite(cents) or cents < 0 or cents > 100000000:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Valor inválido")
    cents = int(round(cents))

    chaves = {
        "ALUNO": {
            "MONTHLY": SETTING_PRO_PRICE_MONTHLY,
            "QUARTERLY": SETTING_PRO_PRICE_QUARTERLY,
            "YEARLY": SETTING_PRO_PRICE_YEARLY,
        },
        "PROFESSOR": {
            "MONTHLY": SETTING_PROF_PRICE_MONTHLY,
            "QUARTERLY": SETTING_PROF_PRICE_QUARTERLY,
            "YEARLY": SETTING_PROF_PRICE_YEARLY,
        },
    }[tipo]
    set_setting(db, chaves[plano], str(cents))
    return {"ok": True, "plan": plano, "kind": tipo, "proPriceCents": cents}


@router.post("/webhooks/mercadopago")
async def webhook_mercadopago(
    request: Request,
    db: Session = Depends(get_db),
):
    """Webhook do Mercado Pago. Fonte autoritativa para liberar o Pro.

    Autentica a assinatura, consulta o recurso no gateway e atualiza pagamento +
    assinatura de forma idempotente.
    """
    raw = await request.body()
    try:
        body = json.loads(raw) if raw else {}
    except ValueError:
        body = {}

    x_signature = request.headers.get("x-signature")
    x_request_id = request.headers.get("x-request-id")

    qp = request.query_params
    trigger = body.get("type") or body.get("topic") or qp.get("type") or qp.get("topic")
    data = body.get("data")
    data_id = str(data["id"]) if isinstance(data, dict) and data.get("id") is not None else None
    data_id = data_id or qp.get("data.id") or qp.get("id")

    # Nunca confiar no corpo sem validar a assinatura
    if not verify_webhook_signature(x_signature, x_request_id, data_id):
        print("Webhook MP com assinatura inválida")
        return JSONResponse(status_code=401, content={"error": "assinatura inválida"})

    if not data_id:
        return {"ok": True}

    try:
        if trigger == "payment":
            # Pagamento avulso (PIX mensal, trimestral ou anual)
            mp = get_payment(data_id)
            mapped = map_payment_status(mp.get("status") or "pending")
            external_ref = mp.get("external_reference") or None

            payment = db.query(Payment).filter(Payment.gateway_payment_id == data_id).first()
            if not payment and external_ref:
                payment = (
                    db.query(Payment)
                    .filter(
                        Payment.external_ref == external_ref,
                        Payment.method == PaymentMethod.PIX,
                    )
                    .order_by(Payment.created_at.desc())
                    .first()
                )
            if not payment:
                return {"ok": True}

            # Idempotencia: se ja confirmado, nada a fazer
            if payment.status == PaymentStatus.CONFIRMED and mapped == "CONFIRMED":
                return {"ok": True, "already": True}

            payment.status = PaymentStatus(mapped)
            payment.gateway_payment_id = data_id
            if mapped == "CONFIRMED":
                activate_pro(db, payment.user_id, _meses_do_ref(payment.external_ref or external_ref))
            else:
                db.commit()
            return {"ok": True}

        if trigger in ("subscription_preapproval", "preapproval"):
            # Assinatura recorrente de cartao (mensal)
            pre = get_preapproval(data_id)
            gateway_status = pre.get("status") or "pending"
            external_ref = pre.get("external_reference") or None

            sub = db.query(Subscription).filter(Subscription.gateway_sub_id == data_id).first()
            user_id = sub.user_id if sub else None
            if not user_id and external_ref:
                # externalRef = sub_<userId>_<ts>_<PERIOD>
                parts = external_ref.split("_")
                if len(parts) >= 2:
                    user_id = parts[1]
            if not user_id:
                return {"ok": True}

            if gateway_status == "authorized":
                db.query(Subscription).filter(Subscription.user_id == user_id).update(
                    {"gateway_sub_id": data_id}
                )
                db.commit()
                activate_pro(db, user_id, _meses_do_ref(external_ref))
                # Registra/atualiza pagamento do cartao como confirmado.
                # Somente o mais recente: gateway_payment_id e unico no banco.
                pending_card = (
                    db.query(Payment)
                    .filter(
                        Payment.user_id == user_id,
                        Payment.method == PaymentMethod.CARD,
                        Payment.status == PaymentStatus.PENDING,
                    )
                    .order_by(Payment.created_at.desc())
                    .first()
                )
                if pending_card:
                    pending_card.status = PaymentStatus.CONFIRMED
                    pending_card.gateway_payment_id = f"preapproval_{data_id}"
                    db.commit()
            elif gateway_status == "cancelled":
                db.query(Subscription).filter(Subscription.user_id == user_id).update(
                    {"status": SubStatus.CANCELED}
                )
                db.commit()
            return {"ok": True}

        return {"ok": True}
    except Exception:
        # Responde 200 para evitar reenvios infinitos em erros nao recuperaveis de
        # parsing; falhas de assinatura ja retornaram 401 acima.
        return {"ok": True}