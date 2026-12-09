import httpx
from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.web.deps import (
    BASE_DIR,  # reexportado: o gancho em app/main.py importa BASE_DIR daqui
    COOKIE_MAX_AGE,
    COOKIE_NAME,
    chamar_api,
    detalhe_do_erro,
    ir_para_login_com_erro,
    templates,
    token_da_requisicao,
    usuario_logado,
)

router = APIRouter(include_in_schema=False)


@router.get("/", response_class=HTMLResponse)
async def raiz(request: Request):
    if token_da_requisicao(request):
        return RedirectResponse("/painel", status_code=303)
    return RedirectResponse("/login", status_code=303)


@router.get("/login", response_class=HTMLResponse)
async def pagina_login(request: Request, erro: str = "", criado: str = ""):
    if token_da_requisicao(request):
        return RedirectResponse("/painel", status_code=303)
    return templates.TemplateResponse(request, "login.html", {"erro": erro, "criado": criado})


@router.post("/login")
async def fazer_login(request: Request, email: str = Form(""), password: str = Form("")):
    identificador = email.lower().strip()
    if not identificador or not password:
        return ir_para_login_com_erro("Informe e-mail e senha.")
    try:
        resp = await chamar_api("POST", "/auth/login", json={"email": identificador, "password": password})
    except httpx.HTTPError:
        return ir_para_login_com_erro("Servidor de autenticação indisponível. Verifique o uvicorn na porta 8000.")
    if resp.status_code != 200:
        return ir_para_login_com_erro(detalhe_do_erro(resp, "Credenciais inválidas."))
    token = resp.json().get("access_token")
    if not token:
        return ir_para_login_com_erro("Resposta inesperada do servidor de autenticação.")
    resposta = RedirectResponse("/painel", status_code=303)
    resposta.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax", max_age=COOKIE_MAX_AGE)
    return resposta


@router.get("/logout")
async def logout():
    resposta = RedirectResponse("/login", status_code=303)
    resposta.delete_cookie(COOKIE_NAME)
    return resposta


@router.get("/cadastro", response_class=HTMLResponse)
async def pagina_cadastro(request: Request, erro: str = ""):
    if token_da_requisicao(request):
        return RedirectResponse("/painel", status_code=303)
    return templates.TemplateResponse(request, "cadastro.html", {"erro": erro, "valores": {}})


def _cadastro_com_erro(request: Request, mensagem: str, valores: dict):
    return templates.TemplateResponse(request, "cadastro.html", {"erro": mensagem, "valores": valores})


@router.post("/cadastro")
async def fazer_cadastro(
    request: Request,
    fullName: str = Form(""),
    email: str = Form(""),
    cpf: str = Form(""),
    phone: str = Form(""),
    password: str = Form(""),
    password2: str = Form(""),
):
    valores = {
        "fullName": fullName.strip(),
        "email": email.strip().lower(),
        "cpf": cpf.strip(),
        "phone": phone.strip(),
    }
    if not all(valores.values()) or not password:
        return _cadastro_com_erro(request, "Preencha todos os campos.", valores)
    if password != password2:
        return _cadastro_com_erro(request, "As senhas não conferem.", valores)
    try:
        resp = await chamar_api("POST", "/auth/signup", json={**valores, "password": password})
    except httpx.HTTPError:
        return _cadastro_com_erro(request, "Servidor indisponível. Verifique o uvicorn na porta 8000.", valores)
    if resp.status_code not in (200, 201):
        return _cadastro_com_erro(request, detalhe_do_erro(resp, "Não foi possível criar a conta."), valores)
    return RedirectResponse("/login?criado=1", status_code=303)


@router.get("/painel", response_class=HTMLResponse)
async def pagina_painel(request: Request):
    token = token_da_requisicao(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    usuario = await usuario_logado(token)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)

    assinatura: dict = {}
    resp = await chamar_api("GET", "/assinatura", token=token)
    if resp.status_code == 200 and isinstance(resp.json(), dict):
        assinatura = resp.json()

    fichas: list = []
    erro_fichas = False
    resp = await chamar_api("GET", "/plans", token=token)
    if resp.status_code == 200:
        dados = resp.json()
        if isinstance(dados, dict):
            dados = dados.get("items") or dados.get("plans") or []
        if isinstance(dados, list):
            fichas = dados
    else:
        erro_fichas = True

    return templates.TemplateResponse(
        request,
        "painel.html",
        {"usuario": usuario, "assinatura": assinatura, "fichas": fichas, "erro_fichas": erro_fichas},
    )


# Registro das paginas adicionais (mantenha no fim do arquivo).
from app.web.exercicios import router as exercicios_router  # noqa: E402
from app.web.historico import router as historico_router  # noqa: E402
from app.web.treinos import router as treinos_router  # noqa: E402

router.include_router(exercicios_router)
router.include_router(historico_router)
router.include_router(treinos_router)