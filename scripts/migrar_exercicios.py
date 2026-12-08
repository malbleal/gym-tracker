"""
Migra o catalogo de exercicios do aplicativo antigo (scripts/seed.ts do
gym_app.zip) para o GymTracker atual.

Cria os exercicios como GLOBAIS (ownerId nulo) via API, autenticado como
ADMIN, respeitando as regras verificadas do modulo 3. E idempotente:
exercicios globais com o mesmo nome (ignorando maiusculas/minusculas) sao
pulados, entao pode rodar quantas vezes quiser.

Como usar (com o uvicorn rodando na porta 8000):
    cd C:\\MEU-TREINO
    python scripts\\migrar_exercicios.py

Nao precisa de PYTHONPATH: o script nao importa o pacote app, apenas fala
com a API e le o .env da raiz do projeto (ADMIN_EMAIL e
ADMIN_INITIAL_PASSWORD para o login, API_BASE_URL para o endereco).
"""

import sys
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parent.parent

# 53 exercicios do app antigo (nome, grupo muscular, descricao).
CATALOGO = [
    # Peito (8)
    ("Supino Reto com Barra", "Peito", "Deite no banco reto, segure a barra na largura dos ombros e empurre para cima."),
    ("Supino Inclinado com Halteres", "Peito", "No banco inclinado a 30-45°, empurre os halteres para cima."),
    ("Supino Declinado", "Peito", "No banco declinado, empurre a barra para cima focando na parte inferior do peitoral."),
    ("Crucifixo com Halteres", "Peito", "Deite no banco reto e abra os braços em arco, mantendo leve flexão nos cotovelos."),
    ("Crossover", "Peito", "Na polia, cruze os cabos à frente do corpo contraindo o peitoral."),
    ("Flexão de Braço", "Peito", "Apoie as mãos no chão na largura dos ombros e flexione os braços."),
    ("Fly na Máquina (Peck Deck)", "Peito", "Sente na máquina e aproxime os braços à frente contraindo o peitoral."),
    ("Pullover com Halter", "Peito", "Deite no banco e leve o halter atrás da cabeça em arco, voltando ao peito."),
    # Costas (8)
    ("Puxada Frontal", "Costas", "Na polia alta, puxe a barra até a altura do peito contraindo as costas."),
    ("Remada Curvada com Barra", "Costas", "Incline o tronco e puxe a barra até o abdômen."),
    ("Remada Unilateral com Halter", "Costas", "Apoie um joelho no banco e puxe o halter até a cintura."),
    ("Puxada Supinada", "Costas", "Na polia alta, segure a barra com pegada supinada e puxe até o peito."),
    ("Remada Cavalinho (T-Bar)", "Costas", "Posicione-se sobre a barra em T e puxe até o peito."),
    ("Pulldown com Corda", "Costas", "Na polia alta, puxe a corda até o peito separando as pontas."),
    ("Barra Fixa", "Costas", "Segure a barra com pegada pronada e puxe o corpo para cima."),
    ("Remada Baixa (Seated Row)", "Costas", "Sentado na máquina, puxe o triângulo até o abdômen."),
    # Ombros (7)
    ("Desenvolvimento com Halteres", "Ombros", "Sentado, empurre os halteres acima da cabeça."),
    ("Elevação Lateral", "Ombros", "Em pé, eleve os halteres lateralmente até a altura dos ombros."),
    ("Elevação Frontal", "Ombros", "Em pé, eleve os halteres à frente até a altura dos ombros."),
    ("Desenvolvimento Arnold", "Ombros", "Comece com halteres à frente do rosto e gire enquanto empurra para cima."),
    ("Remada Alta", "Ombros", "Segure a barra com pegada fechada e puxe até o queixo."),
    ("Crucifixo Inverso", "Ombros", "Incline o tronco e abra os braços lateralmente, focando no deltóide posterior."),
    ("Face Pull", "Ombros", "Na polia, puxe a corda na direção do rosto com cotovelos altos."),
    # Bíceps (6)
    ("Rosca Direta com Barra", "Bíceps", "Em pé, flexione os braços curvando a barra até os ombros."),
    ("Rosca Alternada com Halteres", "Bíceps", "Alterne a flexão dos braços com halteres, girando o punho."),
    ("Rosca Martelo", "Bíceps", "Segure os halteres com pegada neutra e flexione os braços."),
    ("Rosca Scott", "Bíceps", "No banco Scott, flexione os braços isolando o bíceps."),
    ("Rosca Concentrada", "Bíceps", "Sentado, apoie o cotovelo na coxa e flexione o braço."),
    ("Rosca na Polia Baixa", "Bíceps", "Na polia baixa, flexione os braços com a barra reta."),
    # Tríceps (6)
    ("Tríceps Pulley", "Tríceps", "Na polia alta, empurre a barra para baixo estendendo os braços."),
    ("Tríceps Testa", "Tríceps", "Deite no banco e leve a barra até a testa, estendendo os braços."),
    ("Tríceps Francês", "Tríceps", "Sentado, segure o halter atrás da cabeça e estenda os braços acima."),
    ("Mergulho no Banco", "Tríceps", "Apoie as mãos no banco atrás e flexione os braços."),
    ("Tríceps Corda", "Tríceps", "Na polia alta, empurre a corda para baixo separando as pontas."),
    ("Tríceps Kickback", "Tríceps", "Incline o tronco e estenda o braço para trás com o halter."),
    # Pernas (8)
    ("Agachamento Livre", "Pernas", "Com a barra nos ombros, agache até as coxas ficarem paralelas ao chão."),
    ("Leg Press 45°", "Pernas", "Na máquina, empurre a plataforma com os pés afastados na largura dos ombros."),
    ("Cadeira Extensora", "Pernas", "Sentado na máquina, estenda as pernas focando no quadríceps."),
    ("Mesa Flexora", "Pernas", "Deitado na máquina, flexione as pernas focando nos isquiotibiais."),
    ("Avanço (Passada)", "Pernas", "Dê um passo à frente e flexione ambos os joelhos a 90°."),
    ("Stiff", "Pernas", "Com as pernas semi-estendidas, incline o tronco à frente com a barra."),
    ("Hack Squat", "Pernas", "Na máquina hack, agache empurrando a plataforma com as costas apoiadas."),
    ("Panturrilha no Smith", "Pernas", "No Smith, fique na ponta dos pés e eleve os calcanhares."),
    # Abdômen (5)
    ("Abdominal Crunch", "Abdômen", "Deite com joelhos flexionados e eleve o tronco contraindo o abdômen."),
    ("Prancha Frontal", "Abdômen", "Mantenha o corpo reto apoiado nos antebraços e ponta dos pés."),
    ("Abdominal Infra", "Abdômen", "Deite e eleve as pernas estendidas até 90°."),
    ("Russian Twist", "Abdômen", "Sentado com tronco inclinado, gire o tronco de um lado ao outro."),
    ("Abdominal na Polia", "Abdômen", "Ajoelhado na polia alta, flexione o tronco puxando o cabo para baixo."),
    # Glúteos (5)
    ("Hip Thrust", "Glúteos", "Apoie as costas no banco e empurre o quadril para cima com a barra."),
    ("Glúteo na Máquina", "Glúteos", "Na máquina, empurre a plataforma para trás com uma perna."),
    ("Elevação Pélvica", "Glúteos", "Deite no chão e eleve o quadril contraindo os glúteos."),
    ("Abdução de Quadril", "Glúteos", "Na máquina abdutora, abra as pernas contra a resistência."),
    ("Agachamento Sumô", "Glúteos", "Com pés afastados e pontas dos pés para fora, agache segurando um halter."),
]


def ler_env() -> dict:
    valores = {}
    arquivo = RAIZ / ".env"
    if arquivo.exists():
        for linha in arquivo.read_text(encoding="utf-8").splitlines():
            linha = linha.strip()
            if not linha or linha.startswith("#") or "=" not in linha:
                continue
            chave, _, valor = linha.partition("=")
            valores[chave.strip()] = valor.strip()
    return valores


def main():
    env = ler_env()
    base_url = (env.get("API_BASE_URL") or "http://127.0.0.1:8000").rstrip("/")
    admin_email = (env.get("ADMIN_EMAIL") or "admin").strip().lower()
    senha = env.get("ADMIN_INITIAL_PASSWORD") or ""
    if not senha:
        sys.exit("ADMIN_INITIAL_PASSWORD não encontrado no .env da raiz do projeto.")

    with httpx.Client(base_url=base_url, timeout=15.0) as cliente:
        resp = cliente.post("/auth/login", json={"email": admin_email, "password": senha})
        if resp.status_code != 200:
            sys.exit(f"Falha no login do ADMIN ({resp.status_code}): {resp.text[:200]}")
        token = resp.json().get("access_token")
        if not token:
            sys.exit("Login OK, mas a resposta não trouxe access_token.")
        headers = {"Authorization": f"Bearer {token}"}

        resp = cliente.get("/exercises", params={"includeArchived": "1"}, headers=headers)
        if resp.status_code != 200:
            sys.exit(f"Falha ao listar exercícios ({resp.status_code}): {resp.text[:200]}")
        existentes = resp.json()
        if isinstance(existentes, dict):
            existentes = existentes.get("items") or []
        nomes_globais = {e.get("name", "").strip().lower()
                         for e in existentes if e.get("ownerId") is None}

        criados, pulados, erros = 0, 0, 0
        for nome, grupo, descricao in CATALOGO:
            if nome.strip().lower() in nomes_globais:
                pulados += 1
                continue
            corpo = {"name": nome, "muscleGroup": grupo, "description": descricao}
            resp = cliente.post("/exercises", json=corpo, headers=headers)
            if resp.status_code in (200, 201):
                criados += 1
                print(f"  criado: {nome} ({grupo})")
            else:
                erros += 1
                print(f"  ERRO ({resp.status_code}) em {nome}: {resp.text[:150]}")

    print()
    print(f"Pronto. {criados} criado(s), {pulados} já existente(s) pulado(s), {erros} erro(s).")


if __name__ == "__main__":
    main()