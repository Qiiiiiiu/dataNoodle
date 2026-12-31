.PHONY: sync migrate seed seed-stale seed-dup seed-drop backend frontend-install frontend test lint

sync:
	cd backend && uv sync --python 3.12

migrate:
	cd backend && uv run alembic upgrade head

seed:
	cd backend && uv run python ../scripts/seed_demo_lakehouse.py --scenario healthy

seed-stale:
	cd backend && uv run python ../scripts/seed_demo_lakehouse.py --scenario stale

seed-dup:
	cd backend && uv run python ../scripts/seed_demo_lakehouse.py --scenario duplicate_pk

seed-drop:
	cd backend && uv run python ../scripts/seed_demo_lakehouse.py --scenario business_drop

backend:
	cd backend && uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

frontend-install:
	cd frontend && npm install

frontend:
	cd frontend && npm run dev

test:
	cd backend && uv run pytest -v

lint:
	cd backend && uv run ruff check app tests ../scripts
