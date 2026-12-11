from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from app.web.alunos import _e_staff, _guarda, _voltar
from app.web.deps import chamar_api, detalhe_do_erro, templates

router = APIRouter(include_in_schema=False)

# Lote 15b (parte 2): evolução do aluno na área de acompanhamento do professor.
# Página irmã do detalhe do aluno: /meus-alunos/{id}/evolucao reutiliza a
# montagem de progressão do /progressao (_monta_progressao) sobre as sessões do
# aluno (GET /sessions?student_id=...), que a API já libera para o professor
# vinculado e para o ADMIN. Nenhuma regra nova no backend; guarda e mensagens
# de erro reaproveitadas do módulo de alunos.

@router.get("/meus-alunos/{id_aluno}/evolucao", response_class=HTMLResponse)
async def pagina_evolucao_aluno(request: Request, id_aluno: str):
    token, usuario = await _guarda(request)
    if not token:
        return RedirectResponse("/login", status_code=303)
    if not usuario:
        return RedirectResponse("/logout", status_code=303)
    if not _e_staff(usuario):
        return RedirectResponse("/painel", status_code=303)

    # Aluno escolhido — a API valida o vínculo (professor só acessa os seus).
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
    aluno = (resp.json() or {}).get("student") or {}
    if not aluno:
        return _voltar(erro="Aluno não encontrado.")

    # Lista de alunos para a box de seleção (mesma lista do Meus Alunos).
    falhou_alunos = False
    alunos: list = []
    try:
        resp = await chamar_api("GET", "/alunos", token=token)
    except Exception:
        falhou_alunos = True
    else:
        if resp.status_code == 200 and isinstance(resp.json(), list):
            alunos = [a for a in resp.json() if isinstance(a, dict)]
        else:
            falhou_alunos = True

    # Sessões do aluno (mesma chamada do detalhe) e montagem da progressão,
    # reaproveitando a função do /progressao sem tocar no que já funciona.
    falhou = False
    sessoes_raw: list = []
    try:
        resp2 = await chamar_api("GET", "/sessions", token=token, params={"student_id": id_aluno})
    except Exception:
        falhou = True
    else:
        if resp2.status_code == 200 and isinstance(resp2.json(), list):
            sessoes_raw = resp2.json()
        else:
            falhou = True

    from app.web.pages import _monta_progressao  # import tardio: evita ciclo

    exercicios = _monta_progressao(sessoes_raw)

    return templates.TemplateResponse(
        request, "evolucao.html",
        {"usuario": usuario, "aluno": aluno, "alunos": alunos,
         "exercicios": exercicios, "falhou": falhou, "falhou_alunos": falhou_alunos},
    )