import json
from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse

from app.web.deps import chamar_api, detalhe_do_erro, templates, token_da_requisicao, usuario_logado

router = APIRouter(include_in_schema=False)


async def _guarda(request: Request):
    """Devolve (token, usuario) ou (None, None) se a sessao for invalida."""
    token = token_da_requisicao(request)
    if not token:
        return None, None
    usuario = await usuario_logado(token)
    if not usuario:
        return None, None
    return token, usuario


def _voltar(ok: str = "", erro: str = "") -> RedirectResponse:
    params = []
    if ok:
        params.append("ok=" + quote(ok))
    if erro:
        params.append("erro=" + quote(erro))
    url = "/treinos" + ("?" + "&".join(params) if params else "")
    return RedirectResponse(url, status_code=303)


def _exercicios_da_ficha(plan: dict) -> list:
    saida = []
    for pe in plan.get("exercises") or []:
        ex = pe.get("exercise") or {}
        saida.append({
            "nome": ex.get("name", ""),
            "grupo": ex.get("muscleGroup", ""),
            "series": pe.get("sets", 3),
            "reps": pe.get("reps", 12),
            "carga": pe.get("weight", 0),
        })
    return saida


@router.get("/treinos")
async def pagina_treinos(request: Request, ok: str = "", erro: str = ""):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)

    role = usuario.get("role", "")
    fichas: list = []
    falhou = False
    try:
        resp = await chamar_api("GET", "/plans", token=token)
    except Exception:
        falhou = True
    else:
        if resp.status_code == 200:
            dados = resp.json()
            if isinstance(dados, dict):
                dados = dados.get("items") or []
            if isinstance(dados, list):
                for p in dados:
                    if not isinstance(p, dict):
                        continue
                    exercicios = p.get("exercises") or []
                    nomes = [(pe.get("exercise") or {}).get("name", "") for pe in exercicios]
                    fichas.append({
                        "id": p.get("id", ""),
                        "nome": p.get("name", ""),
                        "qtd": len(exercicios),
                        "primeiros": [n for n in nomes[:4] if n],
                        "extras": max(0, len(nomes) - 4),
                        "sessoes": ((p.get("_count") or {}).get("sessions")) or 0,
                        "pode_excluir": (
                            p.get("studentId") == usuario.get("id")
                            or p.get("createdById") == usuario.get("id")
                            or role == "ADMIN"
                        ),
                    })
            else:
                falhou = True
        else:
            falhou = True

    return templates.TemplateResponse(
        request, "treinos.html",
        {"usuario": usuario, "fichas": fichas, "ok": ok, "erro": erro, "falhou": falhou},
    )


@router.get("/treinos/{id_ficha}")
async def pagina_ficha(request: Request, id_ficha: str):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)

    try:
        resp = await chamar_api("GET", f"/plans/{id_ficha}", token=token)
    except Exception:
        return _voltar(erro="Servidor indisponível. Verifique o uvicorn na porta 8000.")
    if resp.status_code != 200:
        return _voltar(erro="Ficha não encontrada.")
    plan = resp.json()
    if not isinstance(plan, dict):
        return _voltar(erro="Ficha não encontrada.")

    e_dono = plan.get("studentId") == usuario.get("id")
    return templates.TemplateResponse(
        request, "treino_detalhe.html",
        {
            "usuario": usuario, "plan": plan, "e_dono": e_dono,
            "exercicios": _exercicios_da_ficha(plan),
        },
    )


@router.get("/treinos/{id_ficha}/executar")
async def pagina_executar(request: Request, id_ficha: str, descanso: str = "60"):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)

    try:
        resp = await chamar_api("GET", f"/plans/{id_ficha}", token=token)
    except Exception:
        return _voltar(erro="Servidor indisponível. Verifique o uvicorn na porta 8000.")
    if resp.status_code != 200:
        return _voltar(erro="Ficha não encontrada.")
    plan = resp.json()
    if plan.get("studentId") != usuario.get("id"):
        return _voltar(erro="Apenas o aluno dono da ficha pode iniciar o treino.")

    exercicios = _exercicios_da_ficha(plan)
    if not exercicios:
        return _voltar(erro="Esta ficha não tem exercícios.")

    try:
        segundos = int(descanso)
    except (TypeError, ValueError):
        segundos = 60
    if segundos not in (60, 90, 120):
        segundos = 60

    dados = {"nome": plan.get("name", ""), "descanso": segundos, "exercicios": exercicios}
    return templates.TemplateResponse(
        request, "treino_executar.html",
        {"usuario": usuario, "id_ficha": id_ficha, "dados": dados},
    )


@router.post("/treinos/{id_ficha}/finalizar")
async def finalizar_treino(request: Request, id_ficha: str, cargas: str = Form("[]"), duracao: str = Form("")):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)

    try:
        resp = await chamar_api("GET", f"/plans/{id_ficha}", token=token)
    except Exception:
        return _voltar(erro="Servidor indisponível. Verifique o uvicorn na porta 8000.")
    if resp.status_code != 200:
        return _voltar(erro="Ficha não encontrada.")
    plan = resp.json()
    if plan.get("studentId") != usuario.get("id"):
        return _voltar(erro="Apenas o aluno dono da ficha pode registrar o treino.")

    try:
        registros = json.loads(cargas or "[]")
    except (TypeError, ValueError):
        registros = []
    if not isinstance(registros, list):
        registros = []

    series = []
    for r in registros:
        if not isinstance(r, dict):
            continue
        try:
            numero = int(r.get("setNumber") or 1)
            reps = int(r.get("reps") or 0)
            peso = float(r.get("weight") or 0)
        except (TypeError, ValueError):
            continue
        series.append({
            "setNumber": max(1, numero),
            "reps": max(0, reps),
            "weight": max(0.0, peso),
            "completed": True,
            "exerciseName": str(r.get("exerciseName") or ""),
            "muscleGroup": str(r.get("muscleGroup") or ""),
        })
    if not series:
        return _voltar(erro="Nenhuma série registrada para salvar.")

    try:
        duracao_min = int(duracao)
    except (TypeError, ValueError):
        duracao_min = 0

    corpo = {"planId": id_ficha, "sets": series}
    if duracao_min > 0:
        corpo["durationMin"] = duracao_min

    try:
        resp = await chamar_api("POST", "/sessions", token=token, json=corpo)
    except Exception:
        return _voltar(erro="Servidor indisponível. Verifique o uvicorn na porta 8000.")
    if resp.status_code in (200, 201):
        return _voltar(ok=f"Treino salvo no histórico: {len(series)} série(s) registrada(s).")
    return _voltar(erro=detalhe_do_erro(resp, "Não foi possível salvar o treino no histórico."))


@router.post("/treinos/{id_ficha}/excluir")
async def excluir_ficha(request: Request, id_ficha: str):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)

    try:
        resp = await chamar_api("DELETE", f"/plans/{id_ficha}", token=token)
    except Exception:
        return _voltar(erro="Servidor indisponível. Verifique o uvicorn na porta 8000.")
    if resp.status_code == 200:
        return _voltar(ok="Ficha excluída.")
    return _voltar(erro=detalhe_do_erro(resp, "Não foi possível excluir a ficha."))