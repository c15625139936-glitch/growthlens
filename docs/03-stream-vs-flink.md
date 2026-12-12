# 实时链路：Python 实现 vs Flink SQL

同一个需求（分钟级付费聚合），两种实现对照。Python 版能真跑、能对账；
Flink 版是面试和生产环境要用的形态，语义一一对应。

## 一、概念对照

| 流式概念 | Flink SQL 写法 | 本项目 Python 实现 |
|---|---|---|
| 数据源 | `CREATE TABLE src_events ... 'connector'='kafka'` | 轮询 `ods.ods_events`，`id > last_id` |
| 消费位点 | consumer group 自动提交 offset | `stream.consumer_offset.last_id` |
| 事件时间 | `WATERMARK FOR ts AS ts - INTERVAL '5' SECOND` | `watermark = max_ts - 5s` |
| 滚动窗口 | `TUMBLE(ts, INTERVAL '1' MINUTE)` | `ts.replace(second=0)` 分桶 |
| 窗口触发 | 水位线越过窗口结尾 | `w_start + 60s <= watermark` |
| 迟到容忍 | `allowed lateness` | `MinuteAggregator.lateness` |
| 结果输出 | JDBC sink 写入 `ads_rt_minute_pay` | 同表，`INSERT ... ON CONFLICT DO UPDATE` |
| 幂等 | 主键 `(w_start, plan)` | 同一主键，UPSERT 累加 |

## 二、为什么本地不用 Flink

Docker 拉镜像不稳定（Metabase 650MB 层写盘失败过两次），而 Flink 需要
JobManager + TaskManager + Kafka 三个容器起步。为了讲清窗口和水位线，
付这个代价不划算。

更重要的判断：**面试官不会问「你 Flink 装成功了吗」，会问「上游乱序你怎么处理」。**
能回答后者的人，换成阿里云 Oceanus 只需要半天；只会点部署的人，答不上来。

## 三、Flink 版本怎么跑（有 Docker 时）

```bash
make stream-up    # redpanda + flink jobmanager/taskmanager
make stream-sql   # 提交 streams/sql/01_minute_pay.sql
```

提交前需要把 `flink-sql-connector-kafka` 的 jar 放进 `streams/jars/`。

## 四、三个必须能讲清的点

**1. 水位线是「进度承诺」，不是「当前时间」**
`watermark = 见过的最晚事件时间 - 5 秒`。它表示：我确信 5 秒以前的数据已经到齐了。
用当前墙钟时间做水位线是错的——补数据跑历史时会全部判成迟到。

**2. 迟到不是异常，是常态**
手机离线缓存、客户端时钟漂移、消息重试，都会让事件晚到。
所以 `stream.late_events` 这张台账必须存在：它告诉你乱序有多严重，
也就是 `allowed lateness` 该设多大。

**3. 流批对账是唯一的验收标准**
`python -m streams.consumer --verify` 会把实时聚合总额和离线 `dwd` 口径对比。
两者不相等，说明窗口或去重逻辑有问题——这比看板好不好看重要得多。

## 五、当前实测结果

```
处理 141,517 条事件，用时 0.5s，263,284 条/秒
水位线停在 2026-11-29 22:57，关闭窗口 427 个

实时：427 个窗口   427 笔支付   GMV 373,673
离线：427 笔支付   GMV 373,673
迟到丢弃：0 条
结论：一致 ✅
```