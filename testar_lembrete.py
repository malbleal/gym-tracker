"""Lote 17 - teste: aproxima o vencimento do Pro de um usuario.
Uso:  $env:PYTHONPATH="C:\MEU-TREINO"; python testar_lembrete.py aluno2@teste.com 6
dias: 6 -> "7 dias" | 2 -> "3 dias" | 1 -> "amanha" | 0 -> "hoje" | -1 -> "expirou"
"""
import sys
from datetime import datetime, timedelta, timezone

from app.core.database import SessionLocal
from app.models import Notification, PlanType, Subscription, SubStatus, User

email = sys.argv[1] if len(sys.argv) > 1 else "aluno2@teste.com"
dias = int(sys.argv[2]) if len(sys.argv) > 2 else 6

db = SessionLocal()
u = db.query(User).filter(User.email == email).first()
if not u:
    raise SystemExit(f"Usuario {email} nao encontrado.")
sub = db.query(Subscription).filter(Subscription.user_id == u.id).first()
if not sub:
    sub = Subscription(user_id=u.id)
    db.add(sub)
sub.plan = PlanType.PRO
sub.status = SubStatus.ACTIVE
sub.current_period_end = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=dias)
db.query(Notification).filter(Notification.user_id == u.id).delete()  # teste previsivel
db.commit()
print(f"OK: {email} com Pro vencendo em {dias} dia(s). Abra o painel e espere o sininho carregar.")