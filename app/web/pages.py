import os
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

# O pydantic le o .env para dentro do objeto Settings, mas NAO exporta para o
# os.environ. As linhas abaixo exportam, para o os.getenv("DEFAULT_USER_PASSWORD")
# enxergar a senha padrao.
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # fallback: le o .env da raiz manualmente
    from pathlib import Path
    _env_arq = Path(".env")
    if _env_arq.exists():
        for _linha in _env_arq.read_text(encoding="utf-8-sig").splitlines():
            _linha = _linha.strip()
            if _linha and not _linha.startswith("#") and "=" in _linha:
                _chave, _, _valor = _linha.partition("=")
                os.environ.setdefault(_chave.strip(), _valor.strip().strip('"').strip("'"))

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from app.web.deps import (
    BASE_DIR,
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
    except Exception:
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
    codigo_professor: str = Form(""),
):
    valores = {
        "fullName": fullName.strip(),
        "email": email.strip().lower(),
        "cpf": cpf.strip(),
        "phone": phone.strip(),
        "codigo_professor": codigo_professor.strip().upper(),
    }
    obrigatorios = {k: v for k, v in valores.items() if k != "codigo_professor"}
    if not all(obrigatorios.values()) or not password:
        return _cadastro_com_erro(request, "Preencha todos os campos.", valores)
    if password != password2:
        return _cadastro_com_erro(request, "As senhas não conferem.", valores)
    try:
        resp = await chamar_api("POST", "/auth/signup", json={**valores, "password": password})
    except Exception:
        return _cadastro_com_erro(request, "Servidor indisponível. Verifique o uvicorn na porta 8000.", valores)
    if resp.status_code not in (200, 201):
        return _cadastro_com_erro(request, detalhe_do_erro(resp, "Não foi possível criar a conta."), valores)

    # Pedido de vinculo pelo codigo: logamos a conta recem-criada em segundo plano
    # so para chamar o /meu-professor. Lote 13: isso cria um PEDIDO pendente — o
    # vinculo so é efetivado quando o professor aprovar, em Solicitacoes. Se o
    # codigo for invalido ou algo falhar, a conta ja esta criada e o aluno solicita
    # depois, no Painel.
    if valores["codigo_professor"]:
        try:
            login = await chamar_api(
                "POST", "/auth/login",
                json={"email": valores["email"], "password": password},
            )
            token_novo = (login.json() or {}).get("access_token") if login.status_code == 200 else None
            if token_novo:
                await chamar_api(
                    "POST", "/meu-professor", token=token_novo,
                    json={"action": "transfer", "code": valores["codigo_professor"]},
                )
        except Exception:
            pass

    return RedirectResponse("/login?criado=1", status_code=303)


@router.get("/painel", response_class=HTMLResponse)
async def pagina_painel(
    request: Request,
    ok: str = "",
    erro: str = "",
    vincular: str = "",
    codigo: str = "",
):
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

    # Vinculo do aluno com o professor (cartao "Meu professor"); inclui pedidos pendentes
    vinculo: dict = {}
    if usuario.get("role") == "ALUNO":
        resp = await chamar_api("GET", "/meu-professor", token=token)
        if resp.status_code == 200 and isinstance(resp.json(), dict):
            vinculo = resp.json()

    return templates.TemplateResponse(
        request,
        "painel.html",
        {
            "usuario": usuario,
            "assinatura": assinatura,
            "fichas": fichas,
            "erro_fichas": erro_fichas,
            "vinculo": vinculo,
            "vincular_nome": vincular,
            "vincular_codigo": codigo,
            "ok": ok,
            "erro": erro,
        },
    )


@router.post("/painel/vinculo")
async def painel_vinculo(request: Request, codigo: str = Form(""), acao: str = Form("")):
    """Aluno valida o codigo (passo 1) e solicita o vinculo (passo 2, acao=transfer)."""
    token = token_da_requisicao(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    usuario = await usuario_logado(token)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    if usuario.get("role") != "ALUNO":
        return RedirectResponse("/painel", status_code=303)

    code = (codigo or "").strip().upper()
    if not code:
        return RedirectResponse("/painel?erro=" + quote("Informe o código do professor."), status_code=303)

    passo = "transfer" if acao == "transfer" else "validate"
    try:
        resp = await chamar_api(
            "POST", "/meu-professor", token=token,
            json={"action": passo, "code": code},
        )
    except Exception:
        return RedirectResponse(
            "/painel?erro=" + quote("Servidor indisponível. Verifique o uvicorn na porta 8000."),
            status_code=303,
        )

    if resp.status_code != 200:
        return RedirectResponse(
            "/painel?erro=" + quote(detalhe_do_erro(resp, "Não foi possível validar o código.")),
            status_code=303,
        )

    try:
        dados_resp = resp.json()
    except Exception:
        dados_resp = {}
    nome_prof = ((dados_resp or {}).get("teacher") or {}).get("name") or "professor"

    if passo == "validate":
        # Mostra o nome do professor e pede confirmacao antes de enviar o pedido
        return RedirectResponse(
            "/painel?vincular=" + quote(nome_prof) + "&codigo=" + quote(code),
            status_code=303,
        )
    # Lote 13: transfer cria um pedido; o vinculo sai quando o professor aprovar
    if (dados_resp or {}).get("pending"):
        return RedirectResponse(
            "/painel?ok=" + quote(f"Solicitação enviada ao professor {nome_prof}. O vínculo será efetivado quando ele aprovar."),
            status_code=303,
        )
    return RedirectResponse("/painel?ok=" + quote(f"Vínculo com {nome_prof} realizado!"), status_code=303)


# ---------------------------------------------------------------------------
# Progressao — grafico: peso no eixo Y, dia no eixo X
# ---------------------------------------------------------------------------
FUSO = timedelta(hours=-3)  # horarios gravados em UTC; exibimos em UTC-3 (Brasil)
MAX_PONTOS = 12  # treinos exibidos no grafico de cada exercicio


def _fmt_peso(valor) -> str:
    try:
        v = float(valor)
    except (TypeError, ValueError):
        return "—"
    if v == 0:
        return "0"
    if v == int(v):
        return f"{int(v):,}".replace(",", ".")
    inteiro, decimal = f"{v:.1f}".split(".")
    return f"{f'{int(inteiro):,}'.replace(',', '.')},{decimal}"


def _fmt_pct(delta: float) -> str:
    sinal = "+" if delta >= 0 else "−"
    return f"{sinal}{abs(delta):.1f}".replace(".", ",") + "%"


def _data_curta(iso: str) -> str:
    try:
        return (datetime.fromisoformat(iso) + FUSO).strftime("%d/%m")
    except (TypeError, ValueError):
        return "—"


def _monta_progressao(sessoes_raw: list) -> list:
    agora = datetime.utcnow()
    inicio_30 = agora - timedelta(days=30)
    inicio_60 = agora - timedelta(days=60)

    acc: dict = {}
    # A API devolve da sessao mais recente para a mais antiga; percorremos ao contrario
    # para que cada exercicio acumule os treinos em ordem cronologica.
    for sessao in reversed(sessoes_raw):
        if not isinstance(sessao, dict):
            continue
        try:
            dt = datetime.fromisoformat(sessao.get("startedAt") or "")
        except (TypeError, ValueError):
            continue
        data = _data_curta(sessao.get("startedAt") or "")

        por_exercicio: dict = {}
        for st in sessao.get("sets") or []:
            if not isinstance(st, dict):
                continue
            nome = (st.get("exerciseName") or "").strip() or "Exercício"
            try:
                peso = float(st.get("weight") or 0)
            except (TypeError, ValueError):
                continue
            por_exercicio.setdefault(nome, []).append(peso)
            grupo = (st.get("muscleGroup") or "").strip() or "—"

        for nome, pesos in por_exercicio.items():
            e = acc.setdefault(nome, {"nome": nome, "grupo": grupo, "pesos": [], "treinos": [], "p30": [], "pant": []})
            e["pesos"].extend(pesos)
            e["treinos"].append({"media": sum(pesos) / len(pesos), "data": data, "dt": dt})
            if dt >= inicio_30:
                e["p30"].extend(pesos)
            elif dt >= inicio_60:
                e["pant"].extend(pesos)

    exercicios = []
    for e in acc.values():
        treinos = e["treinos"]
        ultima = treinos[-1]["media"]
        anterior = treinos[-2]["media"] if len(treinos) >= 2 else None
        if anterior is None or abs(ultima - anterior) < 0.05:
            tend = "flat"
        else:
            tend = "up" if ultima > anterior else "down"

        m30 = sum(e["p30"]) / len(e["p30"]) if e["p30"] else None
        mant = sum(e["pant"]) / len(e["pant"]) if e["pant"] else None
        delta = ((m30 - mant) / mant * 100) if (m30 is not None and mant) else None

        # Pontos do grafico: um por treino — dia no eixo X, peso medio no eixo Y.
        visiveis = treinos[-MAX_PONTOS:]
        pontos = [{
            "t": int(t["dt"].replace(tzinfo=timezone.utc).timestamp() * 1000),
            "rotulo": t["data"],
            "peso": round(t["media"], 2),
            "peso_fmt": _fmt_peso(t["media"]),
        } for t in visiveis]

        exercicios.append({
            "nome": e["nome"],
            "grupo": e["grupo"],
            "n_treinos": len(treinos),
            "n_series": len(e["pesos"]),
            "media_geral_fmt": _fmt_peso(sum(e["pesos"]) / len(e["pesos"])),
            "pico_fmt": _fmt_peso(max(t["media"] for t in treinos)),
            "ultima_fmt": _fmt_peso(ultima),
            "tend": tend,
            "m30_fmt": _fmt_peso(m30) if m30 is not None else "—",
            "mant_fmt": _fmt_peso(mant) if mant is not None else "—",
            "delta_fmt": _fmt_pct(delta) if delta is not None else "—",
            "delta_dir": ("up" if delta > 0 else ("down" if delta < 0 else "flat")) if delta is not None else "flat",
            "pontos": pontos,
        })

    exercicios.sort(key=lambda x: (-x["n_treinos"], -x["n_series"]))
    return exercicios


@router.get("/progressao")
async def pagina_progressao(request: Request):
    token = token_da_requisicao(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    usuario = await usuario_logado(token)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    # Lote 18: a Progressao (graficos de evolucao) e recurso do Pro. Free ve o
    # estado bloqueado com CTA para a Assinatura; ADMIN sempre enxerga.
    pro = bool(usuario.get("pro_ativo"))
    if not pro:
        return templates.TemplateResponse(
            request, "progressao.html",
            {"usuario": usuario, "exercicios": [], "falhou": False, "pro": False},
        )
    falhou = False
    sessoes_raw: list = []
    try:
        resp = await chamar_api("GET", "/sessions", token=token)
    except Exception:
        falhou = True
    else:
        if resp.status_code == 200 and isinstance(resp.json(), list):
            sessoes_raw = resp.json()
        else:
            falhou = True
    exercicios = _monta_progressao(sessoes_raw)
    return templates.TemplateResponse(
        request, "progressao.html",
        {"usuario": usuario, "exercicios": exercicios, "falhou": falhou, "pro": True},
    )

# ---------------------------------------------------------------------------
# Gerenciar usuarios (ADMIN)
# ---------------------------------------------------------------------------
PAPEIS = ("ALUNO", "PROFESSOR", "ADMIN")
PLANOS = ("FREE", "MONTHLY", "QUARTERLY", "YEARLY")

MSG_OK = {
    "set_role": "Papel alterado.",
    "reset_password": "Senha redefinida para a senha padrão do .env.",
    "set_plan": "Plano atualizado.",
    "set_teacher_type": "Tipo de professor atualizado.",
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
        {"usuario": usuario, "usuarios": usuarios, "falhou": falhou, "papeis": PAPEIS, "planos": PLANOS,
         "ok": ok, "erro": erro, "busca": busca, "papel_f": papel, "status_f": status},
    )


@router.post("/admin/usuarios/{user_id}/acao")
async def acao_admin_usuarios(
    request: Request,
    user_id: str,
    acao: str = Form(""),
    novo_papel: str = Form(""),
    periodo: str = Form(""),
    tipo_professor: str = Form(""),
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
        # A senha nova sai sempre do .env (DEFAULT_USER_PASSWORD) — sem digitacao na tela
        senha = os.getenv("DEFAULT_USER_PASSWORD", "")
        if len(senha) < 6:
            return RedirectResponse(
                "/admin/usuarios?erro=" + quote(
                    "DEFAULT_USER_PASSWORD não definida no .env (mínimo 6 caracteres). Defina-a e reinicie o uvicorn."
                ),
                status_code=303,
            )
        corpo = {"action": "reset_password", "new_password": senha}
    elif acao == "set_plan":
        if periodo.upper() not in PLANOS:
            return RedirectResponse("/admin/usuarios?erro=" + quote("Plano inválido."), status_code=303)
        corpo = {"action": "set_plan", "period": periodo.upper()}
    elif acao == "set_teacher_type":
        # Lote 15a: define se o professor e Parceria (sem cobranca) ou Pro (pago)
        if tipo_professor.upper() not in ("PARCERIA", "PRO"):
            return RedirectResponse("/admin/usuarios?erro=" + quote("Tipo de professor inválido."), status_code=303)
        corpo = {"action": "set_teacher_type", "teacher_type": tipo_professor.upper()}
    elif acao in ("activate", "deactivate", "regenerate_code", "toggle_code"):
        corpo = {"action": acao}
    else:
        return RedirectResponse("/admin/usuarios?erro=" + quote("Ação inválido."), status_code=303)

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


@router.post("/admin/anuncio")
async def enviar_anuncio_admin(
    request: Request,
    titulo: str = Form(""),
    mensagem: str = Form(""),
    alvo: str = Form("todos"),
):
    """Lote 17: envia o aviso coletivo configurado pelo ADMIN (mão única)."""
    token = token_da_requisicao(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    usuario = await usuario_logado(token)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    if usuario.get("role") != "ADMIN":
        return RedirectResponse("/painel", status_code=303)
    titulo = (titulo or "").strip()
    mensagem = (mensagem or "").strip()
    if not titulo:
        return RedirectResponse("/admin/usuarios?erro=" + quote("Informe o título do aviso."), status_code=303)
    if alvo not in ("todos", "alunos", "professores"):
        alvo = "todos"
    try:
        resp = await chamar_api(
            "POST", "/admin/anuncios", token=token,
            json={"title": titulo, "body": mensagem, "audience": alvo},
        )
    except Exception:
        return RedirectResponse(
            "/admin/usuarios?erro=" + quote("Servidor indisponível. Verifique o uvicorn na porta 8000."),
            status_code=303,
        )
    if resp.status_code == 200:
        try:
            enviados = int((resp.json() or {}).get("enviados") or 0)
        except Exception:
            enviados = 0
        if enviados == 0:
            return RedirectResponse(
                "/admin/usuarios?erro=" + quote("Nenhum destinatário ativo encontrado para este público."),
                status_code=303,
            )
        publico = {"todos": "todos os usuários", "alunos": "os alunos", "professores": "os professores"}[alvo]
        return RedirectResponse(
            f"/admin/usuarios?ok={quote(f'Aviso enviado para {enviados} usuário(s): ' + publico + '.')}",
            status_code=303,
        )
    return RedirectResponse(
        "/admin/usuarios?erro=" + quote(detalhe_do_erro(resp, "Não foi possível enviar o aviso.")),
        status_code=303,
    )


# Registro das paginas adicionais (mantenha no fim do arquivo).
from app.web.assinatura import router as assinatura_router  # noqa: E402
from app.web.alunos import router as alunos_router  # noqa: E402
from app.web.chat import router as chat_router  # noqa: E402
from app.web.evolucao import router as evolucao_router  # noqa: E402
from app.web.exercicios import router as exercicios_router  # noqa: E402
from app.web.historico import router as historico_router  # noqa: E402
from app.web.notificacoes import router as notificacoes_router  # noqa: E402
from app.web.solicitacoes import router as solicitacoes_router  # noqa: E402
from app.web.treinos import router as treinos_router  # noqa: E402

router.include_router(assinatura_router)
router.include_router(alunos_router)
router.include_router(chat_router)
router.include_router(evolucao_router)
router.include_router(exercicios_router)
router.include_router(historico_router)
router.include_router(solicitacoes_router)
router.include_router(notificacoes_router)
router.include_router(treinos_router)