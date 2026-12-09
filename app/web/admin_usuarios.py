from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from app.web.deps import chamar_api, detalhe_do_erro, templates, token_da_requisicao, usuario_logado

router = APIRouter(include_in_schema=False)

PAPEIS = ("ALUNO", "PROFESSOR", "ADMIN")

MSG_OK = {
    "set_role": "Papel alterado.",
    "reset_password": "Senha redefinida.",
    "activate": "Conta ativada.",
    "deactivate": "Conta desativada.",
    "regenerate_code": "Novo código de professor gerado.",
    "toggle_code": "Situação do código atualizada.",
}



@router.get("/admin/usuarios")
async def pagina_admin_usuarios(
    request: Request,
    ok: str = "",
    erro: str = "",
    busca: str = "",
    papel: str = "",
    status: str = "",
):
    token = token_da_requisicao(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    usuario = await usuario_logado(token)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    if usuario.get("role") != "ADMIN":
        return RedirectResponse("/painel", status_code=303)

    params: dict = {}
    if busca.strip():
        params["search"] = busca.strip()
    if papel in PAPEIS:
        params["role"] = papel
    if status in ("ACTIVE", "INACTIVE"):
        params["status"] = status

    falhou = False
    usuarios: list = []
    try:
        resp = await chamar_api("GET", "/admin/users", token=token, params=params)
    except Exception:
        falhou = True
    else:
        if resp.status_code == 200 and isinstance(resp.json(), list):
            usuarios = resp.json()
        else:
            falhou = True

    return templates.TemplateResponse(
        request, "usuarios.html",
        {"usuario": usuario, "usuarios": usuarios, "falhou": falhou, "papeis": PAPEIS,
         "ok": ok, "erro": erro, "busca": busca, "papel_f": papel, "status_f": status},
    )


@router.post("/admin/usuarios/{user_id}/acao")
async def acao_admin_usuarios(
    request: Request,
    user_id: str,
    acao: str = Form(""),
    novo_papel: str = Form(""),
    nova_senha: str = Form(""),
):
    token = token_da_requisicao(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    usuario = await usuario_logado(token)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    if usuario.get("role") != "ADMIN":
        return RedirectResponse("/painel", status_code=303)

    if acao == "set_role":
        if novo_papel not in PAPEIS:
            return RedirectResponse("/admin/usuarios?erro=" + quote("Papel inválido."), status_code=303)
        corpo = {"action": "set_role", "new_role": novo_papel}
    elif acao == "reset_password":
        if len(nova_senha) < 6:
            return RedirectResponse(
                "/admin/usuarios?erro=" + quote("A nova senha deve ter pelo menos 6 caracteres."),
                status_code=303,
            )
        corpo = {"action": "reset_password", "new_password": nova_senha}
    elif acao in ("activate", "deactivate", "regenerate_code", "toggle_code"):
        corpo = {"action": acao}
    else:
        return RedirectResponse("/admin/usuarios?erro=" + quote("Ação inválida."), status_code=303)

    try:
        resp = await chamar_api("PATCH", f"/admin/users/{user_id}", token=token, json=corpo)
    except Exception:
        return RedirectResponse(
            "/admin/usuarios?erro=" + quote("Servidor indisponível. Verifique o uvicorn na porta 8000."),
            status_code=303,
        )

    if resp.status_code == 200:
        return RedirectResponse(f"/admin/usuarios?ok={quote(MSG_OK.get(acao, 'Feito.'))}", status_code=303)
    return RedirectResponse(
        "/admin/usuarios?erro=" + quote(detalhe_do_erro(resp, "Não foi possível concluir a ação.")),
        status_code=303,
    )