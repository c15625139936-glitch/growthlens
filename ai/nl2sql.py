"""NL2SQL：双引擎。

engine = "rule"（默认）：规则编译器，确定性、零成本、无外部依赖。
engine = "llm"：调用大模型，处理规则覆盖不到的长尾问题。
engine = "auto"：先规则，编译不出再降级到 LLM。

三段式不变：识别问题该不该答 → 生成 SQL → 执行前校验。
关键设计：模型只看指标语义层和表结构，不看真实数据；生成的 SQL 必须过 guard。
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

import psycopg
import yaml

from ai.compiler import compile_sql
from ai.guard import enforce_limit, guard, guard_question

METRICS_PATH = Path(__file__).parent.parent / "metrics" / "metrics.yaml"
ENV_PATH = Path(__file__).parent.parent / ".env"


def load_env() -> None:
    """读项目根的 .env，不改动已存在的环境变量。

    不用 python-dotenv，是因为这一层要能在「只装了 psycopg 的新环境」里跑起来。
    """
    if not ENV_PATH.exists():
        return
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def clean_sql(text: str) -> str:
    """模型爱加解释、加 markdown、加分号，这里统一削干净。"""
    t = (text or "").strip()
    t = re.sub(r"^```(?:sql|postgresql)?", "", t, flags=re.I).strip()
    t = t.rstrip("`").strip()
    m = re.search(r"(?is)\b(select|with)\b", t)
    if m:
        t = t[m.start():]
    return t.rstrip().rstrip(";").strip()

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
- ads.ads_channel_roi(channel, ..., cac, ltv, roi_pct, payback_months)
- ads.ads_seat_expansion(invite_bucket, accounts, churn_rate, avg_health)
"""

SYSTEM_PROMPT = """你是增长分析助手。根据用户问题生成一条 PostgreSQL 只读查询。

硬约束：
1. 只能输出一条 SELECT，不能有分号结尾，不能有写操作。
2. 只能使用允许清单中的表。
3. 指标口径必须严格使用下方「指标定义」中的公式，不得自行发明。
4. 时间字段 ts 为 timestamptz；按月统计用 date_trunc('month', ts)。
5. 判断「上个月」「这个月」时，请以 (select max(ts) from dwd.dwd_event_detail) 为基准，
   不要用 now()——数据是历史快照，用 now() 会永远查出 0 行。
6. 结果列名用英文小写下划线。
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
        terms = [m["name"], m.get("label", ""), *m.get("synonyms", [])]
        score = sum(1 for t in terms if t and t.lower() in q)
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


def generate_llm(question: str) -> tuple[str, list[dict]]:
    """调用大模型生成 SQL。需要 LLM_API_KEY，否则抛错由上层降级。

    只要服务端兼容 OpenAI 协议，换 base_url + model 就能换供应商：
      火山方舟  https://ark.cn-beijing.volces.com/api/v3   doubao-...
      深度求索  https://api.deepseek.com                   deepseek-chat
      通义      https://dashscope.aliyuncs.com/compatible-mode/v1  qwen-plus
    """
    load_env()
    api_key = os.getenv("LLM_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "未配置 LLM_API_KEY。把 key 写进项目根的 .env：LLM_API_KEY=... "
            "（可同时设 LLM_BASE_URL 与 LLM_MODEL）")

    from openai import OpenAI

    hits = recall(question, load_metrics())
    client = OpenAI(
        base_url=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"),
        api_key=api_key,
        timeout=float(os.getenv("LLM_TIMEOUT", "30")),
        max_retries=int(os.getenv("LLM_RETRIES", "1")),
    )
    resp = client.chat.completions.create(
        model=os.getenv("LLM_MODEL", "gpt-4o-mini"),
        messages=[{"role": "user", "content": build_prompt(question, hits)}],
        temperature=0,
    )
    return clean_sql(resp.choices[0].message.content or ""), hits


def _execute(sql: str) -> dict:
    dsn = os.getenv("DATABASE_URL", "postgresql://postgres:gl@localhost:5432/growthlens")
    with psycopg.connect(dsn) as conn:
        cur = conn.execute(sql)
        cols = [d.name for d in cur.description]
        rows = cur.fetchall()
    return {"ok": True, "sql": sql, "columns": cols,
            "rows": [[float(v) if hasattr(v, "as_integer_ratio") and not isinstance(v, bool) else v
                      for v in r] for r in rows]}


def ask(question: str, engine: str | None = None) -> dict:
    load_env()  # .env 里的 LLM_* 与 NL2SQL_ENGINE 要在这里就生效
    engine = (engine or os.getenv("NL2SQL_ENGINE") or "rule").strip().lower()
    if engine not in ("rule", "llm", "auto"):
        engine = "rule"

    # 第一段：这个问题该不该答
    ok, reason = guard_question(question)
    if not ok:
        return {"ok": False, "reason": reason, "sql": "", "engine": "question-guard"}

    sql, metric = None, ""
    used = "rule"

    if engine in ("rule", "auto"):
        sql, metric = compile_sql(question)

    if sql is None and engine in ("llm", "auto"):
        try:
            sql, hits = generate_llm(question)
            metric = ",".join(m["name"] for m in hits[:1])
            used = "llm"
        except Exception as exc:  # 没配 key 或网络异常，统一降级
            return {"ok": False, "reason": f"规则未覆盖且 LLM 不可用：{exc}",
                    "sql": "", "engine": "fallback"}
    elif sql is None:
        return {"ok": False, "reason": "问题超出当前口径范围，建议换一种问法",
                "sql": "", "engine": "rule"}

    # 第二段：SQL 能不能执行
    ok, reason = guard(sql)
    if not ok:
        return {"ok": False, "reason": reason, "sql": sql,
                "metric": metric, "engine": used}

    sql = enforce_limit(sql)
    try:
        out = _execute(sql)
    except Exception as exc:
        return {"ok": False, "reason": f"执行失败：{exc}", "sql": sql,
                "metric": metric, "engine": used}
    out.update({"metric": metric, "engine": used})
    return out


if __name__ == "__main__":
    import sys

    q = " ".join(sys.argv[1:]) or "各渠道试用转付费率，从高到低"
    print(json.dumps(ask(q), ensure_ascii=False, default=str, indent=2))