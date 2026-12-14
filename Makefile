# macOS 自带 GNU Make 3.81 不支持 .RECIPEPREFIX，这里用标准 tab 缩进
USERS ?= 5000
# 自动挑 venv：本机 .venv 优先，其次 .venv-local，最后系统 python3。
# 这样 make 不会因为忘了 activate 而跑到系统 Python 上。
PY ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,$(if $(wildcard .venv-local/bin/python),.venv-local/bin/python,python3))

.PHONY: ads all ask ask-llm audit audit-suggestions baseline check dashboard test db-init down dwd dws eval eval-blind eval-holdout eval-llm help install lineage pricing psql seed stream stream-demo stream-sql stream-up up verify

help:
	@echo "make up        起 Postgres / MinIO / Metabase"
	@echo "make install   安装 Python 依赖"
	@echo "make db-init   建库建表"
	@echo "make seed      造数（USERS=5000 约 3 万事件；USERS=300000 约 200 万）"
	@echo "make dwd       清洗到 DWD"
	@echo "make dws       汇总到 DWS"
	@echo "make ads       产出 ADS 结果表"
	@echo "make check     数仓自检 + 单测"
	@echo "make dashboard 启动看板 http://localhost:8501"
	@echo "make baseline  导出 docs/baseline.md 指标快照"
	@echo "make audit-suggestions  推荐问句编译体检"
	@echo "make pricing   定价压力测试（CAC / 毛利 / LTV）"
	@echo "make eval      跑 30 条评测集"
	@echo "make stream    实时链路：回放事件并和离线结果对账"
	@echo "make stream-demo  迟到事件演示（水位线 vs allowed lateness）"
	@echo "make lineage   生成数据血缘图 docs/lineage.md"
	@echo "make audit     指标口径审计"

up:
	docker compose up -d
	@echo "Metabase http://localhost:3000 | MinIO 控制台 http://localhost:9001"

down:
	docker compose down

psql:
	docker compose exec pg psql -U postgres -d growthlens

install:
	$(PY) -m pip install -r requirements.txt

db-init:
	$(PY) -m scripts.run_sql sql/ods/001_ods_events.sql

# 默认先 truncate：不截断会往旧数据上追加，跑两次得到双倍事件却毫无提示。
seed:
	$(PY) -m seed.main --users $(USERS) --truncate

dwd:
	$(PY) -m scripts.run_sql sql/dwd/001_dwd_event_detail.sql

dws:
	$(PY) -m scripts.run_sql sql/dws/001_dws_user_day.sql

ads:
	$(PY) -m scripts.run_sql sql/ads/001_ads_funnel.sql sql/ads/002_ads_cohort_retention.sql sql/ads/003_ads_account_health.sql sql/ads/004_ads_channel_roi.sql sql/ads/005_ads_seat_expansion.sql

all: db-init seed dwd dws ads

check:
	$(PY) -m quality.run_checks
	$(PY) -m unittest discover -s tests -v

# 只跑单测（不需要数据库），改代码时用这个
test:
	$(PY) -m unittest discover -s tests -v

baseline:
	$(PY) -m scripts.snapshot_baseline

audit-suggestions:
	$(PY) -m scripts.audit_suggestions

dashboard:
	$(PY) -m streamlit run dashboard/app.py

# 假设可覆盖：make pricing CHURN=0.04 CLIENTS=60
# 不传就用 pricing/model.py 里的默认值，避免 Makefile 和模型各存一份默认。
PRICING_ARGS = $(if $(CHURN),--churn $(CHURN),) $(if $(CLIENTS),--support-clients $(CLIENTS),)

pricing:
	$(PY) -m pricing.model $(PRICING_ARGS)

eval:
	$(PY) -m eval.run_eval

eval-blind:
	$(PY) -m eval.run_blind

eval-llm:
	$(PY) -m eval.run_blind --engine llm --verbose

eval-holdout:
	$(PY) -m eval.run_blind --engine llm --verbose --set holdout

verify:
	$(PY) -m eval.run_blind --engine llm --set verify --summary-only

ask:
	$(PY) -m ai.nl2sql "$(Q)"

ask-llm:
	NL2SQL_ENGINE=llm $(PY) -m ai.nl2sql "$(Q)"

stream:
	$(PY) -m scripts.run_sql sql/stream/001_stream_tables.sql
	$(PY) -m streams.consumer --reset --verify

stream-demo:
	$(PY) -m streams.lateness_demo

lineage:
	$(PY) -m governance.lineage

audit:
	$(PY) -m governance.metrics_audit

stream-up:
	docker compose -f docker-compose.stream.yml up -d

stream-sql:
	docker compose -f docker-compose.stream.yml exec jobmanager ./bin/sql-client.sh -f /opt/sql/01_minute_pay.sql
