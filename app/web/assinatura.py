from datetime import datetime, timedelta
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from app.web.deps import (
    chamar_api,
    detalhe_do_erro,
    templates,
    token_da_requisicao,
    usuario_logado,
)

router = APIRouter(include_in_schema=False)

FUSO = timedelta(hours=-3)  # horarios gravados em UTC; exibimos em UTC-3 (Brasil)
PERIODO_MESES = {"MONTHLY": 1, "QUARTERLY": 3, "YEARLY": 12}
PERIODO_ROTULO = {"MONTHLY": "Mensal", "QUARTERLY": "Trimestral", "YEARLY": "Anual"}
PERIODO_UNIDADE = {"MONTHLY": "mês", "QUARTERLY": "trimestre", "YEARLY": "ano"}
ROTULO_STATUS = {"ACTIVE": "Ativa", "PENDING": "Pendente", "CANCELED": "Cancelada"}


def _fmt_brl(cents) -> str | None:
    try:
        c = int(cents)
    except (TypeError, ValueError):
        return None
    if c <= 0:
        return None
    return "R$ " + f"{c / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _parse_preco(texto: str) -> int | None:
    """'29,90' / '29.90' / '1.234,56' -> centavos. None se invalido ou vazio."""
    t = (texto or "").strip().replace("R$", "").replace(" ", "")
    if not t:
        return None
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif "." in t:
        partes = t.split(".")
        if len(partes[-1]) > 2:  # ponto de milhar: 1.990
            t = "".join(partes)
    try:
        return int(round(float(t) * 100))
    except ValueError:
        return None


def _validade_fmt(iso: str | None) -> str | None:
    try:
        return (datetime.fromisoformat(iso) + FUSO).strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return None


@router.get("/minha-assinatura", response_class=HTMLResponse)
async def pagina_assinatura(request: Request, ok: str = "", erro: str = "", status: str = ""):
    token = token_da_requisicao(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    usuario = await usuario_logado(token)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)

    aviso_retorno = status == "retorno"
    falhou = False
    dados: dict = {}
    try:
        resp = await chamar_api("GET", "/assinatura", token=token)
    except httpx.HTTPError:
        falhou = True
    else:
        if resp.status_code == 200 and isinstance(resp.json(), dict):
            dados = resp.json()
        else:
            falhou = True

    pix_dados = dados.get("pendingPix") or {}
    precos = dados.get("prices") or {}
    if not precos and dados.get("proPriceCents"):
        precos = {"MONTHLY": dados.get("proPriceCents")}

    planos = []
    for codigo in PERIODO_MESES:
        cents = precos.get(codigo)
        meses = PERIODO_MESES[codigo]
        planos.append({
            "codigo": codigo,
            "rotulo": PERIODO_ROTULO[codigo],
            "unidade": PERIODO_UNIDADE[codigo],
            "preco_fmt": _fmt_brl(cents),
            "por_mes_fmt": _fmt_brl(int(round(cents / meses))) if cents else None,
        })

    preco_admin = {
        codigo: (f"{precos[codigo] / 100:.2f}".replace(".", ",") if precos.get(codigo) else "")
        for codigo in PERIODO_ROTULO
    }

    # Lote 15a: professor nao compra Pro de aluno — o plano dele e "Professor"
    # (Parceria ou Pro), com fichas ilimitadas. Sem checkout, sem cancelar.
    eh_professor = usuario.get("role") == "PROFESSOR"
    rotulo_professor = "Professor Pro" if (usuario.get("tipoProfessor") or "PARCERIA") == "PRO" else "Professor Parceria"

    return templates.TemplateResponse(
        request,
        "assinatura.html",
        {
            "usuario": usuario,
            "eh_professor": eh_professor,
            "rotulo_professor": rotulo_professor,
            "plano": dados.get("plan", "FREE"),
            "status_sub": (dados.get("status") or "").upper(),
            "rotulo_status": ROTULO_STATUS.get((dados.get("status") or "").upper(), "—"),
            "periodo_fmt": _validade_fmt(dados.get("currentPeriodEnd")),
            "fichas_uso": dados.get("count", 0),
            "fichas_limite": dados.get("limit", "—"),
            "fichas_limite_pro": (dados.get("limits") or {}).get("PRO", "—"),
            "pagamentos_ok": bool(dados.get("paymentsConfigured")),
            "planos": planos,
            "preco_admin": preco_admin,
            "pix": {
                "id": pix_dados.get("id"),
                "qrCode": pix_dados.get("qrCode"),
                "copyPaste": pix_dados.get("copyPaste"),
            } if pix_dados else None,
            "preco_pix_fmt": _fmt_brl(pix_dados.get("amountCents")) or "",
            "ok": ok,
            "erro": erro,
            "aviso_retorno": aviso_retorno,
            "falhou": falhou,
        },
    )


@router.post("/minha-assinatura/checkout")
async def fazer_checkout(request: Request, method: str = Form(""), periodo: str = Form("")):
    token = token_da_requisicao(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    usuario = await usuario_logado(token)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)

    metodo = "CARD" if method.upper() == "CARD" else "PIX"
    try:
        resp = await chamar_api(
            "POST", "/assinatura/checkout", token=token,
            json={"method": metodo, "period": periodo.upper()},
        )
    except httpx.HTTPError:
        return RedirectResponse(
            "/minha-assinatura?erro=" + quote("Servidor indisponível. Verifique o uvicorn na porta 8000."),
            status_code=303,
        )

    if resp.status_code == 200:
        dados = resp.json()
        if dados.get("method") == "CARD" and dados.get("initPoint"):
            return RedirectResponse(dados["initPoint"], status_code=303)
        # PIX: o QR pendente ja aparece na propria pagina
        return RedirectResponse("/minha-assinatura", status_code=303)

    if isinstance(resp.json(), dict) and resp.json().get("notConfigured"):
        erro = "Os pagamentos ainda não foram configurados. Tente novamente em breve."
    else:
        erro = detalhe_do_erro(resp, "Não foi possível iniciar o pagamento.")
    return RedirectResponse("/minha-assinatura?erro=" + quote(erro), status_code=303)


@router.get("/minha-assinatura/pagamento/{payment_id}")
async def status_pagamento_web(request: Request, payment_id: str):
    """Proxy do polling: o navegador nao carrega o Bearer, so o cookie."""
    token = token_da_requisicao(request)
    if not token:
        return JSONResponse({"error": "Não autenticado."}, status_code=401)
    usuario = await usuario_logado(token)
    if not usuario:
        return JSONResponse({"error": "Sessão expirada."}, status_code=401)

    try:
        resp = await chamar_api("GET", f"/assinatura/payment/{payment_id}", token=token)
    except httpx.HTTPError:
        return JSONResponse({"error": "Servidor indisponível."}, status_code=503)

    try:
        dados = resp.json()
    except Exception:
        dados = {}
    return JSONResponse(dados, status_code=resp.status_code)


@router.post("/minha-assinatura/cancelar")
async def cancelar(request: Request):
    token = token_da_requisicao(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    usuario = await usuario_logado(token)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)

    try:
        resp = await chamar_api("POST", "/assinatura/cancel", token=token)
    except httpx.HTTPError:
        return RedirectResponse(
            "/minha-assinatura?erro=" + quote("Servidor indisponível. Verifique o uvicorn na porta 8000."),
            status_code=303,
        )

    if resp.status_code == 200:
        try:
            msg = resp.json().get("message") or "Assinatura cancelada. Você mantém o Pro até o fim do período pago."
        except Exception:
            msg = "Assinatura cancelada. Você mantém o Pro até o fim do período pago."
        return RedirectResponse("/minha-assinatura?ok=" + quote(msg), status_code=303)
    return RedirectResponse(
        "/minha-assinatura?erro=" + quote(detalhe_do_erro(resp, "Não foi possível cancelar a assinatura.")),
        status_code=303,
    )


@router.post("/minha-assinatura/preco")
async def salvar_precos(
    request: Request,
    preco_mensal: str = Form(""),
    preco_trimestral: str = Form(""),
    preco_anual: str = Form(""),
):
    token = token_da_requisicao(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    usuario = await usuario_logado(token)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    if usuario.get("role") != "ADMIN":
        return RedirectResponse("/painel", status_code=303)

    enviados = {
        "MONTHLY": preco_mensal,
        "QUARTERLY": preco_trimestral,
        "YEARLY": preco_anual,
    }
    for codigo, texto in enviados.items():
        if not (texto or "").strip():
            continue  # em branco = manter o preco atual
        cents = _parse_preco(texto)
        if not cents or cents <= 0 or cents > 100000000:
            return RedirectResponse(
                "/minha-assinatura?erro=" + quote(
                    f"Valor inválido no plano {PERIODO_ROTULO[codigo]}: use algo como 29,90."
                ),
                status_code=303,
            )
        try:
            resp = await chamar_api(
                "PUT", "/admin/settings", token=token,
                json={"plan": codigo, "proPriceCents": cents},
            )
        except httpx.HTTPError:
            return RedirectResponse(
                "/minha-assinatura?erro=" + quote("Servidor indisponível. Verifique o uvicorn na porta 8000."),
                status_code=303,
            )
        if resp.status_code != 200:
            return RedirectResponse(
                "/minha-assinatura?erro=" + quote(detalhe_do_erro(resp, "Não foi possível salvar os preços.")),
                status_code=303,
            )

    return RedirectResponse("/minha-assinatura?ok=" + quote("Preços atualizados."), status_code=303)


@router.post("/minha-assinatura/solicitar-pro")
async def solicitar_pro_web(request: Request):
    """Professor Parceria pede a ativacao do Professor PRO (Lote 15a)."""
    token = token_da_requisicao(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    usuario = await usuario_logado(token)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    if usuario.get("role") != "PROFESSOR":
        return RedirectResponse("/painel", status_code=303)

    try:
        resp = await chamar_api("POST", "/professor-pro/solicitar", token=token)
    except httpx.HTTPError:
        return RedirectResponse(
            "/minha-assinatura?erro=" + quote("Servidor indisponível. Verifique o uvicorn na porta 8000."),
            status_code=303,
        )
    if resp.status_code == 200:
        try:
            msg = resp.json().get("message") or "Solicitação registrada! O administrador recebeu um aviso."
        except Exception:
            msg = "Solicitação registrada! O administrador recebeu um aviso."
        return RedirectResponse("/minha-assinatura?ok=" + quote(msg), status_code=303)
    return RedirectResponse(
        "/minha-assinatura?erro=" + quote(detalhe_do_erro(resp, "Não foi possível registrar a solicitação.")),
        status_code=303,
    )