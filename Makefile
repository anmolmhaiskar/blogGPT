.PHONY: help install db-up db-down migrate backend frontend dev lint format test db-test-create test-pg hooks check-db-env

# Load the developer's local settings (POSTGRES_* etc.). Defaults live in .env.example.
# The leading "-" means: don't fail if the file doesn't exist yet.
-include .env

# Postgres test DB, built from the same POSTGRES_* values docker-compose uses.
# Override: make test-pg TEST_DATABASE_URL=...
TEST_DB_NAME ?= $(POSTGRES_DB)_test
TEST_DATABASE_URL ?= postgresql+asyncpg://$(POSTGRES_USER):$(POSTGRES_PASSWORD)@localhost:$(POSTGRES_PORT)/$(TEST_DB_NAME)

help:
	@echo "install   - install backend + frontend deps and git hooks"
	@echo "db-up     - start Postgres (docker)"
	@echo "db-down   - stop Postgres"
	@echo "migrate   - run Alembic migrations"
	@echo "backend   - run FastAPI dev server (:8000)"
	@echo "frontend  - run Vite dev server (:5173)"
	@echo "dev       - run backend + frontend together"
	@echo "lint      - lint backend + frontend"
	@echo "format    - auto-format backend + frontend"
	@echo "test      - run backend tests (SQLite in memory)"
	@echo "db-test-create - create the convogpt_test database (once)"
	@echo "test-pg   - run backend tests on SQLite and Postgres"

install:
	cd backend && uv sync
	cd frontend && pnpm install
	uvx pre-commit install

db-up:
	docker compose up -d db

db-down:
	docker compose down

migrate:
	cd backend && uv run alembic upgrade head

backend:
	cd backend && uv run uvicorn app.main:app --reload --port 8000

frontend:
	cd frontend && pnpm dev

dev:
	$(MAKE) -j2 backend frontend

lint:
	cd backend && uv run ruff check . && uv run ruff format --check . && uv run mypy app
	cd frontend && pnpm lint

format:
	cd backend && uv run ruff check --fix . && uv run ruff format .
	cd frontend && pnpm format

test:
	cd backend && uv run pytest

# Fail early with a clear message if POSTGRES_* aren't set (no .env yet).
check-db-env:
	@test -n "$(POSTGRES_USER)" -a -n "$(POSTGRES_PASSWORD)" -a -n "$(POSTGRES_DB)" -a -n "$(POSTGRES_PORT)" \
		|| { echo "POSTGRES_USER/PASSWORD/DB/PORT not set. Run: cp .env.example .env"; exit 1; }

# One-time: create an empty Postgres database for tests (inside the Docker container).
db-test-create: check-db-env
	docker compose exec db createdb -U $(POSTGRES_USER) $(TEST_DB_NAME)

# Run tests on SQLite AND Postgres (proves the code isn't tied to one database).
test-pg: check-db-env
	cd backend && TEST_DATABASE_URL=$(TEST_DATABASE_URL) uv run pytest

hooks:
	uvx pre-commit run --all-files
