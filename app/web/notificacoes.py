from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.web.deps import chamar_api, token_da_requisicao, usuario_logado

router = APIRouter(include_in_schema=False)


@router.get("/notificacoes/json")
async def notificacoes_json(request: Request):
    """Proxy com cookie para o sininho: GET /notificacoes da API pede Bearer.

    Correcao do bug "notificacoes somem": antes, qualquer tropico (uvicorn
    recarregando, /auth/me fora do ar) respondia 200 com {"unread": 0,
    "items": []} e o JS apagava painel e badge na hora. Agora falha e reportada
    como falha; o JS mantem o ultimo estado ate a proxima consulta.
    """
    token = token_da_requisicao(request)
    if not token:
        return JSONResponse({"error": "Não autenticado."}, status_code=401)
    try:
        usuario = await usuario_logado(token)
    except Exception:
        return JSONResponse({"error": "Servidor indisponível."}, status_code=503)
    if not usuario:
        return JSONResponse({"error": "Sessão expirada."}, status_code=401)
    try:
        resp = await chamar_api("GET", "/notificacoes", token=token)
    except Exception:
        return JSONResponse({"error": "Servidor indisponível."}, status_code=503)
    try:
        dados = resp.json()
    except Exception:
        dados = None
    if resp.status_code == 200 and isinstance(dados, dict) and "unread" in dados:
        return JSONResponse(dados)
    # A API respondeu, mas fora do esperado: erro de verdade, nunca "vazio".
    return JSONResponse({"error": "Resposta inesperada da API."}, status_code=502)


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