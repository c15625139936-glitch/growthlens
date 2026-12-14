"""GrowthLens 本地看板：三张核心视图，不依赖 Docker。

启动：
    ./.venv/bin/python -m streamlit run dashboard/app.py

图表全部用 Altair 手写 spec：st.bar_chart 在部分版本会把单列数据渲染成
横向条并缩放数值（0.88 显示成 8800），轴语义不可控，不用于交付级看板。
"""
import os
import sys
from pathlib import Path

import altair as alt
import pandas as pd
import psycopg
import streamlit as st

# streamlit run 只把脚本目录加进 sys.path，项目根要手动补，
# 否则 import ai.nl2sql 会 ModuleNotFoundError。
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from ai.nl2sql import ask  # noqa: E402
from dashboard.suggestions import SUGGESTIONS  # noqa: E402
from seed.config import PLAN_PRICE  # noqa: E402

DSN = os.getenv("DATABASE_URL", "postgresql://postgres:gl@localhost:5432/growthlens")

st.set_page_config(page_title="GrowthLens 增长透镜", layout="wide")

BLUE = "#2563eb"


@st.cache_data(ttl=60)
def q(sql: str) -> pd.DataFrame:
    with psycopg.connect(DSN) as conn:
        cur = conn.execute(sql)
        cols = [d.name for d in cur.description]
        df = pd.DataFrame(cur.fetchall(), columns=cols)

    # Postgres 的 numeric 列回来是 Decimal，Altair 序列化不了，
    # Vega 渲染时还会把数值错误缩放（9.7 显示成 970）。
    # 在入口统一转 float64，字符串/日期列转换失败则原样保留。
    for c in df.columns:
        if df[c].dtype == object:
            try:
                df[c] = df[c].astype("float64")
            except (TypeError, ValueError):
                pass
    return df


# ---------- 数据 ----------
funnel = q("select * from ads.ads_funnel order by trial_to_paid desc")
overall = q("""
    select sum(signup_users) signup, sum(trial_users) trial,
           sum(activated_users) activated, sum(paid_users) paid,
           round(sum(paid_users)::numeric / nullif(sum(trial_users),0), 4) rate
    from ads.ads_funnel
""").iloc[0]

health = q("""
    select health_band as band, count(*) cnt
    from ads.ads_account_health
    where is_paid
    group by health_band
    order by cnt desc
""")

# 可挽回分 = 客单价 × 还能联系上的概率 × 离健康线的缺口。
#
# 三个因子各回答一个问题：这个人值多少钱 / 还联系得上吗 / 他病得多重。
# 前两版只有前两个因子，结果名单顶部全是「今天还在用、健康分 54」的 scale——
# 按价值算它们该排第一，但打过去只能说「看您用得不多」，对方回「我天天在用」。
# 缺口因子把它们压下去：健康分 54 只剩 16 分缺口，健康分 41 有 29 分。
#
# 排序第一关键字为什么不是套餐：套餐优先会让「沉默 29 天的 scale」压过
# 「今天还在用的 growth」，而前者一个月费 3,999 的客户只剩 133 元的期望值。
# 价格取自 seed.config，不在这里重复硬编码；健康线 70 与 sql/ads/003 的
# healthy 判定同源（有测试比对两处）。
HEALTH_LINE = 70
_PRICE_CASE = " ".join(f"when '{p}' then {v}" for p, v in PLAN_PRICE.items())

# 不带 limit：名额要在筛选之后才切，否则切到 growth 会拿到空表。
# risk + watch 且未沉默的付费客户只有几千行，全量拉回来不构成负担。
winnable_all = q(f"""
    select account_id, plan, health_score, days_silent, active_days_7d,
           feature_cnt_30d, last_active::date as last_active,
           round(
             (case plan {_PRICE_CASE} else 0 end)
             * (1 - least(days_silent, 30)::numeric / 30)
             * (greatest(0, {HEALTH_LINE} - health_score)::numeric / {HEALTH_LINE}),
             0
           ) as winnable
    from ads.ads_account_health
    where is_paid
      and health_band in ('risk', 'watch')
      and coalesce(is_silent, false) = false
    order by winnable desc, health_score asc, days_silent asc
""")

silent_paid = int(q("""
    select count(*) cnt from ads.ads_account_health
    where is_paid and coalesce(is_silent, false)
""").iloc[0, 0])

# 按套餐分组的沉默客户数，用于在表格下方按当前筛选展示
silent_by_plan = q("""
    select plan, count(*) cnt from ads.ads_account_health
    where is_paid and coalesce(is_silent, false)
    group by plan
""")

base_date = str(q("select max(ts) d from dwd.dwd_event_detail").iloc[0, 0])[:10]

# ---------- 页头 ----------
st.title("GrowthLens 增长透镜")
st.caption(f"数据基准日：{base_date}")

c1, c2, c3, c4 = st.columns(4)
c1.metric("注册用户", f"{int(overall['signup']):,}")
c2.metric("试用用户", f"{int(overall['trial']):,}")
c3.metric("付费用户", f"{int(overall['paid']):,}")
c4.metric("试用转付费率", f"{float(overall['rate']):.2%}")

tab1, tab2, tab3, tab4 = st.tabs(["渠道漏斗", "同期群留存", "客户健康", "智能问答"])

# ---------- 渠道漏斗 ----------
with tab1:
    st.subheader("各渠道试用转付费率")

    df = funnel[["channel", "trial_to_paid"]].copy()
    df["rate"] = (df.pop("trial_to_paid").astype("float64") * 100).round(2)

    chart = (
        alt.Chart(df)
        .mark_bar(color=BLUE, cornerRadiusTopLeft=3, cornerRadiusTopRight=3)
        .encode(
            x=alt.X("channel:N", sort="-y", title="渠道",
                    axis=alt.Axis(labelAngle=0)),
            y=alt.Y("rate:Q", title="试用转付费 %",
                    axis=alt.Axis(format=".1f", gridDash=[3, 3])),
            tooltip=[alt.Tooltip("channel:N", title="渠道"),
                     alt.Tooltip("rate:Q", title="转化率 %", format=".2f")],
        )
        .properties(width="container", height=300)
    )
    st.altair_chart(chart)
    st.caption("这是北极星拆解指标：看到钱从哪条渠道进来最有效率。")

    table = funnel[
        ["channel", "signup_users", "trial_users", "activated_users",
         "paid_users", "trial_to_paid"]
    ].copy()
    table["转化率"] = (table.pop("trial_to_paid").astype("float64") * 100).round(2)
    st.dataframe(
        table,
        width="stretch",
        hide_index=True,
        column_config={
            "channel": "渠道",
            "signup_users": "注册",
            "trial_users": "试用",
            "activated_users": "激活",
            "paid_users": "付费",
            "转化率": st.column_config.NumberColumn("试用转付费 %", format="%.2f"),
        },
    )
    st.info(
        "读法：referral 转化率是 ads 的十倍以上，"
        "把预算从广告挪向推荐激励，边际回报更高——这就是给客户的第一个动作建议。"
    )

# ---------- 同期群留存 ----------
with tab2:
    st.subheader("注册月同期群留存")
    cohort = q("select * from ads.ads_cohort_retention")
    pivot = cohort.pivot_table(
        index="cohort_month", columns="month_no", values="retention"
    )
    recent = pivot.tail(6)
    long = (
        recent.T.reset_index()
        .melt(id_vars="month_no", var_name="cohort", value_name="retention")
    )
    long["retention"] = long["retention"].astype("float64")
    long["cohort"] = long["cohort"].astype(str).str.slice(0, 7)
    long["month_no"] = long["month_no"].astype(int)

    line = (
        alt.Chart(long)
        .mark_line(point=alt.OverlayMarkDef(size=45), strokeWidth=2)
        .encode(
            x=alt.X("month_no:O", title="注册后第几个月",
                    axis=alt.Axis(labelAngle=0)),
            y=alt.Y("retention:Q", title="留存率",
                    axis=alt.Axis(format=".0%", gridDash=[3, 3])),
            color=alt.Color("cohort:N", title="注册月",
                            scale=alt.Scale(scheme="blues")),
            tooltip=[alt.Tooltip("cohort:N", title="注册月"),
                     alt.Tooltip("month_no:O", title="第 N 月"),
                     alt.Tooltip("retention:Q", title="留存", format=".1%")],
        )
        .properties(width="container", height=360)
    )
    st.altair_chart(line)
    st.caption(
        "横轴是注册后第几个月，每条线是一个注册月（只画最近 6 个月）。"
        "线应逐月递减；越靠后的线整体越高，说明产品在变好。"
    )

# ---------- 客户健康 ----------
with tab3:
    st.subheader("付费客户健康分布")
    order = ["healthy", "watch", "risk", "churned"]
    health["band"] = pd.Categorical(health["band"], categories=order, ordered=True)
    health = health.sort_values("band")

    bar = (
        alt.Chart(health)
        .mark_bar(color=BLUE, cornerRadiusTopRight=3, cornerRadiusBottomRight=3)
        .encode(
            y=alt.Y("band:N", title="健康分段", sort=order),
            x=alt.X("cnt:Q", title="账号数"),
            tooltip=[alt.Tooltip("band:N", title="分段"),
                     alt.Tooltip("cnt:Q", title="账号数", format=",")],
        )
        .properties(width="container", height=220)
    )
    st.altair_chart(bar)
    st.caption("risk 与 watch 段就是运营每天要看的两张名单。")

    st.markdown(
        f"**可挽回名单**：近 30 天内仍有行为的付费客户，共 {len(winnable_all):,} 个，"
        f"按「客单价 × 还能联系上的概率 × 离健康线的缺口」排序。"
        f"同样是今天在用的 scale，健康分 41 值 1,657，健康分 54 只值 914——后者的病还没那么重。"
        f"另有 {silent_paid:,} 个付费账号沉默超过 30 天，已单独标记，不占名额。"
    )

    # scale 只有 400 多个客户，但单价是 growth 的三倍，按价值排会占满前 20。
    # 这不是 bug，是 ARR 优先的正常结果；但不能让运营想看增长档时无从下手。
    plan_options = ["全部"] + [
        p for p in ("scale", "growth", "starter")
        if p in set(winnable_all["plan"].astype(str))
    ]
    picked = st.selectbox(
        "套餐筛选",
        plan_options,
        index=0,
        help="默认按价值排序，scale 会占满前 20；切到某一档只看该档的名单",
    )
    risk_list = (
        winnable_all if picked == "全部"
        else winnable_all[winnable_all["plan"] == picked]
    ).head(20)

    if risk_list.empty:
        st.info("当前没有可挽回客户：该套餐下的 risk 与 watch 账号都已沉默超过 30 天。")
    else:
        st.dataframe(
            risk_list,
            width="stretch",
            hide_index=True,
            column_config={
                "account_id": "账号",
                "plan": "套餐",
                "winnable": st.column_config.NumberColumn("可挽回分", format="%d"),
                "health_score": st.column_config.NumberColumn("健康分", format="%d"),
                "days_silent": st.column_config.NumberColumn("距今天数", format="%d"),
                "active_days_7d": "近7天活跃",
                "feature_cnt_30d": "近30天功能数",
                "last_active": "最后活跃",
            },
        )
        st.info(
            "动作建议：从头往下打就是优先级。scale 且最近还在用的先打，"
            "客单最高、损失最疼；近 7 天活跃为 0 的走邮件而非电话，别浪费人力。"
        )

    if picked == "全部":
        silent_now = silent_paid
    else:
        _row = silent_by_plan.loc[silent_by_plan["plan"] == picked]
        silent_now = int(_row["cnt"].iloc[0]) if not _row.empty else 0
    st.caption(
        f"当前筛选（{picked}）下有 {silent_now:,} 个沉默客户"
        f"（付费但超过 30 天无任何行为），不占上方可挽回名额。"
    )

# ---------- 智能问答 ----------
with tab4:
    st.subheader("用中文直接问数据")
    st.caption(
        "推荐问句走规则编译（确定性、毫秒级、零成本），点一下就有答案；"
        "自己输入的自由问法交给大模型兜底。所有 SQL 都要过五道闸才会执行。"
    )

    if "qa_input" not in st.session_state:
        st.session_state["qa_input"] = ""

    st.markdown("**从推荐问句开始**")
    st.caption("这些问句都过了编译体检，点了必定有结果。自己输入的说法越口语，越依赖模型。")
    for g in SUGGESTIONS:
        st.caption(f"{g['group']} · {g['role']}")
        # 一行两个：四个并排时「各渠道试用转付费率，从高到低」会被截成
        # 「各渠道试用转付费率…」，用户看不出这条到底问什么。
        for row in range(0, len(g["items"]), 2):
            cols = st.columns(2)
            for j, it in enumerate(g["items"][row:row + 2]):
                if cols[j].button(it["q"], key=f"sug-{g['group']}-{row + j}",
                                  width="stretch"):
                    st.session_state["qa_input"] = it["q"]
                    st.rerun()

    question = st.text_input(
        "或者自己输入",
        key="qa_input",
        placeholder="例如：按产品看试用人数",
    )

    if question:
        with st.spinner("解析中…"):
            res = ask(question)
        if res.get("ok"):
            st.success(
                f"命中指标：{res.get('metric') or '—'}　引擎：{res.get('engine')}"
            )
            st.dataframe(
                pd.DataFrame(res["rows"], columns=res["columns"]),
                width="stretch",
                hide_index=True,
            )
            with st.expander("查看生成的 SQL"):
                st.code(res["sql"], language="sql")
        else:
            st.warning(f"拒答：{res.get('reason')}")
            st.caption("拒答优于答错——这是产品设计，不是故障。")

    st.divider()
    st.markdown("**评测结果（如实公开，含失败原因）**")
    st.dataframe(
        pd.DataFrame(
            [
                {"评测集": "同源 30 条", "准确率": "100%", "能对外说": "否",
                 "原因": "规则照着它写的，等于考前发答案"},
                {"评测集": "留出 20 条（冻结值）", "准确率": "70.0%", "能对外说": "是",
                 "原因": "修代码之前跑的唯一一次，未被决策影响"},
                {"评测集": "留出 20 条（开发集）", "准确率": "90.0%", "能对外说": "否",
                 "原因": "看完失败项再改的，已污染"},
                {"评测集": "盲测 15 条", "准确率": "86.7%", "能对外说": "否",
                 "原因": "同上"},
                {"评测集": "验证 15 条（一次性）", "准确率": "53.3%", "能对外说": "是",
                 "原因": "口语化程度最高，只跑一次，没据它改代码"},
            ]
        ),
        width="stretch",
        hide_index=True,
    )
    st.caption(
        "标准问法约 90%，自由口语 53.3%。差距全在语义召回——关键词匹配认不出"
        "「拉客花了多少钱」就是获客成本。所以产品上给推荐问句，"
        "把开放输入收敛到标准问法，而不是逼模型听懂所有说法。"
    )
