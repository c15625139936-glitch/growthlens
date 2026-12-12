"""GrowthLens 本地看板：三张核心视图，不依赖 Docker。

启动：
    ./.venv/bin/python -m streamlit run dashboard/app.py

图表全部用 Altair 手写 spec：st.bar_chart 在部分版本会把单列数据渲染成
横向条并缩放数值（0.88 显示成 8800），轴语义不可控，不用于交付级看板。
"""
import os

import altair as alt
import pandas as pd
import psycopg
import streamlit as st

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

risk_list = q("""
    select account_id, plan, health_score, active_days_7d, feature_cnt_30d,
           last_active::date as last_active
    from ads.ads_account_health
    where is_paid and health_band in ('risk', 'watch')
    order by case plan when 'scale' then 0 when 'growth' then 1
                       when 'starter' then 2 else 3 end,
             health_score asc
    limit 20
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

tab1, tab2, tab3 = st.tabs(["渠道漏斗", "同期群留存", "客户健康"])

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
        use_container_width=True,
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

    st.markdown("**优先触达名单**：按客单价排序，scale 客户排最前。")
    st.dataframe(
        risk_list,
        use_container_width=True,
        hide_index=True,
        column_config={
            "account_id": "账号",
            "plan": "套餐",
            "health_score": st.column_config.NumberColumn("健康分", format="%d"),
            "active_days_7d": "近7天活跃",
            "feature_cnt_30d": "近30天功能数",
            "last_active": "最后活跃",
        },
    )
    st.info(
        "动作建议：先打电话给 risk 段里 plan=scale 的客户，"
        "客单最高、挽回收益最大；watch 段用邮件批量推送新功能。"
    )