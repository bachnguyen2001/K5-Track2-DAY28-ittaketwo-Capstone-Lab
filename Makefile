# Tên mục tiêu bắt buộc: models, up, test, verify, stop, status (docs/SERVICES.md).
# Windows: chạy trong Git Bash/WSL có `make` (vd `scoop install make` hoặc `choco install make`).
SHELL := /bin/bash
PROFILES ?= core data agents observability ui
COMPOSE := docker compose $(foreach p,$(PROFILES),--profile $(p))
PY ?= python3
EMBED_MODEL ?= sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2

.PHONY: help init-env models seed up litellm-keys test verify stop down status logs dev-backend dev-frontend unit

help:
	@grep -E '^[a-z-]+:.*?##' $(MAKEFILE_LIST) | awk -F':.*?## ' '{printf "  %-14s %s\n", $$1, $$2}'

init-env: ## Sinh .env + .secrets/ (không ghi đè .env đã có)
	$(PY) scripts/init_env.py

models: ## Tải mô hình embedding 384 chiều vào ./models/embed (một lần)
	@test -d models/embed && echo "models/embed đã có" || ( \
	  $(PY) -m pip install -q "huggingface_hub>=0.24" && \
	  $(PY) -c "from huggingface_hub import snapshot_download; snapshot_download('$(EMBED_MODEL)', local_dir='models/embed', allow_patterns=['*.json','*.txt','*.model','*.safetensors','1_Pooling/*'])" )

seed: ## Sinh dữ liệu xác định và nạp vào Postgres
	$(PY) data/generator/generate.py --seed $${SEED:-28} --out data/seed/seed.sql
	$(COMPOSE) exec -T postgres psql -U postgres -d capstone -v ON_ERROR_STOP=1 < data/seed/seed.sql

up: ## Khởi động idempotent: compose up, chờ sẵn sàng, seed lần đầu, virtual key, chờ Gold công bố
	PROFILES="$(PROFILES)" $(PY) scripts/up.py

litellm-keys: ## Tạo virtual key có ngân sách cho từng service (ghi vào .env)
	$(PY) scripts/litellm_keys.py

test: ## Bộ chấp nhận 10 case (tests/acceptance)
	$(PY) tests/acceptance/run_acceptance.py

verify: ## Tự kiểm từng chặng CP1–CP7, ghi evidence/cpN-*.txt
	$(PY) scripts/verify.py

unit: ## Unit test khung (không cần Docker)
	$(PY) -m pytest -q tests/unit && $(PY) -m pytest -q tests/unit_pipeline

stop: ## Dừng container (giữ volume)
	$(COMPOSE) stop

down: ## Xóa container + volume (máy trống)
	$(COMPOSE) down -v

status: ## Trạng thái container
	$(COMPOSE) ps

logs:
	$(COMPOSE) logs -f --tail=100

dev-backend: ## Chạy agent-api cục bộ (AGENT_MODE=stub) ở 127.0.0.1:28101
	cd services/agent-api && PYTHONPATH=../common AGENT_MODE=stub $(PY) -m uvicorn app.main:app --reload --env-file ../../.env --host 127.0.0.1 --port 28101

dev-frontend: ## Chạy frontend Vite ở http://localhost:5173 (proxy /api -> 28101)
	cd frontend && npm install && npm run dev
