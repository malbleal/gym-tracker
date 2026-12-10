"""Chat direto aluno <-> professor (Lote 14).

Regras de acesso:
- ALUNO conversa somente com o professor real ao qual esta vinculado
  (vinculo a um ADMIN nao libera chat);
- PROFESSOR conversa com seus alunos vinculados ativos;
- ADMIN nao conversa (a API devolve lista vazia e recusa envios).
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.deps import get_current_user
from app.models import AccountStatus, ChatMessage, Role, User
from app.routers.users import notificar

router = APIRouter(tags=["Chat"])

LIMITE_MENSAGEM = 2000


class MensagemIn(BaseModel):
    body: str


def contatos_do_usuario(db: Session, user: User) -> list[User]:
    """Com quem o usuario logado pode conversar. ADMIN: ninguem."""
    if user.role == Role.ALUNO:
        if not user.teacher_id:
            return []
        professor = db.query(User).filter(User.id == user.teacher_id).first()
        if (
            not professor
            or professor.role != Role.PROFESSOR
            or professor.status != AccountStatus.ACTIVE
        ):
            return []
        return [professor]
    if user.role == Role.PROFESSOR:
        return (
            db.query(User)
            .filter(
                User.teacher_id == user.id,
                User.role == Role.ALUNO,
                User.status == AccountStatus.ACTIVE,
            )
            .order_by(User.name.asc())
            .all()
        )
    return []


def _pares(user: User, peer: User):
    return or_(
        and_(ChatMessage.sender_id == user.id, ChatMessage.recipient_id == peer.id),
        and_(ChatMessage.sender_id == peer.id, ChatMessage.recipient_id == user.id),
    )


def _nao_lidas(db: Session, de: User, para: User) -> int:
    return int(
        db.query(func.count(ChatMessage.id))
        .filter(
            ChatMessage.sender_id == de.id,
            ChatMessage.recipient_id == para.id,
            ChatMessage.read_at.is_(None),
        )
        .scalar()
        or 0
    )


def _serializar(m: ChatMessage, user: User) -> dict:
    return {
        "id": m.id,
        "mine": m.sender_id == user.id,
        "body": m.body,
        "createdAt": m.created_at.isoformat() if m.created_at else None,
        "readAt": m.read_at.isoformat() if m.read_at else None,
    }


@router.get("/chat/contatos")
def chat_contatos(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Com quem conversar + quantas mensagens nao lidas de cada um."""
    saida = []
    for c in contatos_do_usuario(db, user):
        saida.append({"id": c.id, "name": c.name, "unread": _nao_lidas(db, c, user)})
    return saida


@router.get("/chat/mensagens/{peer_id}")
def chat_mensagens(
    peer_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Historico da conversa com um contato valido; marca as recebidas como lidas."""
    peer = next((c for c in contatos_do_usuario(db, user) if c.id == peer_id), None)
    if not peer:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Conversa não disponível.")

    mensagens = (
        db.query(ChatMessage)
        .filter(_pares(user, peer))
        .order_by(ChatMessage.created_at.asc())
        .all()
    )

    agora = datetime.now(timezone.utc).replace(tzinfo=None)
    db.query(ChatMessage).filter(
        ChatMessage.sender_id == peer.id,
        ChatMessage.recipient_id == user.id,
        ChatMessage.read_at.is_(None),
    ).update({"read_at": agora}, synchronize_session=False)
    db.commit()

    return {
        "peer": {"id": peer.id, "name": peer.name},
        "items": [_serializar(m, user) for m in mensagens],
    }


@router.post("/chat/mensagens/{peer_id}")
def chat_enviar(
    peer_id: str,
    payload: MensagemIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Envia mensagem para um contato valido e notifica o destinatario."""
    peer = next((c for c in contatos_do_usuario(db, user) if c.id == peer_id), None)
    if not peer:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Conversa não disponível.")

    texto = (payload.body or "").strip()
    if not texto:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Mensagem vazia.")
    if len(texto) > LIMITE_MENSAGEM:
        texto = texto[:LIMITE_MENSAGEM]

    msg = ChatMessage(sender_id=user.id, recipient_id=peer.id, body=texto)
    db.add(msg)
    db.flush()
    notificar(db, peer.id, f"Nova mensagem de {user.name}", texto[:80], f"/chat?com={user.id}")
    db.commit()
    db.refresh(msg)
    return _serializar(msg, user)