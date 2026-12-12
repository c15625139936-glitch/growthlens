# 数据血缘

由 `python -m governance.lineage` 自动生成，改完 SQL 重跑一遍即可。

```mermaid
graph LR
  ads_ads_account_health["ads.ads_account_health"]:::ads
  ads_ads_channel_roi["ads.ads_channel_roi"]:::ads
  ads_ads_cohort_retention["ads.ads_cohort_retention"]:::ads
  ads_ads_funnel["ads.ads_funnel"]:::ads
  ads_ads_health_threshold_curve["ads.ads_health_threshold_curve"]:::ads
  ads_ads_rt_minute_pay["ads.ads_rt_minute_pay"]:::ads
  ads_ads_seat_expansion["ads.ads_seat_expansion"]:::ads
  dwd_dwd_event_detail["dwd.dwd_event_detail"]:::dwd
  dws_dws_user_day["dws.dws_user_day"]:::dws
  ods_ods_events["ods.ods_events"]:::ods
  stream_consumer_offset["stream.consumer_offset"]:::stream
  stream_late_events["stream.late_events"]:::stream
  dwd_dwd_event_detail --> ads_ads_account_health
  ads_ads_funnel --> ads_ads_channel_roi
  dwd_dwd_event_detail --> ads_ads_channel_roi
  dwd_dwd_event_detail --> ads_ads_cohort_retention
  dwd_dwd_event_detail --> ads_ads_funnel
  ads_ads_account_health --> ads_ads_health_threshold_curve
  ads_ads_account_health --> ads_ads_seat_expansion
  dwd_dwd_event_detail --> ads_ads_seat_expansion
  ods_ods_events --> dwd_dwd_event_detail
  dwd_dwd_event_detail --> dws_dws_user_day
  classDef ods fill:#eef4ff,stroke:#2563eb,color:#1e3a8a
  classDef dwd fill:#eef4ff,stroke:#2563eb,color:#1e3a8a
  classDef dws fill:#eef4ff,stroke:#2563eb,color:#1e3a8a
  classDef ads fill:#eef4ff,stroke:#2563eb,color:#1e3a8a
  classDef stream fill:#eef4ff,stroke:#2563eb,color:#1e3a8a
```

## 构建顺序

改表结构后按这个顺序重跑，避免下游读到旧数据。

1. `ads.ads_rt_minute_pay`
2. `ods.ods_events`
3. `stream.consumer_offset`
4. `stream.late_events`
5. `dwd.dwd_event_detail`
6. `ads.ads_account_health`
7. `ads.ads_cohort_retention`
8. `ads.ads_funnel`
9. `dws.dws_user_day`
10. `ads.ads_channel_roi`
11. `ads.ads_health_threshold_curve`
12. `ads.ads_seat_expansion`

## 影响分析

| 表 | 上游 | 直接下游 |
|---|---|---|
| `ads.ads_account_health` | `dwd.dwd_event_detail` | `ads.ads_health_threshold_curve`, `ads.ads_seat_expansion` |
| `ads.ads_channel_roi` | `ads.ads_funnel`, `dwd.dwd_event_detail` | — |
| `ads.ads_cohort_retention` | `dwd.dwd_event_detail` | — |
| `ads.ads_funnel` | `dwd.dwd_event_detail` | `ads.ads_channel_roi` |
| `ads.ads_health_threshold_curve` | `ads.ads_account_health` | — |
| `ads.ads_rt_minute_pay` | — | — |
| `ads.ads_seat_expansion` | `ads.ads_account_health`, `dwd.dwd_event_detail` | — |
| `dwd.dwd_event_detail` | `ods.ods_events` | `ads.ads_account_health`, `ads.ads_channel_roi`, `ads.ads_cohort_retention`, `ads.ads_funnel`, `ads.ads_seat_expansion`, `dws.dws_user_day` |
| `dws.dws_user_day` | `dwd.dwd_event_detail` | — |
| `ods.ods_events` | — | `dwd.dwd_event_detail` |
| `stream.consumer_offset` | — | — |
| `stream.late_events` | — | — |
