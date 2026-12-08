r"""DEV ONLY — simula eventos do Mercado Pago para testar o ciclo de assinatura localmente.

Uso (na raiz C:\MEU-TREINO, com o venv ativo):
  python scripts\simular_assinatura.py --email aluno@teste.com --pro         # aprova um PIX (vira PRO)
  python scripts\simular_assinatura.py --email aluno@teste.com --pendente    # gera PIX aguardando pagamento
  python scripts\simular_assinatura.py --email aluno@teste.com --vencer      # encerra o periodo pago
  python scripts\simular_assinatura.py --email aluno@teste.com --restaurar   # volta a FREE/ACTIVE limpa
"""

import argparse
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.app_settings import get_pro_price_cents  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402
from app.models import (  # noqa: E402
    Payment,
    PaymentMethod,
    PaymentStatus,
    PlanType,
    SubStatus,
    Subscription,
    User,
)
from app.routers.subscriptions import activate_pro  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulador de eventos Mercado Pago (dev only)")
    parser.add_argument("--email", required=True)
    grupo = parser.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--pro", action="store_true", help="aprova um pagamento PIX (ativa PRO por 1 mes)")
    grupo.add_argument("--pendente", action="store_true", help="gera um PIX pendente (QR ficticio)")
    grupo.add_argument("--vencer", action="store_true", help="coloca current_period_end no passado")
    grupo.add_argument("--restaurar", action="store_true", help="volta a assinatura para FREE/ACTIVE")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == args.email).first()
        if not user:
            sys.exit(f"Usuario {args.email} nao encontrado")
        sub = db.query(Subscription).filter(Subscription.user_id == user.id).first()
        preco = get_pro_price_cents(db) or 1990
        agora = datetime.now(timezone.utc).replace(tzinfo=None)

        if args.pro:
            if not sub:
                sub = Subscription(
                    user_id=user.id,
                    plan=PlanType.FREE,
                    status=SubStatus.PENDING,
                    gateway="mercadopago",
                )
                db.add(sub)
                db.commit()
            activate_pro(db, user.id)
            db.add(
                Payment(
                    user_id=user.id,
                    subscription_id=sub.id,
                    amount_cents=preco,
                    method=PaymentMethod.PIX,
                    status=PaymentStatus.CONFIRMED,
                    gateway="mercadopago",
                    gateway_payment_id=f"sim_{uuid.uuid4().hex}",
                    external_ref=f"sim_{user.id}_{uuid.uuid4().hex}",
                )
            )
            db.commit()
            acao = "PIX aprovado (simulado)"
        elif args.pendente:
            if not sub:
                sub = Subscription(
                    user_id=user.id,
                    plan=PlanType.FREE,
                    status=SubStatus.PENDING,
                    gateway="mercadopago",
                )
                db.add(sub)
            else:
                # Espelha o upsert do checkout real: assinatura vai a PENDING ate a confirmacao
                sub.status = SubStatus.PENDING
                sub.gateway = "mercadopago"
            db.commit()
            db.add(
                Payment(
                    user_id=user.id,
                    subscription_id=sub.id,
                    amount_cents=preco,
                    method=PaymentMethod.PIX,
                    status=PaymentStatus.PENDING,
                    gateway="mercadopago",
                    gateway_payment_id=f"sim_{uuid.uuid4().hex}",
                    external_ref=f"sim_{user.id}_{uuid.uuid4().hex}",
                )
            )
            db.commit()
            acao = "PIX pendente (simulado, assinatura em PENDING)"
        elif args.vencer:
            if not sub:
                sys.exit("Usuario sem assinatura; nada a vencer")
            sub.current_period_end = agora - timedelta(hours=1)
            db.commit()
            acao = "periodo colocado no passado (simulado)"
        else:  # --restaurar
            if not sub:
                sub = Subscription(user_id=user.id)
                db.add(sub)
            sub.plan = PlanType.FREE
            sub.status = SubStatus.ACTIVE
            sub.current_period_end = None
            sub.gateway = None
            sub.gateway_sub_id = None
            db.query(Payment).filter(
                Payment.user_id == user.id,
                Payment.external_ref.like("sim_%"),
            ).delete()
            db.commit()
            acao = "assinatura restaurada para FREE/ACTIVE"

        fresh = db.query(Subscription).filter(Subscription.user_id == user.id).first()
        print(
            f"[{args.email}] {acao} -> plan={fresh.plan.value} status={fresh.status.value} "
            f"currentPeriodEnd={fresh.current_period_end}"
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
