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


def _valor(lista, i: int, padrao, tipo):
    """Converte lista[i] para `tipo` com fallback seguro."""
    try:
        return tipo(lista[i])
    except (TypeError, ValueError, IndexError):
        return padrao


def _pode_gerenciar(plan: dict, usuario: dict) -> bool:
    """Mesma regra da API: dono da ficha, quem criou, ou ADMIN."""
    return (
        plan.get("studentId") == usuario.get("id")
        or plan.get("createdById") == usuario.get("id")
        or usuario.get("role") == "ADMIN"
    )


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


async def _lista_exercicios(token: str, incluir_arquivados: bool = True) -> list:
    """Exercicios visiveis ao usuario, para o seletor da ficha."""
    caminho = "/exercises" + ("?includeArchived=true" if incluir_arquivados else "")
    try:
        resp = await chamar_api("GET", caminho, token=token)
    except Exception:
        return []
    if resp.status_code != 200:
        return []
    dados = resp.json()
    if isinstance(dados, dict):
        dados = dados.get("items") or []
    saida = []
    for e in dados if isinstance(dados, list) else []:
        saida.append({
            "id": e.get("id", ""),
            "nome": e.get("name", ""),
            "grupo": e.get("muscleGroup", ""),
            "arquivado": bool(e.get("archived")),
        })
    return saida


async def _lista_alunos(token: str) -> list:
    """Alunos vinculados ao professor/ADMIN logado, para o campo 'Para quem'."""
    try:
        resp = await chamar_api("GET", "/alunos", token=token)
    except Exception:
        return []
    if resp.status_code != 200:
        return []
    dados = resp.json()
    if isinstance(dados, dict):
        dados = dados.get("items") or []
    saida = []
    for a in dados if isinstance(dados, list) else []:
        saida.append({"id": a.get("id", ""), "nome": a.get("name", ""), "email": a.get("email", "")})
    return saida


def _itens_do_formulario(form) -> list:
    """Le as linhas do seletor: ex_id/ex_sets/ex_reps/ex_weight chegam na mesma ordem."""
    ids = form.getlist("ex_id")
    sets_l = form.getlist("ex_sets")
    reps_l = form.getlist("ex_reps")
    pesos_l = form.getlist("ex_weight")
    itens = []
    for i, bruto in enumerate(ids):
        eid = str(bruto or "").strip()
        if not eid:
            continue
        itens.append({
            "exerciseId": eid,
            "sets": max(1, _valor(sets_l, i, 3, int)),
            "reps": max(0, _valor(reps_l, i, 12, int)),
            "weight": max(0.0, _valor(pesos_l, i, 0.0, float)),
            "restSeconds": None,
        })
    return itens


async def _render_forma_ficha(request, token, usuario, modo, plan=None, valores=None, erro=""):
    """Monta o formulario (nova/editar); com erro, reenvia os valores digitados."""
    exercicios = await _lista_exercicios(token)
    if modo == "nova":
        exercicios = [e for e in exercicios if not e["arquivado"]]
    alunos = []
    if usuario.get("role") != "ALUNO":
        alunos = await _lista_alunos(token)
    valores = valores or {}
    if valores.get("itens") is not None:
        itens = valores["itens"]
    elif plan:
        itens = [
            {
                "exerciseId": (pe.get("exerciseId") or ""),
                "sets": pe.get("sets", 3),
                "reps": pe.get("reps", 12),
                "weight": pe.get("weight", 0),
            }
            for pe in (plan.get("exercises") or [])
        ]
    else:
        itens = []
    return templates.TemplateResponse(
        request, "ficha_form.html",
        {
            "usuario": usuario,
            "modo": modo,
            "erro": erro,
            "exercicios": exercicios,
            "alunos": alunos,
            "itens_ficha": itens,
            "nome": valores.get("nome", plan.get("name", "") if plan else ""),
            "notas": valores.get("notas", (plan.get("notes") or "") if plan else ""),
            "aluno_id": valores.get("aluno_id", plan.get("studentId", "") if plan else ""),
            "id_ficha": plan.get("id", "") if plan else "",
        },
    )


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
                        "pode_gerenciar": (
                            p.get("studentId") == usuario.get("id")
                            or p.get("createdById") == usuario.get("id")
                            or role == "ADMIN"
                        ),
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
    alunos: list = []
    if role != "ALUNO":
        alunos = await _lista_alunos(token)
    return templates.TemplateResponse(
        request, "treinos.html",
        {"usuario": usuario, "fichas": fichas, "alunos": alunos, "ok": ok, "erro": erro, "falhou": falhou},
    )


@router.get("/treinos/nova")
async def pagina_nova_ficha(request: Request):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    return await _render_forma_ficha(request, token, usuario, modo="nova")


@router.post("/treinos/nova")
async def salvar_nova_ficha(request: Request):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    form = await request.form()
    nome = str(form.get("nome") or "").strip()
    notas = str(form.get("notas") or "").strip()
    aluno_id = str(form.get("aluno") or "").strip()
    itens = _itens_do_formulario(form)

    if not nome:
        erro = "Dê um nome para a ficha."
    elif not itens:
        erro = "Adicione pelo menos um exercício à ficha."
    else:
        erro = ""

    if not erro:
        corpo = {"name": nome, "notes": notas or None, "exercises": itens}
        if aluno_id and aluno_id != usuario.get("id"):
            corpo["studentId"] = aluno_id
        try:
            resp = await chamar_api("POST", "/plans", token=token, json=corpo)
        except Exception:
            erro = "Servidor indisponível. Verifique o uvicorn na porta 8000."
        else:
            if resp.status_code == 201:
                return _voltar(ok=f"Ficha '{nome}' criada.")
            erro = detalhe_do_erro(resp, "Não foi possível criar a ficha.")

    return await _render_forma_ficha(
        request, token, usuario, modo="nova", erro=erro,
        valores={"nome": nome, "notas": notas, "aluno_id": aluno_id, "itens": itens},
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


@router.get("/treinos/{id_ficha}/editar")
async def pagina_editar_ficha(request: Request, id_ficha: str):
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
    if not isinstance(plan, dict) or not _pode_gerenciar(plan, usuario):
        return _voltar(erro="Você não pode editar esta ficha.")
    return await _render_forma_ficha(request, token, usuario, modo="editar", plan=plan)


@router.post("/treinos/{id_ficha}/editar")
async def salvar_edicao_ficha(request: Request, id_ficha: str):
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
    if not isinstance(plan, dict) or not _pode_gerenciar(plan, usuario):
        return _voltar(erro="Você não pode editar esta ficha.")

    form = await request.form()
    nome = str(form.get("nome") or "").strip()
    notas = str(form.get("notas") or "").strip()
    itens = _itens_do_formulario(form)

    if not nome:
        erro = "Dê um nome para a ficha."
    elif not itens:
        erro = "A ficha precisa de pelo menos um exercício."
    else:
        erro = ""

    if not erro:
        corpo = {"name": nome, "notes": notas or None, "exercises": itens}
        try:
            resp = await chamar_api("PUT", f"/plans/{id_ficha}", token=token, json=corpo)
        except Exception:
            erro = "Servidor indisponível. Verifique o uvicorn na porta 8000."
        else:
            if resp.status_code == 200:
                return _voltar(ok=f"Ficha '{nome}' atualizada.")
            erro = detalhe_do_erro(resp, "Não foi possível salvar a ficha.")

    return await _render_forma_ficha(
        request, token, usuario, modo="editar", plan=plan, erro=erro,
        valores={"nome": nome, "notas": notas, "itens": itens},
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

    # Sem GET /plans/{id} antes de gravar: a API já valida no POST /sessions
    # que a ficha existe e pertence ao proprio aluno. Uma chamada a menos
    # deixa o salvamento sensivelmente mais rapido.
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
    if resp.status_code == 404:
        return _voltar(erro="Ficha não encontrada ou você não é o dono dela.")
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


@router.post("/treinos/{id_ficha}/clonar")
async def clonar_ficha(request: Request, id_ficha: str):
    """Replica a ficha (nome, notas e exercicios) para si mesmo ou para um aluno. (Lote 15b)"""
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    form = await request.form()
    nome = str(form.get("nome") or "").strip()
    aluno_id = str(form.get("aluno") or "").strip()

    corpo: dict = {}
    if nome:
        corpo["nome"] = nome
    if aluno_id and aluno_id != usuario.get("id"):
        corpo["studentId"] = aluno_id
    try:
        resp = await chamar_api("POST", f"/plans/{id_ficha}/clonar", token=token, json=corpo)
    except Exception:
        return _voltar(erro="Servidor indisponível. Verifique o uvicorn na porta 8000.")
    if resp.status_code == 201:
        try:
            dados = resp.json()
        except Exception:
            dados = {}
        nome_novo = (dados or {}).get("name") or nome or "cópia"
        return _voltar(ok=f"Ficha '{nome_novo}' criada a partir da cópia.")
    return _voltar(erro=detalhe_do_erro(resp, "Não foi possível clonar a ficha."))