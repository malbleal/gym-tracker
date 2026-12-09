from datetime import datetime, timedelta

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from app.web.deps import chamar_api, templates, token_da_requisicao, usuario_logado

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


def _data_br(iso: str) -> str:
    if not iso:
        return "—"
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return "—"
    return (dt + FUSO).strftime("%d/%m/%Y %H:%M")


def _numero(valor) -> str:
    """Formata sem casas decimais e com ponto de milhar (padrao BR)."""
    try:
        return f"{valor:,.0f}".replace(",", ".")
    except (TypeError, ValueError):
        return "0"


def _duracao(minutos) -> str:
    try:
        m = int(minutos or 0)
    except (TypeError, ValueError):
        m = 0
    if m <= 0:
        return "—"
    if m < 60:
        return f"{m} min"
    return f"{m // 60}h {m % 60:02d}min"


def _monta_historico(sessoes_raw: list) -> tuple[list, list, dict]:
    """Transforma a resposta da API em (lista de sessoes, progresso por exercicio, totais)."""
    sessoes: list = []
    por_exercicio: dict = {}
    vistos_na_sessao: set = set()
    totais = {"treinos": 0, "series": 0, "volume": 0.0, "minutos": 0}

    # A API devolve da sessao mais recente para a mais antiga.
    for s in sessoes_raw:
        if not isinstance(s, dict):
            continue
        sets = [x for x in (s.get("sets") or []) if isinstance(x, dict)]
        vol_sessao = 0.0
        linhas_sets = []
        for st in sets:
            try:
                peso = float(st.get("weight") or 0)
                reps = int(st.get("reps") or 0)
            except (TypeError, ValueError):
                continue
            vol_sessao += peso * reps

            nome = (st.get("exerciseName") or "").strip() or "Exercício"
            grupo = (st.get("muscleGroup") or "").strip() or "—"
            acc = por_exercicio.setdefault(
                nome,
                {
                    "nome": nome, "grupo": grupo, "series": 0, "volume": 0.0,
                    "maior_carga": 0.0, "ultima_carga": None, "cargas_sessao": [],
                },
            )
            acc["series"] += 1
            acc["volume"] += peso * reps
            acc["maior_carga"] = max(acc["maior_carga"], peso)
            if acc["ultima_carga"] is None:
                acc["ultima_carga"] = peso
            chave = (s.get("id"), nome)
            if chave not in vistos_na_sessao:
                vistos_na_sessao.add(chave)
                acc["cargas_sessao"].append(peso)

            linhas_sets.append({
                "nome": nome,
                "numero": st.get("setNumber", 1),
                "peso_fmt": _numero(peso),
                "reps": reps,
            })

        try:
            dur = int(s.get("durationMin") or 0)
        except (TypeError, ValueError):
            dur = 0
        totais["treinos"] += 1
        totais["series"] += len(sets)
        totais["volume"] += vol_sessao
        totais["minutos"] += dur

        sessoes.append({
            "id": s.get("id", ""),
            "data": _data_br(s.get("startedAt", "")),
            "ficha": ((s.get("plan") or {}).get("name")) or "Ficha removida",
            "series": len(sets),
            "volume_fmt": _numero(vol_sessao),
            "duracao": _duracao(dur),
            "sets": linhas_sets,
        })

    exercicios = []
    for acc in por_exercicio.values():
        cargas = acc.pop("cargas_sessao")
        anterior = next((c for c in cargas[1:] if c != cargas[0]), None) if cargas else None
        if anterior is None or cargas[0] == anterior:
            acc["tend"] = "flat"
        elif cargas[0] > anterior:
            acc["tend"] = "up"
        else:
            acc["tend"] = "down"
        acc["volume_fmt"] = _numero(acc["volume"])
        acc["maior_fmt"] = _numero(acc["maior_carga"]) + " kg" if acc["maior_carga"] else "—"
        acc["ultima_fmt"] = _numero(acc["ultima_carga"]) + " kg" if acc["ultima_carga"] else "—"
        exercicios.append(acc)
    exercicios.sort(key=lambda e: (-e["series"], -e["volume"]))

    totais_fmt = {
        "treinos": totais["treinos"],
        "series": totais["series"],
        "volume_fmt": _numero(totais["volume"]),
        "duracao": _duracao(totais["minutos"]),
    }
    return sessoes, exercicios, totais_fmt


@router.get("/historico")
async def pagina_historico(request: Request):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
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

    sessoes, exercicios, totais = _monta_historico(sessoes_raw)
    return templates.TemplateResponse(
        request, "historico.html",
        {"usuario": usuario, "sessoes": sessoes, "exercicios": exercicios,
         "totais": totais, "falhou": falhou},
    )