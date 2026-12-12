"""迟到事件演示：同样一批乱序数据，allowed lateness 取 0 与 120 秒的差别。

这是流式处理最容易被面试追问的一点：「上游乱序怎么办？」
答案不是「数据不会乱序」，而是用水位线定义什么时候算迟到，
用 allowed lateness 定义迟到多久还能修改已出的结果。

运行：
    python -m streams.lateness_demo

不写数据库，纯内存演示，方便逐行讲解。
"""
from __future__ import annotations

from datetime import datetime, timedelta

WINDOW = timedelta(seconds=60)
WATERMARK_DELAY = timedelta(seconds=5)

BASE = datetime(2026, 11, 1, 10, 0, 0)
# (事件 id, 事件时间, 金额, 说明)
EVENTS = [
    ("e1", BASE + timedelta(seconds=10), 299, "窗口 10:00"),
    ("e2", BASE + timedelta(seconds=20), 299, "窗口 10:00"),
    ("e3", BASE + timedelta(seconds=70), 1299, "窗口 10:01，水位线推到 10:01:05"),
    ("e4", BASE + timedelta(seconds=130), 3999, "窗口 10:02，水位线推到 10:02:05"),
    ("e5", BASE + timedelta(seconds=30), 1299, "迟到 65 秒，属 10:00 窗口"),
    ("e6", BASE + timedelta(seconds=300), 299, "窗口 10:05，水位线推到 10:04:55"),
    ("e7", BASE + timedelta(seconds=45), 3999, "迟到 235 秒，属 10:00 窗口"),
]


def run(allowed_lateness_sec: int) -> tuple[dict[str, int], list[str]]:
    """返回每个分钟窗口的最终金额，以及被丢弃的事件 id。"""
    allowed = timedelta(seconds=allowed_lateness_sec)
    open_windows: dict[datetime, int] = {}   # 尚未关闭的窗口
    emitted: dict[datetime, int] = {}        # 已输出的窗口（可被迟到数据修正）
    max_ts: datetime | None = None
    dropped: list[str] = []

    for eid, ts, amount, _ in EVENTS:
        w_start = ts.replace(second=0, microsecond=0)
        w_end = w_start + WINDOW
        wm = None if max_ts is None else max_ts - WATERMARK_DELAY

        if wm is not None and w_end <= wm:
            # 窗口已经关闭：看迟到幅度是否超过容忍范围
            overdue = (wm - w_end).total_seconds()
            if overdue > allowed_lateness_sec:
                dropped.append(eid)
            else:
                # 在容忍范围内，直接修正已输出的结果（这正是 allowed lateness 的价值）
                emitted[w_start] = emitted.get(w_start, 0) + amount
        else:
            open_windows[w_start] = open_windows.get(w_start, 0) + amount

        if max_ts is None or ts > max_ts:
            max_ts = ts

        # 水位线推进后，关闭不再等待的窗口
        wm = max_ts - WATERMARK_DELAY
        for w in list(open_windows):
            if w + WINDOW + allowed <= wm:
                emitted[w] = emitted.get(w, 0) + open_windows.pop(w)

    # 收尾：把还开着的窗口吐出去
    for w, v in open_windows.items():
        emitted[w] = emitted.get(w, 0) + v

    result = {f"{w:%H:%M}": v for w, v in sorted(emitted.items())}
    print(f"\nallowed lateness = {allowed_lateness_sec}s")
    for k, v in result.items():
        print(f"  {k} 窗口金额 {v:>6}")
    print(f"  丢弃迟到事件: {dropped or '无'}")
    return result, dropped


if __name__ == "__main__":
    truth: dict[str, int] = {}
    for _, ts, amount, _ in EVENTS:
        key = f"{ts.replace(second=0, microsecond=0):%H:%M}"
        truth[key] = truth.get(key, 0) + amount

    strict, dropped_strict = run(0)
    loose, dropped_loose = run(120)

    print("\n--- 对照 ---")
    print(f"正确答案        {truth}")
    print(f"不允许迟到      {strict}   丢弃 {dropped_strict}")
    print(f"允许迟到 120s   {loose}   丢弃 {dropped_loose}")
    print("\n读法：")
    print("  不允许迟到时，10:00 窗口只算到 598，少记了 e5 + e7 共 5,298 元。")
    print("  放宽到 120 秒后，e5（迟到 65 秒）被回补进去，10:00 窗口变成 1,897；")
    print("  e7 迟到 235 秒，超出容忍范围仍被丢弃——这就是「设多大」的取舍：")
    print("  设太小丢数据，设太大出结果慢、内存占用高。")