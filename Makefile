.PHONY: env demo up down reset logs test-unit test-web test-db test-integration test-stress test-e2e test-all

# These tests wipe the database they run on, so it is one of their own. They refuse a name not ending in _test.
TEST_DATABASE_URL ?= postgresql://stockpulse:stockpulse_dev@127.0.0.1:5441/stockpulse_test

# Makes sure there is a .env with a private signing key. Nothing else in an existing one is changed.
env:
	@umask 077; test -f .env || { cp .env.example .env && echo "Created .env"; }
	@if ! grep -Eq '^JWT_SECRET=.{32,}' .env || grep -q '^JWT_SECRET=stockpulse-v2-dev' .env; then \
		umask 077; key=$$(openssl rand -hex 32) && test -n "$$key" && \
		{ grep -v '^JWT_SECRET=' .env; echo "JWT_SECRET=$$key"; } > .env.tmp && mv .env.tmp .env && \
		echo "Put a new random JWT_SECRET in .env"; \
	fi

demo: env
	AUTO_SEED=true docker compose up --build -d

up: env
	docker compose up --build -d

down: env
	docker compose down

# Also deletes the data
reset: env
	docker compose down -v

logs: env
	docker compose logs -f

test-unit:
	cd apps/api && pytest tests/test_engine.py tests/test_login_limiter.py -v --cov=app/engine --cov-report=term-missing --cov-fail-under=85

test-web:
	cd apps/web && PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm test && npm run typecheck && npm run build

test-db: env
	docker compose up -d --wait timescaledb
	docker compose exec -T timescaledb sh -c 'psql -U "$$POSTGRES_USER" -d stockpulse_test -c "" 2>/dev/null || createdb -U "$$POSTGRES_USER" stockpulse_test'

test-integration: test-db
	cd apps/api && DATABASE_URL=$(TEST_DATABASE_URL) pytest tests/test_integration.py tests/test_write_safety.py tests/test_purchasing.py -v

test-stress: test-db
	cd apps/api && DATABASE_URL=$(TEST_DATABASE_URL) pytest tests/test_stress.py -v

test-e2e:
	cd apps/web && npx playwright test --reporter=list

test-all: test-unit test-web test-integration test-stress test-e2e
