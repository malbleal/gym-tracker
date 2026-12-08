from typing import Optional
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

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


def _negar_gerente(usuario: dict) -> Optional[RedirectResponse]:
    """Apenas PROFESSOR e ADMIN gerenciam exercicios (regra do modulo 3)."""
    if usuario.get("role") not in ("PROFESSOR", "ADMIN"):
        return _voltar(erro="Apenas professores podem gerenciar exercícios.")
    return None


def _e_dono(usuario: dict, exercicio: dict) -> bool:
    """ADMIN gerencia os globais (ownerId null); PROFESSOR gerencia os proprios."""
    role = usuario.get("role", "")
    if role == "ADMIN":
        return exercicio.get("ownerId") is None
    if role == "PROFESSOR":
        return exercicio.get("ownerId") == usuario.get("id")
    return False


def _voltar(ok: str = "", erro: str = "", arquivados: bool = False, aba: str = "") -> RedirectResponse:
    params = []
    if ok:
        params.append("ok=" + quote(ok))
    if erro:
        params.append("erro=" + quote(erro))
    if arquivados:
        params.append("arquivados=1")
    if aba == "meus":
        params.append("aba=meus")
    url = "/exercicios" + ("?" + "&".join(params) if params else "")
    return RedirectResponse(url, status_code=303)


async def _grupos_existentes(token: str) -> list:
    resp = await chamar_api("GET", "/exercises", token=token)
    if resp.status_code != 200 or not isinstance(resp.json(), list):
        return []
    return sorted({e.get("muscleGroup", "") for e in resp.json() if e.get("muscleGroup")})


@router.get("/exercicios", response_class=HTMLResponse)
async def pagina_exercicios(
    request: Request,
    busca: str = "",
    grupo: str = "Todos",
    arquivados: str = "",
    aba: str = "",
    ok: str = "",
    erro: str = "",
):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)

    role = usuario.get("role", "")
    pode_criar = role in ("PROFESSOR", "ADMIN")
    if aba == "meus" and role != "PROFESSOR":
        aba = ""  # a aba "Meus exercicios" existe apenas para o professor

    # Uma unica chamada: o filtro de grupo e aplicado aqui para que os chips
    # fiquem estaveis enquanto o usuario navega entre os grupos.
    params = {}
    if busca.strip():
        params["search"] = busca.strip()
    if arquivados == "1":
        params["includeArchived"] = "1"

    exercicios: list = []
    falhou = False
    try:
        resp = await chamar_api("GET", "/exercises", token=token, params=params)
    except Exception:
        falhou = True
    else:
        if resp.status_code == 200:
            dados = resp.json()
            if isinstance(dados, dict):
                dados = dados.get("items") or []
            if isinstance(dados, list):
                exercicios = dados
            else:
                falhou = True
        else:
            falhou = True

    # Aba "Meus exercicios": apenas o que o proprio professor criou.
    if aba == "meus":
        exercicios = [e for e in exercicios if e.get("ownerId") == usuario.get("id")]

    grupos = sorted({e.get("muscleGroup", "") for e in exercicios if e.get("muscleGroup")})
    if grupo and grupo != "Todos":
        exercicios = [e for e in exercicios if e.get("muscleGroup") == grupo]

    for e in exercicios:
        e["_dono"] = _e_dono(usuario, e)

    def _url(g: str, arq: Optional[str] = None, nova_aba: Optional[str] = None) -> str:
        p = {}
        if busca.strip():
            p["busca"] = busca.strip()
        if g and g != "Todos":
            p["grupo"] = g
        arq_final = arquivados if arq is None else arq
        if arq_final == "1":
            p["arquivados"] = "1"
        aba_final = aba if nova_aba is None else nova_aba
        if aba_final:
            p["aba"] = aba_final
        return "/exercicios" + ("?" + urlencode(p) if p else "")

    chips = [{"nome": "Todos", "ativo": grupo == "Todos", "href": _url("Todos")}]
    chips += [{"nome": g, "ativo": grupo == g, "href": _url(g)} for g in grupos]

    href_biblioteca = _url("Todos", nova_aba="")
    href_meus = _url("Todos", nova_aba="meus")
    href_arquivados = _url(grupo, arq=("0" if arquivados == "1" else "1"))

    return templates.TemplateResponse(
        request,
        "exercicios.html",
        {
            "usuario": usuario, "role": role, "pode_criar": pode_criar,
            "exercicios": exercicios, "chips": chips, "href_arquivados": href_arquivados,
            "busca": busca, "grupo_atual": grupo, "arquivados": arquivados, "aba": aba,
            "href_biblioteca": href_biblioteca, "href_meus": href_meus,
            "ok": ok, "erro": erro, "falhou": falhou,
        },
    )


@router.get("/exercicios/novo", response_class=HTMLResponse)
async def pagina_novo_exercicio(request: Request, aba: str = ""):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    negado = _negar_gerente(usuario)
    if negado:
        return negado
    grupos = await _grupos_existentes(token)
    return templates.TemplateResponse(
        request, "exercicio_form.html",
        {"modo": "novo", "exercicio": {}, "erro": "", "grupos_sugeridos": grupos, "aba": aba},
    )


@router.post("/exercicios/novo")
async def criar_exercicio(
    request: Request,
    name: str = Form(""),
    muscleGroup: str = Form(""),
    description: str = Form(""),
    videoUrl: str = Form(""),
    aba: str = Form(""),
):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    negado = _negar_gerente(usuario)
    if negado:
        return negado

    valores = {"name": name.strip(), "muscleGroup": muscleGroup.strip(),
               "description": description.strip(), "videoUrl": videoUrl.strip()}

    async def re_render(mensagem: str):
        grupos = await _grupos_existentes(token)
        return templates.TemplateResponse(
            request, "exercicio_form.html",
            {"modo": "novo", "exercicio": valores, "erro": mensagem, "grupos_sugeridos": grupos, "aba": aba},
        )

    if not valores["name"] or not valores["muscleGroup"]:
        return await re_render("Informe nome e grupo muscular.")

    corpo = {"name": valores["name"], "muscleGroup": valores["muscleGroup"]}
    if valores["description"]:
        corpo["description"] = valores["description"]
    if valores["videoUrl"]:
        corpo["videoUrl"] = valores["videoUrl"]

    try:
        resp = await chamar_api("POST", "/exercises", token=token, json=corpo)
    except Exception:
        return await re_render("Servidor indisponível. Verifique o uvicorn na porta 8000.")
    if resp.status_code in (200, 201):
        return _voltar(ok="Exercício criado.", aba=aba)
    return await re_render(detalhe_do_erro(resp, "Não foi possível criar o exercício."))


@router.get("/exercicios/{id_exercicio}/editar", response_class=HTMLResponse)
async def pagina_editar_exercicio(request: Request, id_exercicio: str, aba: str = ""):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    negado = _negar_gerente(usuario)
    if negado:
        return negado

    exercicio = None
    resp = await chamar_api("GET", "/exercises", token=token, params={"includeArchived": "1"})
    if resp.status_code == 200 and isinstance(resp.json(), list):
        exercicio = next((e for e in resp.json() if e.get("id") == id_exercicio), None)
    if exercicio is None:
        return _voltar(erro="Exercício não encontrado.", aba=aba)
    if not _e_dono(usuario, exercicio):
        return _voltar(erro="Você só pode editar seus próprios exercícios.", aba=aba)

    grupos = sorted({e.get("muscleGroup", "") for e in resp.json() if e.get("muscleGroup")})
    return templates.TemplateResponse(
        request, "exercicio_form.html",
        {"modo": "editar", "exercicio": exercicio, "erro": "", "grupos_sugeridos": grupos, "aba": aba},
    )


@router.post("/exercicios/{id_exercicio}/editar")
async def salvar_exercicio(
    request: Request,
    id_exercicio: str,
    name: str = Form(""),
    muscleGroup: str = Form(""),
    description: str = Form(""),
    videoUrl: str = Form(""),
    aba: str = Form(""),
):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    negado = _negar_gerente(usuario)
    if negado:
        return negado

    if not name.strip() or not muscleGroup.strip():
        valores = {"id": id_exercicio, "name": name, "muscleGroup": muscleGroup,
                   "description": description, "videoUrl": videoUrl}
        return templates.TemplateResponse(
            request, "exercicio_form.html",
            {"modo": "editar", "exercicio": valores, "erro": "Informe nome e grupo muscular.",
             "grupos_sugeridos": [], "aba": aba},
        )

    corpo = {
        "name": name.strip(),
        "muscleGroup": muscleGroup.strip(),
        "description": description.strip(),
        "videoUrl": videoUrl.strip(),
    }
    try:
        resp = await chamar_api("PUT", f"/exercises/{id_exercicio}", token=token, json=corpo)
    except Exception:
        return _voltar(erro="Servidor indisponível. Verifique o uvicorn na porta 8000.", aba=aba)
    if resp.status_code == 200:
        return _voltar(ok="Exercício atualizado.", aba=aba)
    return _voltar(erro=detalhe_do_erro(resp, "Não foi possível salvar o exercício."), aba=aba)


@router.post("/exercicios/{id_exercicio}/arquivar")
async def alternar_arquivamento(request: Request, id_exercicio: str, estado: str = Form(""), arquivados: str = Form(""), aba: str = Form("")):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    negado = _negar_gerente(usuario)
    if negado:
        return negado

    novo_estado = estado != "1"  # se estava arquivado, reativa; senao, arquiva
    try:
        resp = await chamar_api("PATCH", f"/exercises/{id_exercicio}", token=token, json={"archived": novo_estado})
    except Exception:
        return _voltar(erro="Servidor indisponível.", arquivados=arquivados == "1", aba=aba)
    if resp.status_code == 200:
        return _voltar(ok="Exercício arquivado." if novo_estado else "Exercício reativado.",
                       arquivados=arquivados == "1", aba=aba)
    return _voltar(erro=detalhe_do_erro(resp, "Não foi possível arquivar."),
                   arquivados=arquivados == "1", aba=aba)


@router.post("/exercicios/{id_exercicio}/excluir")
async def excluir_exercicio(request: Request, id_exercicio: str, arquivados: str = Form(""), aba: str = Form("")):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    negado = _negar_gerente(usuario)
    if negado:
        return negado

    try:
        resp = await chamar_api("DELETE", f"/exercises/{id_exercicio}", token=token)
    except Exception:
        return _voltar(erro="Servidor indisponível.", arquivados=arquivados == "1", aba=aba)
    if resp.status_code == 200:
        try:
            dados = resp.json()
        except Exception:
            dados = {}
        if isinstance(dados, dict) and dados.get("archived"):
            return _voltar(ok="O exercício está em uso em fichas, então foi arquivado em vez de excluído.",
                           arquivados=arquivados == "1", aba=aba)
        return _voltar(ok="Exercício excluído.", arquivados=arquivados == "1", aba=aba)
    return _voltar(erro=detalhe_do_erro(resp, "Não foi possível excluir."),
                   arquivados=arquivados == "1", aba=aba)