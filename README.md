# ConvoGPT

An agentic chatbot with a ChatGPT-style UI.

| Layer    | Stack                                                       |
| -------- | ----------------------------------------------------------- |
| Backend  | FastAPI · LangGraph · OpenAI · SQLAlchemy (async) · Alembic |
| Database | Postgres 17 (Docker)                                        |
| Frontend | React · Vite · TypeScript · Tailwind CSS                    |
| Tooling  | uv · pnpm · ruff · mypy · eslint · prettier · pre-commit    |

## Quick start

Prerequisites: `uv`, `pnpm`, Docker.

```bash
cp .env.example .env        # then set OPENAI_API_KEY
make install                # backend + frontend deps, git hooks
make db-up                  # start Postgres
make migrate                # apply DB migrations
make dev                    # API on :8000, UI on :5173
```

- API docs: http://localhost:8000/docs
- UI: http://localhost:5173 (Vite proxies `/api` to the backend)

Prod-like run of the full stack in containers: `docker compose --profile full up --build` (UI on :8080).

## Layout

```
backend/app/
  core/       settings, logging, error handlers
  api/        routes (health, chat SSE, conversations) + dependencies
  agent/      LangGraph graph, tools, prompts
  db/         async engine/session, ORM models
  schemas/    Pydantic request/response models
  services/   business logic
frontend/src/
  api/        fetch + SSE client
  components/ Sidebar, ChatWindow, MessageBubble, Composer
  hooks/      useChat (streaming state)
  types/      shared TS types
```

## Common commands

`make lint` · `make format` · `make test` · `make hooks` (run all pre-commit hooks)
