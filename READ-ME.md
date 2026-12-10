
# 🏋️ Gym Tracker

API desenvolvida em Python para gerenciamento e acompanhamento de treinos e exercícios físicos.

O projeto utiliza **FastAPI** para construção da API, **SQLAlchemy** para interação com o banco de dados e **Alembic** para gerenciamento de migrações.

## 🚀 Tecnologias

- Python
- FastAPI
- SQLAlchemy
- Alembic
- PostgreSQL
- Pydantic
- Uvicorn
- JWT

## 📋 Pré-requisitos

Antes de executar o projeto, certifique-se de possuir:

- Python 3.10 ou superior
- PostgreSQL
- Git
- pip

## ⚙️ Instalação

### 1. Clone o repositório

```bash
git clone https://github.com/malbleal/gym-tracker.git
```

### 2. Entre no diretório

```bash
cd gym-tracker
```

### 3. Crie um ambiente virtual

```bash
python -m venv venv
```

### 4. Ative o ambiente virtual

**Linux / macOS:**

```bash
source venv/bin/activate
```

**Windows:**

```bash
venv\Scripts\activate
```

### 5. Instale as dependências

```bash
pip install -r requirements.txt
```

## 🗄️ Banco de dados

O projeto utiliza PostgreSQL como banco de dados e SQLAlchemy para gerenciamento da persistência.

Para configurar:

1. Instale e inicie o PostgreSQL.
2. Crie um banco de dados para a aplicação.
3. Configure as variáveis de ambiente necessárias para a conexão.
4. Execute as migrações:

```bash
alembic upgrade head
```

## ▶️ Executando o projeto

Inicie a aplicação utilizando Uvicorn:

```bash
uvicorn modulo_principal:app --reload
```

> Substitua `modulo_principal` pelo caminho do módulo que contém a instância FastAPI.

## 📚 Documentação da API

Após iniciar o servidor, a documentação interativa estará disponível nos seguintes endereços:

- **Swagger UI:** http://127.0.0.1:8000/docs
- **ReDoc:** http://127.0.0.1:8000/redoc

## 📁 Estrutura do projeto

```text
gym-tracker/
│
├── app/                # Código-fonte da aplicação
├── migrations/         # Migrações do banco de dados
├── scripts/            # Scripts auxiliares
├── alembic.ini         # Configuração do Alembic
├── requirements.txt    # Dependências
└── README.md           # Documentação
```

## 🛠️ Melhorias futuras

- [ ] Documentação dos endpoints.
- [ ] Documentação dos modelos do banco de dados.
- [ ] Exemplos de requisições e respostas.
- [ ] Documentação da autenticação.
- [ ] Testes automatizados.

## 👨‍💻 Autor
Desenvolvido por [malbleal](https://github.com/malbleal).
