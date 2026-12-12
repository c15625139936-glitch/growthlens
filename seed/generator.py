"""事件生成器：一个用户一条时间线。

每条事件都尽量带上能产生分析结论的属性（channel / plan / feature_key /
quota_pct），否则后面做不动下钻。
"""
from __future__ import annotations

import random
import uuid
from datetime import datetime, timedelta

from faker import Faker

from seed import config as C

fake = Faker("zh_CN")


def _pick(mapping: dict[str, float]) -> str:
    keys = list(mapping.keys())
    weights = list(mapping.values())
    return random.choices(keys, weights=weights, k=1)[0]


def _ev(name: str, ts: datetime, user: dict, **props) -> dict:
    return {
        "event_id": str(uuid.uuid4()),
        "event_name": name,
        "ts": ts.isoformat(),
        "user_id": user["user_id"],
        "account_id": user["account_id"],
        "product_id": user["product_id"],
        "channel": user["channel"],
        "plan": user["plan"],
        # country 等用户级属性必须进 props，否则 DWD 提取不到会整列 NULL。
        # 这一条是踩过坑才加的：210 万事件里 0 个有 country。
        "props": {"country": user.get("country"), **props},
    }


def build_user(idx: int, t_min: datetime, t_max: datetime) -> list[dict]:
    # 注册时间偏后段：模拟产品在成长期，越近期新增越多
    span = (t_max - t_min).total_seconds()
    t0 = t_min + timedelta(seconds=span * (random.random() ** 0.6))

    channel = _pick(C.CHANNEL_MIX)
    user = {
        "user_id": f"u_{idx:07d}",
        "account_id": f"a_{idx:07d}",
        "product_id": random.choice(C.PRODUCTS),
        "channel": channel,
        "plan": "free",
        "country": "CN" if random.random() < 0.86 else "SG",
        "team_size": random.choice([1, 2, 3, 5, 8, 12, 20]),
    }
    # PII 明文只在 ODS 出现，DWD 会做 hash
    email = fake.email()
    phone = fake.phone_number()

    events: list[dict] = []

    for _ in range(random.randint(0, 3)):
        events.append(_ev("page_view", t0 - timedelta(minutes=random.randint(1, 90)),
                          user, page="pricing" if random.random() < 0.4 else "home"))

    events.append(_ev("signup", t0, user, email=email, phone=phone,
                      referrer=channel))

    if random.random() > C.TRIAL_START_RATE:
        return events

    t_trial = t0 + timedelta(hours=random.randint(1, 48))
    events.append(_ev("trial_start", t_trial, user, trial_days=14))

    activated = random.random() < C.ACTIVATION_RATE[channel]
    attempt = 0 if activated else random.randint(0, 3)
    n_use = random.randint(2, 10) if activated else attempt

    t = t_trial
    used_features: set[str] = set()
    for i in range(n_use):
        t = t + timedelta(hours=random.randint(2, 30))
        feat = random.choice(C.FEATURES[user["product_id"]])
        used_features.add(feat)
        events.append(_ev("feature_use", t, user, feature_key=feat,
                          quota_pct=round(min(1.0, (i + 1) / max(n_use, 1)), 2)))
        if activated and i == 2:
            events.append(_ev("activation", t, user,
                              features_used=len(used_features)))

    t_pay = t_trial + timedelta(days=random.randint(3, 13), hours=random.randint(0, 20))
    paid = activated and random.random() < C.PAID_RATE_AFTER_ACTIVATION[channel]
    if not paid:
        return events

    plan = _pick(C.PLAN_MIX)
    user["plan"] = plan
    events.append(_ev("checkout_start", t_pay - timedelta(minutes=random.randint(2, 40)),
                      user, plan=plan, amount=C.PLAN_PRICE[plan]))
    amount = C.PLAN_PRICE[plan]
    events.append(_ev("purchase", t_pay, user, amount=amount, plan=plan,
                      cycle="monthly"))

    if random.random() < C.REFUND_RATE:
        events.append(_ev("refund", t_pay + timedelta(days=random.randint(1, 7)),
                          user, amount=amount, reason=random.choice(
                              ["not_useful", "duplicate", "billing_error"])))
        return events

    # 团队席位：ToB 客户付费后会把同事拉进来。有人加入 → 切换成本上升 → 流失率下降，
    # 这条因果关系直接写进生成逻辑，否则第 2 周的「席位扩张」表只会得出同义反复。
    seats = max(user["team_size"] - 1, 0)
    joiners: list[tuple[int, datetime]] = []
    for m in range(min(seats, 8)):
        if random.random() < C.JOIN_RATE:
            joiners.append((m, t_pay + timedelta(days=random.randint(1, 45))))
    churn_mult = C.JOINER_CHURN_DISCOUNT if joiners else 1.0

    # 付费后按周活跃，逐周衰减；月流失概率命中则 cancel
    t_cursor = t_pay
    cancel_ts = None
    for week in range(1, 40):
        if random.random() < C.MONTHLY_CHURN / 4.3 * churn_mult:
            cancel_ts = t_cursor
            events.append(_ev("cancel", t_cursor,
                              user, reason=random.choice(
                                  ["budget", "low_usage", "switched"])))
            break
        t_cursor = t_pay + timedelta(weeks=week)
        if t_cursor > t_max:
            break
        active_weeks = max(0, int(random.gauss(4 - week * 0.08, 1)))
        for _ in range(active_weeks):
            feat = random.choice(C.FEATURES[user["product_id"]])
            qt = random.randint(5, 98)
            events.append(_ev("feature_use", t_cursor + timedelta(
                hours=random.randint(0, 100)), user, feature_key=feat,
                quota_pct=qt / 100))
            if qt > 90:
                events.append(_ev("quota_hit", t_cursor + timedelta(
                    hours=random.randint(0, 100)), user, quota_pct=qt / 100))

    # 成员入场：每个 joiner 先有一条 invite_sent，再产生自己的使用行为。
    # 同 account_id、不同 user_id —— 这才是「席位扩张」乃至整个 ToB 分析的数据基础。
    limit_ts = cancel_ts or t_max
    for m, join_ts in joiners:
        if join_ts > limit_ts:
            continue
        events.append(_ev("invite_sent",
                          join_ts - timedelta(days=random.randint(1, 3)),
                          user, invitee_role=random.choice(["editor", "viewer"])))
        member = dict(user, user_id=f'{user["user_id"]}_m{m}')
        feat_pool = C.FEATURES[user["product_id"]]
        for w in range(1, 40):
            mt = join_ts + timedelta(weeks=w)
            if mt > limit_ts:
                break
            if random.random() < 0.7:
                events.append(_ev("feature_use",
                                  mt + timedelta(hours=random.randint(0, 60)),
                                  member, feature_key=random.choice(feat_pool),
                                  quota_pct=random.randint(10, 90) / 100))

    fb_ts = t_pay + timedelta(days=random.randint(7, 60))
    if fb_ts <= t_max and random.random() < C.FEEDBACK_RATE:
        events.append(_ev("feedback_submit", fb_ts, user,
                          sentiment=random.choice(
                              ["positive", "neutral", "negative"]),
                          text="导出速度有点慢" if random.random() < 0.5 else "整体好用"))
    return events


def build_all(users: int) -> list[dict]:
    t_min = datetime.fromisoformat(C.START_DATE)
    t_max = datetime.fromisoformat(C.END_DATE)
    out: list[dict] = []
    for i in range(users):
        out.extend(build_user(i, t_min, t_max))
    # 统一裁掉窗口外的事件：单条生成时的 +小时/+天 偏移可能越过 END_DATE，
    # 留着会触发 q_ts_not_future 这类及时性规则
    cutoff = t_max.isoformat()
    out = [e for e in out if e["ts"] <= cutoff]
    out.sort(key=lambda e: e["ts"])
    return out