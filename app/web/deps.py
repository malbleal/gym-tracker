import os
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import httpx
from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

API_URL = os.getenv("WEB_API_URL", "http://127.0.0.1:8000").rstrip("/")
COOKIE_NAME = "gt_token"
COOKIE_MAX_AGE = int(os.getenv("WEB_COOKIE_MAX_AGE", "43200"))

BASE_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


async def chamar_api(metodo: str, caminho: str, token: Optional[str] = None, **kwargs) -> httpx.Response:
    """Chamada interna a propria API JSON: as regras verificadas dos modulos
    1-6 (RBAC, limites, assinatura) continuam com uma unica fonte de verdade."""
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    async with httpx.AsyncClient(base_url=API_URL, timeout=15.0) as cliente:
        return await cliente.request(metodo, caminho, headers=headers, **kwargs)


def token_da_requisicao(request: Request) -> Optional[str]:
    return request.cookies.get(COOKIE_NAME)


def ir_para_login_com_erro(mensagem: str) -> RedirectResponse:
    return RedirectResponse(f"/login?erro={quote(mensagem)}", status_code=303)


async def usuario_logado(token: str) -> Optional[dict]:
    """Valida o token no /auth/me e devolve o usuario, ou None se invalido."""
    resp = await chamar_api("GET", "/auth/me", token=token)
    if resp.status_code != 200:
        return None
    dados = resp.json()
    return dados if isinstance(dados, dict) else None


def detalhe_do_erro(resp: httpx.Response, padrao: str = "Não foi possível concluir a operação.") -> str:
    """Extrai a mensagem amigavel de um erro {detail: ...} ou {error: ...} da API."""
    try:
        dados = resp.json()
        if isinstance(dados, dict):
            return str(dados.get("detail") or dados.get("error") or padrao)
    except Exception:
        pass
    return padrao