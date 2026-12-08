import re

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt as pyjwt
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import decode_token
from app.models import AccountStatus, User

bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Nao autenticado.")
    try:
        payload = decode_token(credentials.credentials)
    except pyjwt.ExpiredSignatureError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token expirado. Faca login novamente.")
    except pyjwt.InvalidTokenError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token invalido.")

    user = db.get(User, payload.get("sub"))
    # Revalidacao fresca no banco (espelha o callback jwt do NextAuth):
    # contas desativadas deixam de acessar mesmo com token valido.
    if not user or user.status != AccountStatus.ACTIVE:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Nao autenticado.")
    return user
