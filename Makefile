.PHONY: up down logs test-unit test-web test-integration test-stress test-e2e test-all

DATABASE_URL ?= postgresql://stockpulse:stockpulse_dev@127.0.0.1:5441/stockpulse

up:
	docker compose up --build -d

down:
	docker compose down -v

logs:
	docker compose logs -f

test-unit:
	cd apps/api && pytest tests/test_engine.py -v --cov=app/engine --cov-report=term-missing --cov-fail-under=85

test-web:
	cd apps/web && PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm test && npm run typecheck && npm run build

test-integration:
	cd apps/api && DATABASE_URL=$(DATABASE_URL) pytest tests/test_integration.py -v

test-stress:
	cd apps/api && DATABASE_URL=$(DATABASE_URL) pytest tests/test_stress.py -v

test-e2e:
	cd apps/web && npx playwright test --reporter=list

test-all: test-unit test-web test-integration test-stress test-e2e
