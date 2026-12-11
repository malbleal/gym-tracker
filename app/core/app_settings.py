from sqlalchemy.orm import Session

from app.models import AppSetting

# Precos do Pro (aluno) em centavos, um por periodo de cobranca
SETTING_PRO_PRICE_MONTHLY = "pro_price_monthly_cents"
SETTING_PRO_PRICE_QUARTERLY = "pro_price_quarterly_cents"
SETTING_PRO_PRICE_YEARLY = "pro_price_yearly_cents"
# Legado do Lote 9: preco unico do Pro; hoje serve como fallback do MENSAL
SETTING_PRO_PRICE_CENTS = "pro_price_cents"

# Precos do Professor PRO em centavos (plano proprio, mais caro que o de aluno)
SETTING_PROF_PRICE_MONTHLY = "prof_price_monthly_cents"
SETTING_PROF_PRICE_QUARTERLY = "prof_price_quarterly_cents"
SETTING_PROF_PRICE_YEARLY = "prof_price_yearly_cents"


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


def _ler_cents(db: Session, key: str) -> int | None:
    v = get_setting(db, key)
    if v is None or v == "":
        return None
    try:
        return int(v)
    except ValueError:
        return None


def get_pro_prices_cents(db: Session) -> dict:
    """Preco do Pro (aluno) por periodo, em centavos. None = nao definido."""
    mensal = _ler_cents(db, SETTING_PRO_PRICE_MONTHLY)
    if mensal is None:
        mensal = _ler_cents(db, SETTING_PRO_PRICE_CENTS)  # herda o preco unico definido antes
    return {
        "MONTHLY": mensal,
        "QUARTERLY": _ler_cents(db, SETTING_PRO_PRICE_QUARTERLY),
        "YEARLY": _ler_cents(db, SETTING_PRO_PRICE_YEARLY),
    }


def get_prof_prices_cents(db: Session) -> dict:
    """Preco do Professor PRO por periodo, em centavos. None = nao definido."""
    return {
        "MONTHLY": _ler_cents(db, SETTING_PROF_PRICE_MONTHLY),
        "QUARTERLY": _ler_cents(db, SETTING_PROF_PRICE_QUARTERLY),
        "YEARLY": _ler_cents(db, SETTING_PROF_PRICE_YEARLY),
    }


def get_pro_price_cents(db: Session, period: str = "MONTHLY") -> int | None:
    """Compatibilidade: preco do Pro em centavos (mensal por padrao)."""
    return get_pro_prices_cents(db).get(period)