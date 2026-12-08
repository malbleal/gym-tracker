import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core.config import settings
from app.core.database import SessionLocal
from app.core.security import hash_password
from app.models import AccountStatus, PlanType, Role, SubStatus, Subscription, User


def main() -> None:
    if not settings.admin_email or not settings.admin_initial_password:
        print("Defina ADMIN_EMAIL e ADMIN_INITIAL_PASSWORD no .env antes de rodar este script.")
        sys.exit(1)

    with SessionLocal() as db:
        email = settings.admin_email.lower().strip()
        existing = db.query(User).filter(User.email == email).first()
        if existing:
            print(f"Usuario {email} ja existe (role={existing.role.value}). Nada feito.")
            return

        admin = User(
            name="Administrador",
            email=email,
            cpf="00000000000",
            phone="00000000000",
            password_hash=hash_password(settings.admin_initial_password),
            role=Role.ADMIN,
            status=AccountStatus.ACTIVE,
            email_verified=datetime.now(timezone.utc),
        )
        db.add(admin)
        db.flush()
        db.add(Subscription(user_id=admin.id, plan=PlanType.FREE, status=SubStatus.ACTIVE))
        db.commit()
        print(f"ADMIN criado: {email}")


if __name__ == "__main__":
    main()
