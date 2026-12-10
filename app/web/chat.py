"""Pagina e proxies do chat (Lote 14): /chat + /chat/api/*."""
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from app.web.deps import chamar_api, detalhe_do_erro, templates, token_da_requisicao, usuario_logado

router = APIRouter(include_in_schema=False)


@router.get("/chat", response_class=HTMLResponse)
async def pagina_chat(request: Request, com: str = "", erro: str = ""):
    token = token_da_requisicao(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    usuario = await usuario_logado(token)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    if usuario.get("role") == "ADMIN":
        return RedirectResponse(
            "/painel?erro=" + quote("O chat é exclusivo entre alunos e professores."),
            status_code=303,
        )

    contatos: list = []
    falhou = False
    try:
        resp = await chamar_api("GET", "/chat/contatos", token=token)
    except Exception:
        falhou = True
    else:
        if resp.status_code == 200 and isinstance(resp.json(), list):
            contatos = resp.json()
        else:
            falhou = True

    if not contatos:
        if falhou:
            return RedirectResponse(
                "/painel?erro=" + quote("Não foi possível abrir o chat. Verifique o uvicorn na porta 8000."),
                status_code=303,
            )
        return RedirectResponse(
            "/painel?erro=" + quote(
                "O chat fica disponível quando existe vínculo aprovado entre aluno e professor."
            ),
            status_code=303,
        )

    ids = {c.get("id") for c in contatos if isinstance(c, dict)}
    ativo = com if com in ids else contatos[0].get("id", "")

    return templates.TemplateResponse(
        request, "chat.html",
        {"usuario": usuario, "contatos": contatos, "ativo": ativo, "erro": erro},
    )


@router.get("/chat/api/disponivel")
async def chat_disponivel(request: Request):
    """Usado pelo menu do base.html: mostra o link Chat e o total de nao lidas."""
    token = token_da_requisicao(request)
    if not token:
        return JSONResponse({"disponivel": False, "naoLidas": 0})
    usuario = await usuario_logado(token)
    if not usuario or usuario.get("role") == "ADMIN":
        return JSONResponse({"disponivel": False, "naoLidas": 0})
    try:
        resp = await chamar_api("GET", "/chat/contatos", token=token)
    except Exception:
        return JSONResponse({"disponivel": False, "naoLidas": 0})
    dados = resp.json() if resp.status_code == 200 and isinstance(resp.json(), list) else []
    if not dados:
        return JSONResponse({"disponivel": False, "naoLidas": 0})
    total = sum(int(c.get("unread") or 0) for c in dados if isinstance(c, dict))
    return JSONResponse({"disponivel": True, "naoLidas": total})


@router.get("/chat/api/contatos")
async def chat_contatos_proxy(request: Request):
    token = token_da_requisicao(request)
    if not token:
        return JSONResponse([], status_code=401)
    usuario = await usuario_logado(token)
    if not usuario:
        return JSONResponse([], status_code=401)
    try:
        resp = await chamar_api("GET", "/chat/contatos", token=token)
    except Exception:
        return JSONResponse({"erro": "Servidor indisponível."}, status_code=503)
    if resp.status_code == 200:
        return JSONResponse(resp.json())
    return JSONResponse(
        {"erro": detalhe_do_erro(resp, "Não foi possível carregar os contatos.")},
        status_code=resp.status_code,
    )


@router.get("/chat/api/mensagens/{peer_id}")
async def chat_mensagens_proxy(request: Request, peer_id: str):
    token = token_da_requisicao(request)
    if not token:
        return JSONResponse({"erro": "Sessão expirada."}, status_code=401)
    usuario = await usuario_logado(token)
    if not usuario:
        return JSONResponse({"erro": "Sessão expirada."}, status_code=401)
    try:
        resp = await chamar_api("GET", f"/chat/mensagens/{peer_id}", token=token)
    except Exception:
        return JSONResponse({"erro": "Servidor indisponível."}, status_code=503)
    if resp.status_code == 200:
        return JSONResponse(resp.json())
    return JSONResponse(
        {"erro": detalhe_do_erro(resp, "Não foi possível carregar a conversa.")},
        status_code=resp.status_code,
    )


@router.post("/chat/api/mensagens/{peer_id}")
async def chat_enviar_proxy(request: Request, peer_id: str, mensagem: str = Form("")):
    token = token_da_requisicao(request)
    if not token:
        return JSONResponse({"erro": "Sessão expirada."}, status_code=401)
    usuario = await usuario_logado(token)
    if not usuario:
        return JSONResponse({"erro": "Sessão expirada."}, status_code=401)
    texto = (mensagem or "").strip()
    if not texto:
        return JSONResponse({"erro": "Mensagem vazia."}, status_code=400)
    try:
        resp = await chamar_api("POST", f"/chat/mensagens/{peer_id}", token=token, json={"body": texto})
    except Exception:
        return JSONResponse({"erro": "Servidor indisponível."}, status_code=503)
    if resp.status_code == 200:
        return JSONResponse(resp.json())
    return JSONResponse(
        {"erro": detalhe_do_erro(resp, "Não foi possível enviar a mensagem.")},
        status_code=resp.status_code,
    )