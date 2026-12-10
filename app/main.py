from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.orm import Session

import app.models  # noqa: F401  (garante o registro dos models no metadata)
from app.core.config import settings
from app.core.database import get_db
from app.routers import chat, subscriptions, auth, exercises, users, workouts, extras

app = FastAPI(title="GymTracker API", version="0.5.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in getattr(settings, "frontend_origins", "").split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(exercises.router)
app.include_router(workouts.router)
app.include_router(users.router)
app.include_router(chat.router)
app.include_router(extras.router)


@app.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(text("SELECT 1"))
    return {"status": "ok", "database": "conectado"}

app.include_router(subscriptions.router)

# --- Paginas web (Jinja2) ---
from fastapi.staticfiles import StaticFiles
from app.web.pages import BASE_DIR as WEB_DIR, router as web_router

app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")
app.include_router(web_router)