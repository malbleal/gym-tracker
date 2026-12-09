from datetime import datetime, timedelta

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from app.web.deps import chamar_api, templates, token_da_requisicao, usuario_logado

router = APIRouter(include_in_schema=False)

# Os horarios sao gravados em UTC (sem timezone); exibimos em UTC-3 (Brasil).
FUSO = timedelta(hours=-3)
MAX_BARRAS = 12  # treinos exibidos no grafico de cada exercicio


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
            e["treinos"].append({"media": sum(pesos) / len(pesos), "data": data})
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

        visiveis = treinos[-MAX_BARRAS:]
        maximo = max(t["media"] for t in visiveis) or 0
        barras = [{
            "altura": round(t["media"] / maximo * 100) if maximo else 0,
            "valor": _fmt_peso(t["media"]),
            "data": t["data"],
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
            "barras": barras,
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
        {"usuario": usuario, "exercicios": exercicios, "falhou": falhou},
    )