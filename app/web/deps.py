import os
import time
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

# Lote 16.1 (desempenho): antes o chamar_api criava um httpx.AsyncClient novo
# a cada chamada interna — uma conexao TCP nova para o proprio servidor a cada
# requisicao. Com o sininho (30s) e o badge do chat (60s) rodando em todas as
# paginas, um carregamento chegava a ~6 conexoes. O cliente unico abaixo reusa
# conexao (keep-alive) e remove esse custo.
_cliente: Optional[httpx.AsyncClient] = None


def cliente_api() -> httpx.AsyncClient:
    """Devolve o cliente interno compartilhado, criando-o se preciso."""
    global _cliente
    if _cliente is None or _cliente.is_closed:
        _cliente = httpx.AsyncClient(
            base_url=API_URL,
            timeout=15.0,
            limits=httpx.Limits(max_keepalive_connections=20, keepalive_expiry=60.0),
        )
    return _cliente


async def fechar_cliente_api() -> None:
    """Encerra o cliente compartilhado (uso opcional, p/ shutdown limpo)."""
    global _cliente
    if _cliente is not None and not _cliente.is_closed:
        await _cliente.aclose()
    _cliente = None


async def chamar_api(metodo: str, caminho: str, token: Optional[str] = None, **kwargs) -> httpx.Response:
    """Chamada interna a propria API JSON: as regras verificadas dos modulos
    1-6 (RBAC, limites, assinatura) continuam com uma unica fonte de verdade."""
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return await cliente_api().request(metodo, caminho, headers=headers, **kwargs)


def token_da_requisicao(request: Request) -> Optional[str]:
    return request.cookies.get(COOKIE_NAME)


def ir_para_login_com_erro(mensagem: str) -> RedirectResponse:
    return RedirectResponse(f"/login?erro={quote(mensagem)}", status_code=303)


# Lote 16.1 (desempenho): todo proxy revalidava o token em /auth/me — incluindo
# os dois pollings que disparam em toda pagina. Cache curto por token evita
# repetir essa volta a cada tick; 45s nao esconde logout (o cookie sai da
# requisicao) e so deixa papel/nome ate 45s "antigos", o que e inofensivo na UI.
_AUTH_TTL_SEGUNDOS = 45.0
_auth_cache: dict = {}


async def usuario_logado(token: str) -> Optional[dict]:
    """Valida o token no /auth/me (com cache curto) e devolve o usuario, ou None.
    Lote 18: na mesma leitura descobrimos se ha Pro ativo (usuario["pro_ativo"]),
    consultando /assinatura — o plano efetivo ja vem avaliado pela API (vencimento
    lazy), entao a web nao duplica regra. ADMIN recebe pro_ativo=True sem consultar.
    Tudo e cacheado junto (45s): no maximo 1 chamada interna extra por token a cada
    45s, mesmo com o menu consultando pro_ativo em todas as paginas."""
    agora = time.monotonic()
    valido_ate, dados = _auth_cache.get(token, (0.0, None))
    if dados is not None and agora < valido_ate:
        return dados
    resp = await chamar_api("GET", "/auth/me", token=token)
    if resp.status_code != 200:
        _auth_cache.pop(token, None)
        return None
    dados = resp.json()
    if not isinstance(dados, dict):
        return None
    if dados.get("role") in ("ADMIN", "PROFESSOR"):
        # Lote 15a: professores (Parceria e Pro) têm os recursos Pro — "quase tudo
        # que o ADMIN tem", menos a área de Usuários e os exercícios de outros
        # professores. ADMIN continua hardcode True.
        dados["pro_ativo"] = True
    else:
        dados["pro_ativo"] = False
        try:
            resp_sub = await chamar_api("GET", "/assinatura", token=token)
            if resp_sub.status_code == 200 and isinstance(resp_sub.json(), dict):
                dados["pro_ativo"] = resp_sub.json().get("plan") == "PRO"
        except Exception:
            pass  # sem resposta da API de assinatura: trata como Free
    if len(_auth_cache) > 500:  # trava de tamanho; recomeca a tabela
        _auth_cache.clear()
    _auth_cache[token] = (agora + _AUTH_TTL_SEGUNDOS, dados)
    return dados


def detalhe_do_erro(resp: httpx.Response, padrao: str = "Não foi possível concluir a operação.") -> str:
    """Extrai a mensagem amigavel de um erro {detail: ...} ou {error: ...} da API."""
    try:
        dados = resp.json()
        if isinstance(dados, dict):
            return str(dados.get("detail") or dados.get("error") or padrao)
    except Exception:
        pass
    return padrao