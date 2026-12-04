.PHONY: up down test prod-up prod-down prod-logs
PROD = docker compose -f compose.prod.yaml --env-file .env.prod

up:
	docker compose up -d --build --wait
down:
	docker compose down
test:
	uv run pytest -q

prod-up:
	$(PROD) up -d --build --wait
prod-down:
	$(PROD) down
prod-logs:
	$(PROD) logs -f --tail 100
