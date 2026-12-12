"""GrowthLens 本地看板：三张核心视图，不依赖 Docker。

启动：
    ./.venv/bin/python -m streamlit run dashboard/app.py

为什么不用 Metabase：镜像 650MB，国内拉取经常失败；
这个看板秒起，第 6 周卖给客户时换成 Next.js 或腾讯云 BI 即可。
"""
import os

import pandas as pd
import psycopg
import streamlit as st

DSN = os.getenv("DATABASE_URL", "postgresql://postgres:gl@localhost:5432/growthlens")

st.set_page_config(page_title="GrowthLens 增长透镜", layout="wide")


@st.cache_data(ttl=60)
def q(sql: str) -> pd.DataFrame:
    with psycopg.connect(DSN) as conn:
        cur = conn.execute(sql)
        cols = [d.name for d in cur.description]
        return pd.DataFrame(cur.fetchall(), columns=cols)


# ---------- 数据 ----------
funnel = q("select * from ads.ads_funnel order by trial_to_paid desc")
overall = q("""
    select sum(signup_users) signup, sum(trial_users) trial,
           sum(activated_users) activated, sum(paid_users) paid,
           round(sum(paid_users)::numeric / nullif(sum(trial_users),0), 4) rate
    from ads.ads_funnel
""").iloc[0]

health = q("""
    select health_band, count(*) cnt, round(avg(health_score)) avg_score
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
    plot = (
        funnel.set_index("channel")[["trial_to_paid"]]
        .mul(100)
        .rename(columns={"trial_to_paid": "转化率 %"})
    )
    st.bar_chart(plot, height=340, y_label="转化率 %", x_label="渠道")
    st.caption("这是北极星拆解指标：看到钱从哪条渠道进来最有效率。")

    table = funnel[
        ["channel", "signup_users", "trial_users", "activated_users",
         "paid_users", "trial_to_paid"]
    ].copy()
    table["转化率"] = (table.pop("trial_to_paid") * 100).round(2)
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
    st.line_chart(pivot.tail(6).T, height=380, y_label="留存率")
    st.caption(
        "横轴是注册后第几个月，每条线是一个注册月（只画最近 6 个月）。"
        "线应逐月递减；越靠后的线整体越高，说明产品在变好。"
    )

# ---------- 客户健康 ----------
with tab3:
    st.subheader("付费客户健康分布")
    hp = health.set_index("health_band")[["cnt"]].rename(columns={"cnt": "账号数"})
    st.bar_chart(hp, height=300, y_label="账号数", x_label="健康分段")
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