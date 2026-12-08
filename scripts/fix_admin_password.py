from app.core.config import settings
from app.core.database import SessionLocal
from app.models import User, Role
from app.core.security import hash_password, verify_password

db = SessionLocal()
admin = db.query(User).filter(User.role == Role.ADMIN).first()
if not admin:
    raise SystemExit("Nenhum ADMIN encontrado no banco.")

senha = (settings.admin_initial_password or "").strip()
print("ADMIN no banco:", admin.email)
print("ADMIN_INITIAL_PASSWORD preenchido no .env:", "sim" if senha else "NAO - preencha antes")

if not senha:
    raise SystemExit("Preencha ADMIN_INITIAL_PASSWORD no .env e rode de novo.")

if not verify_password(senha, admin.password_hash):
    admin.password_hash = hash_password(senha)
    db.commit()
    print("Hash regravado: a senha do ADMIN agora e a que esta no .env.")
else:
    print("A senha do .env JA corresponde ao hash salvo - o problema era a digitacao no login.")

db.close()
