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

from functools import lru_cache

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

EVENT_ENUM_NOTE = """dwd.dwd_event_detail.event_name 只能取以下 12 个值之一，不得自造：
  signup, trial_start, activation, feature_use, quota_hit, checkout_start,
  purchase, refund, cancel, page_view, invite_sent, feedback_submit
注意：没有 'paid' / 'register' / 'pay' 这类写法；
付费是 purchase，注册是 signup，试用是 trial_start，激活是 activation。"""

SCHEMA_HINT = """
可用表与字段（只允许查询这些表，列名必须逐字匹配）：

【dwd.dwd_event_detail】以下列只属于这张表，不能用到别的表上：
  event_id, event_name, ts, user_id, account_id, product_id, channel, plan,
  session_id, feature_key, quota_pct, amount, pay_plan, sentiment, reason, country
  event_name 取值：signup, trial_start, activation, feature_use, quota_hit,
  checkout_start, purchase, refund, cancel, page_view, invite_sent, feedback_submit

【dws.dws_user_day】以下列只属于这张表：
  user_id, account_id, product_id, channel, plan, d, use_cnt, feature_cnt,
  quota_hit_cnt, max_quota_pct, pay_amount

【ads.ads_funnel】以下列只属于这张表：
  channel, signup_users, trial_users, activated_users, checkout_users, paid_users,
  signup_to_trial, trial_to_activation, activation_to_checkout, trial_to_paid

【ads.ads_cohort_retention】以下列只属于这张表：
  cohort_month, month_no, users, cohort_size, retention

【ads.ads_account_health】以下列只属于这张表：
  account_id, plan, channel, last_active, active_days_7d, feature_cnt_30d,
  max_quota_pct, quota_hit_cnt, health_score, health_band, days_silent, is_silent
  health_band 取值：healthy / watch / risk / churned
  days_silent 是距数据基准日的天数；is_silent 为真表示已沉默超过 30 天（没 cancel 但不再使用）

【ads.ads_channel_roi】以下列只属于这张表：
  channel, signup_users, paid_users, spend, net_revenue, arppu, cac, ltv,
  ltv_cac, payback_months, roi_pct

【ads.ads_seat_expansion】以下列只属于这张表：
  invite_bucket, accounts, avg_members, avg_health, churn_rate_pct,
  avg_revenue, total_revenue, revenue_share_pct

【ads.ads_health_threshold_curve】以下列只属于这张表：
  threshold, accounts, churners, caught_churners, false_alarms,
  recall_pct, precision_pct, f1_pct

跨表查询时，SELECT / WHERE / JOIN ON 里出现的每一列，都必须是它所属那张表的列；
不同表之间列名不通用（health_band 只在 account_health，invite_bucket 只在 seat_expansion，
churn_rate_pct 只在 seat_expansion）。
"""

SCHEMA_HINT = SCHEMA_HINT + "\n" + EVENT_ENUM_NOTE

@lru_cache(maxsize=1)
def _schema_map() -> dict[str, list[str]] | None:
    """从 information_schema 读真实列名。

    手写 schema 一定会过期（改了表忘了改 prompt），而模型编列名
    八成是因为 prompt 里的 schema 不全或不准。以库为准最省事。

    tables 不为空时只输出这些表。小模型的注意力有限，8 张表全列出来
    它会串行——把 health_band 用到阈值表上就是典型。给少而准，比给全更好。
    """
    from ai.guard import ALLOWED_TABLES

    dsn = os.getenv("DATABASE_URL", "postgresql://postgres:gl@localhost:5432/growthlens")
    try:
        with psycopg.connect(dsn) as conn:
            rows = conn.execute("""
                select table_schema || '.' || table_name as t,
                       column_name, data_type
                from information_schema.columns
                where table_schema in ('dwd', 'dws', 'ads')
                order by table_name, ordinal_position
            """).fetchall()
    except Exception:
        return None

    grouped: dict[str, list[str]] = {}
    for t, col, typ in rows:
        if t in ALLOWED_TABLES:
            grouped.setdefault(t, []).append(f"{col} {typ}")
    return grouped or None


def _render(grouped: dict[str, list[str]]) -> str:
    """一表一段地渲染，不用一行塞完。

    原来把 8 张表写成 8 行 `- table(col type, ...)`，模型看到的是
    一坨并列的列名，于是把 A 表的列用到 B 表上（invite_bucket 写进
    dwd 的 GROUP BY、health_band 写进阈值表）。分段 + 每段重复一遍
    「这些列只属于本表」，是最便宜的纠偏手段。
    """
    order = ["dwd.dwd_event_detail", *sorted(t for t in grouped if t != "dwd.dwd_event_detail")]
    lines = ["可用表与真实字段（只允许查询这些表，列名必须逐字匹配）："]
    for t in order:
        if t not in grouped:
            continue
        cols = ", ".join(grouped[t])
        lines.append(f"\n【{t}】以下列只属于这张表，不能用到别的表上：")
        lines.append(f"  {cols}")
    lines.append("")
    lines.append(
        "跨表查询时，SELECT / WHERE / JOIN ON 里出现的每一列，"
        "都必须是它所属那张表的列；不同表之间列名不通用。"
    )
    lines.append("")
    lines.append(EVENT_ENUM_NOTE)
    return "\n".join(lines)


def dynamic_schema(tables: set[str] | None = None) -> str:
    """按需输出表结构。

    tables 不为空时只输出这些表。小模型注意力有限，8 张表全列出来
    它会把列串到别的表上（把 health_band 用到阈值表就是典型），
    给少而准比给全更好。
    """
    grouped = _schema_map()
    if grouped is None:
        return SCHEMA_HINT
    if tables:
        picked = {k: v for k, v in grouped.items() if k in tables}
        if picked:
            grouped = picked
    return _render(grouped)


# 关键词 → 必选表。这张表同时生成 prompt 的第 9 条和 schema 选表结果，
# 保证「告诉模型用哪张表」和「真的把那张表结构给它」永远一致。
# 踩过的坑：prompt 里写了用 ads_health_threshold_curve，但 schema 按指标召回
# 反推表，问题用口语（「烧钱」「多久能收回来」）就召回不到，表根本不在 prompt 里，
# 模型只能退回 dwd 硬算——于是照着自己编。
TABLE_ROUTES: list[tuple[tuple[str, ...], str, str]] = [
    (("阈值", "预警线", "卡在多少", "多少分", "分界", "拦截线"),
     "ads.ads_health_threshold_curve",
     "问「阈值 / 预警线 / 卡在多少分合适」，用 ads.ads_health_threshold_curve，"
     "这一张表就是扫不同阈值后的召回率与精确率"),
    (("成本", "烧钱", "回本", "收回", "回收", "payback", "cac", "roi", "投产",
      "划算", "值不值", "投放效率"),
     "ads.ads_channel_roi",
     "问「获客成本 / 回收期 / 值不值」，用 ads.ads_channel_roi"),
    (("快不行", "不行了", "流失风险", "风险客户", "健康分", "健康度", "预警",
      "高价值", "优质客户", "大客户"),
     "ads.ads_account_health",
     "问「哪些客户要流失 / 快不行了 / 健康分多少 / 高价值客户特征」，"
     "用 ads.ads_account_health，health_band='risk' 即风险客户"),
    (("邀请", "席位", "拉人", "拉队友", "团队规模", "扩张", "同行", "同事"),
     "ads.ads_seat_expansion",
     "问「邀请队友 / 席位 / 团队规模对留存的影响」，用 ads.ads_seat_expansion"),
]


def route_tables(question: str) -> set[str]:
    """按问题关键词直接命中表，不依赖指标召回是否命中同义词。"""
    q = question.lower()
    return {t for kws, t, _ in TABLE_ROUTES if any(k in q for k in kws)}


SYSTEM_PROMPT = """你是增长分析助手。根据用户问题生成一条 PostgreSQL 只读查询。

硬约束：
1. 只能输出一条 SELECT，不能有分号结尾，不能有写操作。
2. 只能使用允许清单中的表。
3. 指标口径必须严格使用下方「指标定义」中的公式，不得自行发明。
4. 时间字段 ts 为 timestamptz；按月统计用 date_trunc('month', ts)。
5. 判断「上个月」「这个月」时，请以 (select max(ts) from dwd.dwd_event_detail) 为基准，
   不要用 now()——数据是历史快照，用 now() 会永远查出 0 行。
6. 结果列名用英文小写下划线。
7. 方言是 PostgreSQL，没有 DATEDIFF / IFNULL / DATEADD 这些 MySQL 函数；
   日期差用 (a::date - b::date)，空值兜底用 COALESCE。
8. 计算比率必须显式转小数，否则会得到 0：
   SUM(...) 返回 bigint，bigint / bigint 是整数除法，会截断成 0。
   写成 100.0 * a / nullif(b, 0) 或 a::numeric / nullif(b, 0)。
   输出列名带 rate / pct / ratio 的一律做小数转换。
9. 数据模型使用规则（违反会被判为答错）：
   - 按渠道 / 套餐 / 国家 / 产品看留存或转化，用 dwd.dwd_event_detail 现算；
     ads.ads_cohort_retention 只有注册月维度，没有 channel / plan 列。
   - 问「阈值 / 预警线 / 卡在多少分合适」，用 ads.ads_health_threshold_curve，
     这一张表就是扫不同阈值后的召回率与精确率。
   - 问「获客成本 / 回收期 / 值不值」，用 ads.ads_channel_roi。
   - 问「邀请队友 / 席位 / 团队规模对留存的影响」，用 ads.ads_seat_expansion。
   上面点名要用的表，结构一定已经给在下方 schema 里，不要退回去用 dwd 硬算：
   成本、回收期、阈值这类数不在事件明细里，硬算出来的必然是错的。
   - 判断「多久不来了 / 第几天流失」，用 dwd 按用户首次活跃日推算，
     不要假设表里有现成的天数列。
10. 只能使用下方 schema 里明确列出的列名。schema 里没有的列就是不存在，
    不要按常识补（例如自己补 gross_margin、paid_users 这类列）；
    表里若已有算好的结果列（如 payback_months、ltv_cac、roi_pct），直接用，不要重算。
11. 表名必须写全限定的 schema.table 形式：dwd.dwd_event_detail。
   不存在 dwd.event_detail，也不要用别名简写表名本身。
12. 时间窗用 (select max(ts) from dwd.dwd_event_detail) - INTERVAL '30 days' 这样的加法，
   不要写成 max(ts) > INTERVAL '30 days'（时间戳不能和间隔直接比较）。
13. 问「某批人里有多少最终做了另一件事」必须分两步：先用子查询圈出这批人，
    再用 IN / JOIN 去统计他们的后续行为。不要在同一个 WHERE 里既限定 A 事件
    又统计 B 事件——那样行里根本没有 B，聚合结果恒为 0。
14. 用两个时间边界夹区间时，下界必须明显早于上界；
    max(ts) - INTERVAL '1 month' 与 max(ts) - INTERVAL '30 days' 几乎是同一时刻，
    不能一起当上下界，否则区间为空、结果恒为 0。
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


def relevant_tables(hits: list[dict], question: str = "") -> set[str]:
    """选出这次要展示的表结构。

    三个来源取并集：
      1. 事件明细表——几乎每题都要，永远保留；
      2. 关键词路由表——问题里出现「烧钱 / 阈值 / 拉人」就必带对应 ADS 表；
      3. 指标召回反推的表。
    原来的 `sorted(picked)[:6]` 是 bug：按字母序排，dwd 排最后，
    命中表一多就把事件明细挤掉，模型于是开始编表名。
    """
    ordered = ["dwd.dwd_event_detail", *sorted(route_tables(question))]
    for m in hits:
        for t in (m.get("tables") or []):
            ordered.append(t)
    picked: list[str] = []
    for t in ordered:
        if t not in picked:
            picked.append(t)
    # 上限 6 张：小模型注意力有限，8 张全给会把列串到别的表上。
    # 事件明细与路由表排在前面，被裁掉的只会是末位召回表。
    return set(picked[:6])


def build_prompt(question: str, hits: list[dict]) -> str:
    metric_block = json.dumps(
        [{k: m.get(k) for k in ("name", "label", "formula", "tables", "dimensions", "note")}
         for m in hits],
        ensure_ascii=False, indent=2,
    )
    return (
        f"{SYSTEM_PROMPT}\n\n{dynamic_schema(relevant_tables(hits, question))}\n\n"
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
    if not api_key.isascii():
        # 常见踩坑：.env 里还留着「你的key」这种中文占位符。
        # 中文字节会被塞进 Authorization 头，httpx 报 'ascii' codec can't encode，
        # 报错完全看不出根因，所以在这里先拦下来说人话。
        raise RuntimeError(
            "LLM_API_KEY 里有非 ASCII 字符，多半是占位符没替换。"
            "请填 sk- 开头的真实 key，例如 LLM_API_KEY=sk-xxxxxxxx")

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


MAX_REPAIR = int(os.getenv("LLM_MAX_REPAIR", "2"))


def rule_confident(question: str, sql: str) -> bool:
    """规则命中不等于规则答对。这里检查「问题的意图」和「SQL 的结构」是否对得上。

    为什么需要这一层：规则引擎只会查「事实」，不会回答「决策」问题。
    问「健康分卡在多少合适」，它会给一张健康分分布表——语法没问题，
    但它答的不是被问的问题。这种时候必须让位给模型。

    代价要说清楚：放宽这个检查，规则覆盖率高、成本低，但答非所问变多；
    收紧，成本上升但更准。当前取的是「宁可多花一次模型调用，也别答错」。
    """
    q = question
    low = sql.lower()

    # 问「谁最多/哪个最好」，SQL 却没有排序 → 答非所问
    if re.search(r"最多|最少|最高|最低|排名|哪个|最不", q) and "order by" not in low:
        return False

    # 问「哪个月/按月/趋势」，SQL 却没按月聚合
    if re.search(r"哪个月|什么时候|每月|按月|趋势|走势", q) and "date_trunc" not in low:
        return False

    # 问「该定多少/多少合适」属于决策问题，规则只能查描述性事实
    if re.search(r"该定|多少合适|卡在|设成|怎么定|最优|建议", q) and "threshold" not in low:
        return False

    return True


def result_suspicious(rows, columns) -> str | None:
    """结果闸：SQL 跑通了，但答案可能是废的。

    最典型的一种：模型把 event_name 写成 'paid'，SUM 得到 0，
    NULLIF(0,0) 变成 NULL，整列 null 却返回 ok=true。
    运营看到会以为「这个渠道没数据」，实际是问错了事件名。
    """
    if not rows:
        return "查询返回 0 行，可能是时间窗或过滤条件写错"

    rate_hints = ("rate", "pct", "ratio", "percent", "占比", "率")
    for i, col in enumerate(columns):
        vals = [r[i] for r in rows]
        if all(v is None for v in vals):
            return f"结果列 {col} 全为 NULL，大概率是事件名或字段写错"
        nums = [v for v in vals if v is not None]
        if (nums and any(h in str(col).lower() for h in rate_hints)
                and all(v == 0 for v in nums)):
            # 比率全 0 几乎只有两种可能：分母真没数据，或整数除法截断。
            # 后者是 AI 写 SQL 的高频坑，宁可多问一次模型。
            return (f"比率列 {col} 全为 0，可能是整数除法截断"
                    f"（PostgreSQL 的 bigint/bigint 会得 0），需要显式转 numeric")
    return None


def _client():
    from openai import OpenAI

    return OpenAI(
        base_url=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"),
        api_key=os.getenv("LLM_API_KEY", ""),
        timeout=float(os.getenv("LLM_TIMEOUT", "30")),
        max_retries=int(os.getenv("LLM_RETRIES", "1")),
    )


def repair_llm(question: str, bad_sql: str, error: str) -> str:
    """把数据库的真实报错回喂给模型，让它自己改。

    小模型最容易编列名。比起在 prompt 里反复强调"不要编造"，
    给它看 Postgres 的原话更有效——这是 Text-to-SQL 的标准做法。
    """
    hits = recall(question, load_metrics())
    prompt = (
        f"{SYSTEM_PROMPT}\n\n{dynamic_schema(relevant_tables(hits, question))}\n\n"
        f"用户问题：{question}\n\n"
        f"你上一次生成的 SQL 执行失败了：\n{bad_sql}\n\n"
        f"数据库返回的错误：\n{error}\n\n"
        f"请只修正这个错误，重新输出一条可执行的 SQL，不要解释。"
    )
    resp = _client().chat.completions.create(
        model=os.getenv("LLM_MODEL", "gpt-4o-mini"),
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
    )
    return clean_sql(resp.choices[0].message.content or "")


def ask(question: str, engine: str | None = None, execute: bool = True) -> dict:
    load_env()  # .env 里的 LLM_* 与 NL2SQL_ENGINE 要在这里就生效
    engine = (engine or os.getenv("NL2SQL_ENGINE") or "rule").strip().lower()
    if engine not in ("rule", "llm", "auto"):
        engine = "rule"

    # 第一段：这个问题该不该答
    ok, reason = guard_question(question)
    if not ok:
        return {"ok": False, "reason": reason, "sql": "", "engine": "question-guard"}

    sql, metric, used = None, "", "rule"

    if engine in ("rule", "auto"):
        sql, metric = compile_sql(question)
        if sql and engine == "auto" and not rule_confident(question, sql):
            sql = None  # 规则答非所问，交给模型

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

    # 第二段：校验 → 执行 →（仅模型生成时）自修复
    repairs = 0

    # 离线模式：只校验不执行。评测判分看的是 SQL 结构，
    # 不该因为数据库没起来就整批判失败——那种「评测依赖环境」的坑很浪费时间。
    if not execute:
        ok, reason = guard(sql)
        if not ok:
            return {"ok": False, "reason": reason, "sql": sql, "metric": metric,
                    "engine": used, "repairs": 0}
        return {"ok": True, "sql": enforce_limit(sql), "columns": [], "rows": [],
                "metric": metric, "engine": used, "repairs": 0, "dry_run": True}
    while True:
        ok, reason = guard(sql)
        if not ok:
            return {"ok": False, "reason": reason, "sql": sql,
                    "metric": metric, "engine": used, "repairs": repairs}

        try:
            out = _execute(enforce_limit(sql))
            bad = result_suspicious(out["rows"], out["columns"])
            if bad and used == "llm" and repairs < MAX_REPAIR:
                repairs += 1
                try:
                    sql = repair_llm(question, sql, f"{bad}。请检查事件名与统计口径后重写。")
                    continue
                except Exception:
                    pass
            out.update({"metric": metric, "engine": used, "repairs": repairs})
            if bad:
                # 重写完还是废的：宁可拒答，也不要端上一张全 NULL 的表。
                # 全 NULL 在运营眼里长得像「这个渠道没数据」，会被当成结论用。
                return {"ok": False,
                        "reason": f"{bad}。已自动重写 {repairs} 次仍不可信，"
                                  f"建议换更强的模型或换一种问法",
                        "sql": sql, "metric": metric, "engine": used,
                        "repairs": repairs, "warning": bad}
            return out
        except Exception as exc:
            if used != "llm" or repairs >= MAX_REPAIR:
                return {"ok": False, "reason": f"执行失败：{exc}", "sql": sql,
                        "metric": metric, "engine": used, "repairs": repairs}
            repairs += 1
            try:
                sql = repair_llm(question, sql, str(exc))
            except Exception as rexc:
                return {"ok": False, "reason": f"自修复失败：{rexc}", "sql": sql,
                        "metric": metric, "engine": used, "repairs": repairs}


if __name__ == "__main__":
    import sys

    q = " ".join(sys.argv[1:]) or "各渠道试用转付费率，从高到低"
    print(json.dumps(ask(q), ensure_ascii=False, default=str, indent=2))