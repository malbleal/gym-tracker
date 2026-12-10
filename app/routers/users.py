import random
import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import or_
from sqlalchemy.orm import Session, selectinload

from app.core.database import get_db
from app.core.deps import get_current_user
from app.core.security import hash_password
from app.models import (
    AccountStatus,
    LinkRequest,
    Notification,
    PlanType,
    Role,
    Subscription,
    SubStatus,
    User,
    WorkoutPlan,
    WorkoutPlanExercise,
)
from app.routers.subscriptions import PERIODO_MESES, add_months
from app.routers.workouts import serialize_plan
from app.schemas.users import AdminActionIn, AnuncioIn, LinkDecisionIn, ProfessorLinkIn

router = APIRouter(tags=["Usuários"])

# Sem caracteres ambíguos (0/1/I/O), igual ao lib/codes.ts do app original
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

# Lote 17: níveis do lembrete de vencimento do Pro. Títulos únicos por nível —
# são eles que garantem o anti-duplicidade (cada nível sai uma vez por vigência).
LEMBRETES_ASSINATURA = (
    (0, "Sua assinatura expira hoje"),
    (1, "Sua assinatura expira amanhã"),
    (3, "Sua assinatura expira em 3 dias"),
    (7, "Sua assinatura expira em 7 dias"),
)


def generate_teacher_code(db: Session) -> str:
    """GYM-XXXXXX único no banco (15 tentativas + fallback de 8, como no original)."""
    for _ in range(15):
        code = "GYM-" + "".join(random.choice(CODE_ALPHABET) for _ in range(6))
        if not db.query(User).filter(User.teacher_code == code).first():
            return code
    return "GYM-" + "".join(random.choice(CODE_ALPHABET) for _ in range(8))


def notificar(db: Session, user_id: str, title: str, body: str = "", url: str = "") -> None:
    """Cria uma notificacao in-app (sininho flutuante). Nao faz commit sozinha."""
    db.add(
        Notification(
            user_id=user_id,
            title=(title or "")[:200],
            body=(body or "")[:500] or None,
            url=(url or "")[:300] or None,
        )
    )


def _lembrete_assinatura(db: Session, user: User) -> None:
    """Lote 17: cria o lembrete de vencimento do Pro, uma vez por nível.
    Disparado na leitura de /notificacoes (o sininho consulta a cada 30s),
    então dispensa job agendado. Ignora ADMIN e quem não tem Pro vigente."""
    if user.role == Role.ADMIN:
        return
    sub = db.query(Subscription).filter(Subscription.user_id == user.id).first()
    if not sub or sub.plan != PlanType.PRO or sub.status == SubStatus.PENDING:
        return
    fim = sub.current_period_end
    if not fim:
        return
    agora = datetime.now(timezone.utc).replace(tzinfo=None)
    if fim <= agora:
        titulo = "Sua assinatura expirou"
        ja_tem = (
            db.query(Notification)
            .filter(
                Notification.user_id == user.id,
                Notification.title == titulo,
                Notification.created_at >= fim,
            )
            .first()
        )
        if not ja_tem:
            notificar(
                db, user.id, titulo,
                "Seu período Pro terminou. Renove em Minha Assinatura para voltar aos benefícios.",
                "/minha-assinatura",
            )
            db.commit()
        return
    dias_restantes = (fim - agora).days
    for dias, titulo in LEMBRETES_ASSINATURA:
        if dias_restantes > dias:
            continue
        # Janela do nível: vale desde fim - dias. Se o lembrete deste nível já
        # saiu nesta vigência, não repete (título único por nível impede que um
        # bloqueie o outro).
        janela = fim - timedelta(days=dias)
        ja_tem = (
            db.query(Notification)
            .filter(
                Notification.user_id == user.id,
                Notification.title == titulo,
                Notification.created_at >= janela,
            )
            .first()
        )
        if not ja_tem:
            notificar(
                db, user.id, titulo,
                "Renove o plano Pro em Minha Assinatura para não perder os benefícios.",
                "/minha-assinatura",
            )
            db.commit()
        break


def serialize_teacher_ref(u: User | None) -> dict | None:
    return {"id": u.id, "name": u.name, "role": u.role.value} if u else None


def serialize_subscription(sub) -> dict | None:
    if not sub:
        return None
    return {
        "plan": sub.plan.value,
        "status": sub.status.value,
        "currentPeriodEnd": sub.current_period_end.isoformat() if sub.current_period_end else None,
    }


def serialize_student_summary(u: User) -> dict:
    return {
        "id": u.id,
        "name": u.name,
        "email": u.email,
        "status": u.status.value,
        "createdAt": u.created_at.isoformat() if u.created_at else None,
        "subscription": serialize_subscription(u.subscription),
        "_count": {"plansAsStudent": len(u.plans_as_student)},
    }


def serialize_user_full(u: User) -> dict:
    return {
        "id": u.id,
        "name": u.name,
        "email": u.email,
        "cpf": u.cpf,
        "phone": u.phone,
        "role": u.role.value,
        "status": u.status.value,
        "emailVerified": u.email_verified.isoformat() if u.email_verified else None,
        "teacherCode": u.teacher_code,
        "teacherCodeActive": u.teacher_code_active,
        "tipoProfessor": u.tipo_professor,  # Lote 15a: PARCERIA | PRO
        "teacherId": u.teacher_id,
        "createdAt": u.created_at.isoformat() if u.created_at else None,
        "teacher": serialize_teacher_ref(u.teacher),
        "subscription": serialize_subscription(u.subscription),
        "_count": {"students": len(u.students), "plansAsStudent": len(u.plans_as_student)},
    }


def require_staff(user: User) -> None:
    if user.role not in (Role.PROFESSOR, Role.ADMIN):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Não autorizado")


@router.get("/alunos")
def list_students(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Alunos vinculados ao professor (ou ao ADMIN) autenticado."""
    require_staff(user)
    students = (
        db.query(User)
        .options(selectinload(User.subscription), selectinload(User.plans_as_student))
        .filter(User.teacher_id == user.id, User.role == Role.ALUNO)
        .order_by(User.name.asc())
        .all()
    )
    return [serialize_student_summary(s) for s in students]


@router.get("/alunos/{student_id}")
def student_detail(student_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Detalhes de um aluno vinculado + as fichas dele. ADMIN acessa qualquer aluno."""
    require_staff(user)
    student = db.query(User).options(selectinload(User.subscription)).filter(User.id == student_id).first()
    if not student:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Aluno não encontrado")
    if user.role != Role.ADMIN and student.teacher_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Aluno não vinculado a você.")
    plans = (
        db.query(WorkoutPlan)
        .options(
            selectinload(WorkoutPlan.exercises).selectinload(WorkoutPlanExercise.exercise),
            selectinload(WorkoutPlan.sessions),
        )
        .filter(WorkoutPlan.student_id == student.id)
        .order_by(WorkoutPlan.updated_at.desc())
        .all()
    )
    return {
        "student": {
            "id": student.id,
            "name": student.name,
            "email": student.email,
            "status": student.status.value,
            "role": student.role.value,
            "teacherId": student.teacher_id,
            "subscription": serialize_subscription(student.subscription),
        },
        "plans": [serialize_plan(p, sessions_count=len(p.sessions)) for p in plans],
    }


@router.get("/meu-professor")
def my_teacher(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Situação atual do vínculo do aluno com seu professor + pedidos pendentes."""
    teacher_ref = None
    if user.teacher_id:
        t = db.query(User).filter(User.id == user.teacher_id).first()
        teacher_ref = serialize_teacher_ref(t)
    pedidos = (
        db.query(LinkRequest)
        .filter(LinkRequest.student_id == user.id, LinkRequest.status == "PENDING")
        .order_by(LinkRequest.created_at.desc())
        .all()
    )
    ids_professores = [p.teacher_id for p in pedidos]
    professores: dict[str, User] = {}
    if ids_professores:
        for t in db.query(User).filter(User.id.in_(ids_professores)).all():
            professores[t.id] = t
    return {
        "teacher": teacher_ref,
        "linkedToAdmin": teacher_ref is None or teacher_ref["role"] == "ADMIN",
        "role": user.role.value,
        "pendingRequests": [
            {
                "id": p.id,
                "teacher": serialize_teacher_ref(professores.get(p.teacher_id)),
                "createdAt": p.created_at.isoformat() if p.created_at else None,
            }
            for p in pedidos
        ],
    }


@router.post("/meu-professor")
def link_teacher(
    payload: ProfessorLinkIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Aluno valida o código ou cria um pedido de vínculo para aprovação do professor."""
    if user.role != Role.ALUNO:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Apenas alunos podem vincular-se a um professor.")
    code = (payload.code or "").strip().upper()
    if not code:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Informe o código do professor.")
    if payload.action not in ("validate", "transfer"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ação inválida")
    teacher = db.query(User).filter(User.teacher_code == code).first()
    if not teacher or teacher.role != Role.PROFESSOR:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Código inválido. Verifique com seu professor.")
    if teacher.status != AccountStatus.ACTIVE or not teacher.teacher_code_active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Este professor não está disponível no momento.")
    if teacher.id == user.teacher_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Você já está vinculado a este professor.")
    if payload.action == "validate":
        return {"ok": True, "teacher": {"id": teacher.id, "name": teacher.name}}
    # Lote 13: transferir agora CRIA UM PEDIDO pendente. O vinculo so é efetivado
    # quando o professor aprova, em /vinculos/solicitacoes.
    ja_pendente = (
        db.query(LinkRequest)
        .filter(
            LinkRequest.student_id == user.id,
            LinkRequest.teacher_id == teacher.id,
            LinkRequest.status == "PENDING",
        )
        .first()
    )
    if not ja_pendente:
        db.add(LinkRequest(student_id=user.id, teacher_id=teacher.id))
        notificar(
            db, teacher.id,
            "Novo pedido de vínculo",
            f"{user.name} solicitou treinar com você.",
            "/solicitacoes",
        )
    db.commit()
    return {"ok": True, "pending": True, "teacher": {"id": teacher.id, "name": teacher.name}}


@router.get("/vinculos/solicitacoes")
def listar_solicitacoes(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Pedidos de vínculo pendentes direcionados ao professor autenticado."""
    if user.role != Role.PROFESSOR:
        return []  # pedidos so existem para professores (codigos GYM-XXXXXX)
    pedidos = (
        db.query(LinkRequest)
        .filter(LinkRequest.teacher_id == user.id, LinkRequest.status == "PENDING")
        .order_by(LinkRequest.created_at.asc())
        .all()
    )
    ids_alunos = [p.student_id for p in pedidos]
    alunos: dict[str, User] = {}
    if ids_alunos:
        for a in db.query(User).options(selectinload(User.teacher)).filter(User.id.in_(ids_alunos)).all():
            alunos[a.id] = a
    saida = []
    for p in pedidos:
        a = alunos.get(p.student_id)
        if not a or a.role != Role.ALUNO:
            continue  # conta deixou de ser aluno; o pedido fica sem efeito
        atual = a.teacher.name if a.teacher else None
        saida.append({
            "id": p.id,
            "student": {"id": a.id, "name": a.name, "email": a.email},
            "currentTeacher": atual,
            "createdAt": p.created_at.isoformat() if p.created_at else None,
        })
    return saida


@router.post("/vinculos/solicitacoes/{request_id}")
def responder_solicitacao(
    request_id: str,
    payload: LinkDecisionIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Professor aceita ou recusa um pedido de vínculo."""
    if user.role != Role.PROFESSOR:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Apenas professores respondem solicitações.")
    if payload.decision not in ("accept", "reject"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Decisão inválida.")
    pedido = db.query(LinkRequest).filter(LinkRequest.id == request_id).first()
    if not pedido or pedido.status != "PENDING":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Solicitação não encontrada (ou já respondida).")
    if pedido.teacher_id != user.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Solicitação não é para você.")
    aluno = db.query(User).filter(User.id == pedido.student_id).first()
    if not aluno:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Aluno não encontrado.")
    if aluno.role != Role.ALUNO:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Esta conta não é mais um aluno.")
    if payload.decision == "accept":
        if user.status != AccountStatus.ACTIVE or not user.teacher_code_active:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Seu código está pausado. Reative-o antes de aceitar novos alunos.")
        aluno.teacher_id = user.id
        pedido.status = "ACCEPTED"
        # Os demais pedidos pendentes do mesmo aluno ficam sem efeito
        for outro in (
            db.query(LinkRequest)
            .filter(
                LinkRequest.student_id == aluno.id,
                LinkRequest.status == "PENDING",
                LinkRequest.id != pedido.id,
            )
            .all()
        ):
            outro.status = "CANCELED"
        notificar(db, aluno.id, "Vínculo aprovado", f"Prof. {user.name} aceitou seu pedido de vínculo.", "/painel")
    else:
        pedido.status = "REJECTED"
        notificar(db, aluno.id, "Pedido recusado", f"Prof. {user.name} não aceitou o pedido de vínculo agora.", "/painel")
    pedido.responded_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.commit()
    return {"ok": True}


@router.get("/notificacoes")
def listar_notificacoes(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Últimas 30 notificações do usuário + contagem de não lidas."""
    # Lote 17: antes de listar, avalia se tocou lembrete de vencimento do Pro.
    _lembrete_assinatura(db, user)
    itens = (
        db.query(Notification)
        .filter(Notification.user_id == user.id)
        .order_by(Notification.created_at.desc())
        .limit(30)
        .all()
    )
    nao_lidas = (
        db.query(Notification)
        .filter(Notification.user_id == user.id, Notification.read_at.is_(None))
        .count()
    )
    return {
        "unread": nao_lidas,
        "items": [
            {
                "id": n.id,
                "title": n.title,
                "body": n.body,
                "url": n.url,
                "read": n.read_at is not None,
                "createdAt": n.created_at.isoformat() if n.created_at else None,
            }
            for n in itens
        ],
    }


@router.post("/notificacoes/lidas")
def marcar_notificacoes_lidas(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Marca todas as notificações do usuário como lidas."""
    db.query(Notification).filter(
        Notification.user_id == user.id, Notification.read_at.is_(None)
    ).update(
        {"read_at": datetime.now(timezone.utc).replace(tzinfo=None)},
        synchronize_session=False,
    )
    db.commit()
    return {"ok": True}


@router.post("/notificacoes/{notification_id}/lida")
def marcar_notificacao_lida(
    notification_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Leitura individual (Lote 16.1): o clique na notificação marca somente ela."""
    n = (
        db.query(Notification)
        .filter(Notification.id == notification_id, Notification.user_id == user.id)
        .first()
    )
    if not n:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notificação não encontrada")
    if n.read_at is None:
        n.read_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.commit()
    return {"ok": True}


@router.get("/admin/users")
def admin_list_users(
    search: str | None = Query(None),
    role: str | None = Query(None),
    status_filter: str | None = Query(None, alias="status"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Lista de usuários com busca e filtros — somente ADMIN."""
    if user.role != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Não autorizado")
    query = db.query(User).options(
        selectinload(User.teacher),
        selectinload(User.subscription),
        selectinload(User.students),
        selectinload(User.plans_as_student),
    )
    if role in ("ADMIN", "PROFESSOR", "ALUNO"):
        query = query.filter(User.role == Role[role])
    if status_filter in ("ACTIVE", "INACTIVE"):
        query = query.filter(User.status == AccountStatus[status_filter])
    if search and search.strip():
        termo = search.strip()
        digitos = re.sub(r"\D", "", termo)
        condicoes = [User.name.ilike(f"%{termo}%"), User.email.ilike(f"%{termo}%")]
        if digitos:
            condicoes.append(User.cpf.like(f"%{digitos}%"))
        query = query.filter(or_(*condicoes))
    users = query.order_by(User.role.asc(), User.created_at.desc()).all()
    return [serialize_user_full(u) for u in users]


@router.patch("/admin/users/{user_id}")
def admin_user_action(
    user_id: str,
    payload: AdminActionIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Ações administrativas sobre um usuário — somente ADMIN."""
    if user.role != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Não autorizado")
    target = db.query(User).filter(User.id == user_id).first()
    if not target:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Usuário não encontrado")
    action = payload.action
    # Uma conta ADMIN não pode ser rebaixada, desativada, ter papel, senha, plano ou tipo alterados
    if target.role == Role.ADMIN and action in (
        "promote", "demote", "activate", "deactivate", "set_role", "reset_password", "set_plan", "set_teacher_type",
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Não é permitido alterar uma conta ADMIN.")
    if action == "promote":
        if target.role == Role.PROFESSOR:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Usuário já é professor.")
        target.role = Role.PROFESSOR
        target.teacher_code = target.teacher_code or generate_teacher_code(db)
        target.teacher_code_active = True
        target.tipo_professor = target.tipo_professor or "PARCERIA"  # Lote 15a: novo professor nasce Parceria
    elif action == "demote":
        if target.role != Role.PROFESSOR:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Usuário não é professor.")
        # Rebaixa para ALUNO; alunos vinculados são preservados (podem se revincular depois)
        target.role = Role.ALUNO
        target.teacher_code_active = False
        target.tipo_professor = None  # deixou de ser professor; o tipo deixa de existir
    elif action == "activate":
        target.status = AccountStatus.ACTIVE
    elif action == "deactivate":
        target.status = AccountStatus.INACTIVE
    elif action == "regenerate_code":
        if target.role != Role.PROFESSOR:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Apenas professores possuem código.")
        target.teacher_code = generate_teacher_code(db)
        target.teacher_code_active = True
    elif action == "toggle_code":
        if target.role != Role.PROFESSOR:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Apenas professores possuem código.")
        target.teacher_code_active = not target.teacher_code_active
    elif action == "set_role":
        if payload.new_role not in ("ALUNO", "PROFESSOR", "ADMIN"):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Papel inválido.")
        novo = Role[payload.new_role]
        if novo != target.role:
            target.role = novo
            if novo == Role.PROFESSOR:
                target.teacher_code = target.teacher_code or generate_teacher_code(db)
                target.teacher_code_active = True
                target.tipo_professor = target.tipo_professor or "PARCERIA"
            elif novo == Role.ALUNO:
                target.teacher_code_active = False
                target.tipo_professor = None
    elif action == "set_plan":
        # Concessao manual do plano pelo ADMIN. O Pro manual vale ate o fim do periodo
        # escolhido, contado a partir de agora; depois o retorno ao Free e automatico
        # (avaliado na leitura, sem job). FREE rebaixa na hora.
        periodo = (payload.period or "").upper()
        if periodo not in ("FREE",) + tuple(PERIODO_MESES):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Plano inválido.")
        agora = datetime.now(timezone.utc).replace(tzinfo=None)
        sub = db.query(Subscription).filter(Subscription.user_id == target.id).first()
        if periodo == "FREE":
            if sub:
                sub.plan = PlanType.FREE
                sub.status = SubStatus.ACTIVE
                sub.current_period_end = None
                sub.gateway_sub_id = None
        else:
            if not sub:
                sub = Subscription(user_id=target.id)
                db.add(sub)
            sub.plan = PlanType.PRO
            sub.status = SubStatus.ACTIVE
            sub.gateway = "manual"
            sub.gateway_sub_id = None
            sub.current_period_end = add_months(agora, PERIODO_MESES[periodo])
    elif action == "set_teacher_type":
        # Lote 15a: Professor Parceria (parceria, sem cobranca) ou Professor Pro (pago).
        # Mesmas funcionalidades para os dois; a diferenca hoje e apenas comercial.
        if target.role != Role.PROFESSOR:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Apenas professores possuem tipo.")
        if payload.teacher_type not in ("PARCERIA", "PRO"):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Tipo de professor inválido.")
        target.tipo_professor = payload.teacher_type
    elif action == "reset_password":
        nova = payload.new_password or ""
        if len(nova) < 6:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "A nova senha deve ter pelo menos 6 caracteres.")
        target.password_hash = hash_password(nova)
    else:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Ação inválida")
    db.commit()
    db.refresh(target)
    return serialize_user_full(target)


@router.post("/admin/anuncios")
def admin_criar_anuncio(
    payload: AnuncioIn,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Aviso coletivo de mão única (Lote 17): cria uma notificação no sininho de
    vários usuários de uma vez. Sem url — não é clicável e não tem resposta."""
    if user.role != Role.ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Não autorizado")
    titulo = (payload.title or "").strip()
    if not titulo:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Informe o título do aviso.")
    alvo = (payload.audience or "todos").strip().lower()
    if alvo not in ("todos", "alunos", "professores"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Público inválido.")
    query = db.query(User).filter(User.status == AccountStatus.ACTIVE)
    if alvo == "alunos":
        query = query.filter(User.role == Role.ALUNO)
    elif alvo == "professores":
        query = query.filter(User.role == Role.PROFESSOR)
    total = 0
    for destinatario in query.all():
        if destinatario.id == user.id:
            continue  # o próprio remetente não recebe o próprio aviso
        notificar(db, destinatario.id, titulo, payload.body or "")
        total += 1
    db.commit()
    return {"ok": True, "enviados": total}