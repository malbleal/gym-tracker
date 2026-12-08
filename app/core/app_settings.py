from sqlalchemy.orm import Session

from app.models import AppSetting

SETTING_PRO_PRICE_CENTS = "pro_price_cents"


def get_setting(db: Session, key: str) -> str | None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    return row.value if row else None


def set_setting(db: Session, key: str, value: str) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=key, value=value))
    db.commit()


def get_pro_price_cents(db: Session) -> int | None:
    """Preco do Pro em centavos (configuravel pelo ADMIN). None se nao definido."""
    v = get_setting(db, SETTING_PRO_PRICE_CENTS)
    if v is None or v == "":
        return None
    try:
        n = int(v)
    except ValueError:
        return None
    return n
