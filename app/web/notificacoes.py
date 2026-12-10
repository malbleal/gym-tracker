from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.web.deps import chamar_api, token_da_requisicao, usuario_logado

router = APIRouter(include_in_schema=False)

_VAZIO = {"unread": 0, "items": []}


@router.get("/notificacoes/json")
async def notificacoes_json(request: Request):
    """Proxy com cookie para o sininho: GET /notificacoes da API pede Bearer."""
    token = token_da_requisicao(request)
    if not token:
        return JSONResponse(_VAZIO)
    usuario = await usuario_logado(token)
    if not usuario:
        return JSONResponse(_VAZIO)
    try:
        resp = await chamar_api("GET", "/notificacoes", token=token)
    except Exception:
        return JSONResponse(_VAZIO)
    if resp.status_code == 200 and isinstance(resp.json(), dict):
        return JSONResponse(resp.json())
    return JSONResponse(_VAZIO)


@router.post("/notificacoes/lidas")
async def notificacoes_lidas(request: Request):
    """Marca TODAS como lidas. Mantida por compatibilidade; o sininho hoje le uma a uma."""
    token = token_da_requisicao(request)
    if not token:
        return JSONResponse({"ok": False})
    usuario = await usuario_logado(token)
    if not usuario:
        return JSONResponse({"ok": False})
    try:
        await chamar_api("POST", "/notificacoes/lidas", token=token)
    except Exception:
        pass
    return JSONResponse({"ok": True})


@router.post("/notificacoes/{notification_id}/lida")
async def notificacao_lida(notification_id: str, request: Request):
    """Proxy de leitura INDIVIDUAL (Lote 16.1): o clique no sininho marca uma a uma.
    Reporta falha de verdade — o JS nao finge que deu certo."""
    token = token_da_requisicao(request)
    if not token:
        return JSONResponse({"ok": False}, status_code=401)
    usuario = await usuario_logado(token)
    if not usuario:
        return JSONResponse({"ok": False}, status_code=401)
    try:
        resp = await chamar_api("POST", f"/notificacoes/{notification_id}/lida", token=token)
    except Exception:
        return JSONResponse({"ok": False}, status_code=502)
    if resp.status_code != 200:
        return JSONResponse({"ok": False}, status_code=resp.status_code)
    return JSONResponse({"ok": True})