from datetime import datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.web.deps import chamar_api, detalhe_do_erro, templates, token_da_requisicao, usuario_logado
from app.web.historico import _monta_historico

router = APIRouter(include_in_schema=False)

# Os horarios sao gravados em UTC (sem timezone); exibimos em UTC-3 (Brasil).
FUSO = timedelta(hours=-3)


async def _guarda(request: Request):
    """Devolve (token, usuario) ou (None, None) se a sessao for invalida."""
    token = token_da_requisicao(request)
    if not token:
        return None, None
    usuario = await usuario_logado(token)
    if not usuario:
        return None, None
    return token, usuario


def _e_staff(usuario: dict) -> bool:
    """A pagina e para quem tem alunos vinculados: PROFESSOR e ADMIN."""
    return usuario.get("role") in ("PROFESSOR", "ADMIN")


def _data_br(iso: str) -> str:
    if not iso:
        return "—"
    try:
        return (datetime.fromisoformat(iso) + FUSO).strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return "—"


def _voltar(ok: str = "", erro: str = "") -> RedirectResponse:
    params = []
    if ok:
        params.append("ok=" + quote(ok))
    if erro:
        params.append("erro=" + quote(erro))
    return RedirectResponse("/meus-alunos" + ("?" + "&".join(params) if params else ""), status_code=303)


@router.get("/meus-alunos", response_class=HTMLResponse)
async def pagina_meus_alunos(request: Request, ok: str = "", erro: str = ""):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    if not _e_staff(usuario):
        return RedirectResponse("/painel", status_code=303)

    falhou = False
    alunos: list = []
    try:
        resp = await chamar_api("GET", "/alunos", token=token)
    except Exception:
        falhou = True
    else:
        if resp.status_code == 200 and isinstance(resp.json(), list):
            alunos = resp.json()
        else:
            falhou = True

    for a in alunos:
        if not isinstance(a, dict):
            continue
        sub = a.get("subscription") or {}
        a["plano_fmt"] = sub.get("plan") or "—"
        a["criado_fmt"] = _data_br(a.get("createdAt") or "")
        a["fichas"] = ((a.get("_count") or {}).get("plansAsStudent")) or 0

    return templates.TemplateResponse(
        request, "alunos.html",
        {"usuario": usuario, "alunos": alunos, "ok": ok, "erro": erro, "falhou": falhou},
    )


@router.get("/meus-alunos/{id_aluno}", response_class=HTMLResponse)
async def pagina_aluno_detalhe(request: Request, id_aluno: str):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    if not _e_staff(usuario):
        return RedirectResponse("/painel", status_code=303)

    # Aluno + fichas dele. A API ja valida o vinculo: professor so acessa
    # alunos ligados a ele; ADMIN acessa qualquer aluno.
    try:
        resp = await chamar_api("GET", f"/alunos/{id_aluno}", token=token)
    except Exception:
        return _voltar(erro="Servidor indisponível. Verifique o uvicorn na porta 8000.")
    if resp.status_code == 404:
        return _voltar(erro="Aluno não encontrado.")
    if resp.status_code == 403:
        return _voltar(erro="Aluno não vinculado a você.")
    if resp.status_code != 200:
        return _voltar(erro=detalhe_do_erro(resp, "Não foi possível carregar o aluno."))

    dados = resp.json()
    aluno = dados.get("student") or {}
    if not aluno:
        return _voltar(erro="Aluno não encontrado.")

    fichas = dados.get("plans") or []
    for p in fichas:
        exercicios = [pe.get("exercise") or {} for pe in (p.get("exercises") or [])]
        nomes = [e.get("name", "") for e in exercicios if e.get("name")]
        p["qtd"] = len(nomes)
        p["primeiros"] = nomes[:4]
        p["extras"] = max(0, len(nomes) - 4)
        p["sessoes"] = ((p.get("_count") or {}).get("sessions")) or 0

    # Historico do aluno: mesma montagem do /historico do proprio aluno.
    falhou_historico = False
    sessoes_raw: list = []
    try:
        resp2 = await chamar_api("GET", "/sessions", token=token, params={"student_id": id_aluno})
    except Exception:
        falhou_historico = True
    else:
        if resp2.status_code == 200 and isinstance(resp2.json(), list):
            sessoes_raw = resp2.json()
        else:
            falhou_historico = True

    sessoes, exercicios_hist, totais = _monta_historico(sessoes_raw)

    sub = aluno.get("subscription") or {}
    aluno["plano_fmt"] = sub.get("plan") or "—"

    return templates.TemplateResponse(
        request, "aluno_detalhe.html",
        {"usuario": usuario, "aluno": aluno, "fichas": fichas,
         "sessoes": sessoes, "exercicios": exercicios_hist,
         "falhou_historico": falhou_historico},
    )