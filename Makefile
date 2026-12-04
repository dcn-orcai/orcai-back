.PHONY: up down test
up:
	docker compose up -d --build --wait
down:
	docker compose down
test:
	uv run pytest -q
