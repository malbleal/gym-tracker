from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.web.deps import chamar_api, detalhe_do_erro, templates, token_da_requisicao, usuario_logado

router = APIRouter(include_in_schema=False)


@router.get("/solicitacoes", response_class=HTMLResponse)
async def pagina_solicitacoes(request: Request, ok: str = "", erro: str = ""):
    token = token_da_requisicao(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    usuario = await usuario_logado(token)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    if usuario.get("role") != "PROFESSOR":
        return RedirectResponse("/painel", status_code=303)

    falhou = False
    pedidos: list = []
    try:
        resp = await chamar_api("GET", "/vinculos/solicitacoes", token=token)
    except Exception:
        falhou = True
    else:
        if resp.status_code == 200 and isinstance(resp.json(), list):
            pedidos = resp.json()
        else:
            falhou = True

    for p in pedidos:
        if not isinstance(p, dict):
            continue
        p["criado_fmt"] = (p.get("createdAt") or "")[:10] or "—"
        atual = p.get("currentTeacher")
        p["atual_fmt"] = ("Prof. " + atual) if atual else "Administrador da academia"

    return templates.TemplateResponse(
        request, "solicitacoes.html",
        {"usuario": usuario, "pedidos": pedidos, "falhou": falhou, "ok": ok, "erro": erro},
    )


@router.post("/solicitacoes/{id_pedido}/acao")
async def acao_solicitacao(request: Request, id_pedido: str, acao: str = Form("")):
    token = token_da_requisicao(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    usuario = await usuario_logado(token)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    if usuario.get("role") != "PROFESSOR":
        return RedirectResponse("/painel", status_code=303)

    if acao not in ("aceitar", "recusar"):
        return RedirectResponse("/solicitacoes?erro=" + quote("Ação inválida."), status_code=303)

    try:
        resp = await chamar_api(
            "POST", f"/vinculos/solicitacoes/{id_pedido}", token=token,
            json={"decision": "accept" if acao == "aceitar" else "reject"},
        )
    except Exception:
        return RedirectResponse(
            "/solicitacoes?erro=" + quote("Servidor indisponível. Verifique o uvicorn na porta 8000."),
            status_code=303,
        )

    if resp.status_code == 200:
        if acao == "aceitar":
            return RedirectResponse(
                "/solicitacoes?ok=" + quote("Vínculo aprovado! O aluno já aparece em Meus Alunos."),
                status_code=303,
            )
        return RedirectResponse(
            "/solicitacoes?ok=" + quote("Pedido recusado. O aluno foi avisado."),
            status_code=303,
        )
    return RedirectResponse(
        "/solicitacoes?erro=" + quote(detalhe_do_erro(resp, "Não foi possível responder a solicitação.")),
        status_code=303,
    )