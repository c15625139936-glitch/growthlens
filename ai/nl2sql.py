"""NL2SQL：三段式。召回指标 → 生成 SQL → 执行前校验。

关键设计：模型只看指标语义层和表结构，不看真实数据；
生成的 SQL 必须过 guard，否则拒答。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import psycopg
import yaml

from ai.guard import enforce_limit, guard

METRICS_PATH = Path(__file__).parent.parent / "metrics" / "metrics.yaml"

SCHEMA_HINT = """
可用表与字段（只允许查询这些表）：
- dwd.dwd_event_detail(event_id, event_name, ts, user_id, account_id, product_id,
  channel, plan, session_id, feature_key, quota_pct, amount, pay_plan, sentiment, reason, country)
  event_name 取值：signup, trial_start, activation, feature_use, quota_hit,
  checkout_start, purchase, refund, cancel, page_view, invite_sent, feedback_submit
- dws.dws_user_day(user_id, account_id, product_id, channel, plan, d, use_cnt,
  feature_cnt, quota_hit_cnt, max_quota_pct, pay_amount)
- ads.ads_funnel(channel, signup_users, trial_users, activated_users, checkout_users,
  paid_users, signup_to_trial, trial_to_activation, activation_to_checkout, trial_to_paid)
- ads.ads_cohort_retention(cohort_month, month_no, users, cohort_size, retention)
- ads.ads_account_health(account_id, plan, channel, last_active, active_days_7d,
  feature_cnt_30d, max_quota_pct, quota_hit_cnt, health_score, health_band)
"""

SYSTEM_PROMPT = """你是增长分析助手。根据用户问题生成一条 PostgreSQL 只读查询。

硬约束：
1. 只能输出一条 SELECT，不能有分号结尾，不能有写操作。
2. 只能使用允许清单中的表。
3. 指标口径必须严格使用下方「指标定义」中的公式，不得自行发明。
4. 时间字段 ts 为 timestamptz；按月统计用 date_trunc('month', ts)。
5. 结果列名用英文小写下划线。
只输出 SQL，不要解释，不要 markdown 代码块。"""


def load_metrics() -> list[dict]:
    return yaml.safe_load(METRICS_PATH.read_text(encoding="utf-8"))


def recall(question: str, metrics: list[dict], k: int = 5) -> list[dict]:
    """极简召回：指标名、标签、同义词的子串命中打分。

    生产上换成向量检索；这里先用可以解释的方式跑通，
    也方便你回答「为什么召回错了」。
    """
    q = question.lower()
    scored = []
    for m in metrics:
        terms = [m["name"], m["label"], *m.get("synonyms", [])]
        score = sum(1 for t in terms if t.lower() in q)
        if score:
            scored.append((score, m))
    scored.sort(key=lambda x: -x[0])
    return [m for _, m in scored[:k]]


def build_prompt(question: str, hits: list[dict]) -> str:
    metric_block = json.dumps(
        [{k: m.get(k) for k in ("name", "label", "formula", "tables", "dimensions", "note")}
         for m in hits],
        ensure_ascii=False, indent=2,
    )
    return (
        f"{SYSTEM_PROMPT}\n\n{SCHEMA_HINT}\n\n"
        f"指标定义：\n{metric_block}\n\n用户问题：{question}\nSQL:"
    )


def generate(question: str) -> tuple[str, list[dict]]:
    from openai import OpenAI

    hits = recall(question, load_metrics())
    client = OpenAI(
        base_url=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"),
        api_key=os.getenv("LLM_API_KEY", ""),
    )
    resp = client.chat.completions.create(
        model=os.getenv("LLM_MODEL", "gpt-4o-mini"),
        messages=[{"role": "user", "content": build_prompt(question, hits)}],
        temperature=0,
    )
    sql = (resp.choices[0].message.content or "").strip()
    sql = sql.removeprefix("```sql").removeprefix("```").removesuffix("```").strip()
    return sql, hits


def ask(question: str) -> dict:
    sql, hits = generate(question)
    ok, reason = guard(sql)
    if not ok:
        return {"ok": False, "reason": reason, "sql": sql,
                "metrics": [m["name"] for m in hits]}
    sql = enforce_limit(sql)
    dsn = os.getenv("DATABASE_URL", "postgresql://postgres:gl@localhost:5432/growthlens")
    with psycopg.connect(dsn) as conn:
        cur = conn.execute(sql)
        cols = [d.name for d in cur.description]
        rows = cur.fetchall()
    return {"ok": True, "sql": sql, "columns": cols,
            "rows": rows, "metrics": [m["name"] for m in hits]}


if __name__ == "__main__":
    import sys

    q = " ".join(sys.argv[1:]) or "上个月各渠道试用转付费率，从高到低"
    print(json.dumps(ask(q), ensure_ascii=False, default=str, indent=2))