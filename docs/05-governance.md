# 数据治理：四个能自动跑的检查

治理不是写文档，是让错误在提交时就暴露。这里四件事全部脚本化。

## 1. 血缘：改表之前先知道会炸谁

```bash
python -m governance.lineage
```

解析 `sql/**/*.sql` 里的 `CREATE TABLE ... AS ... FROM/JOIN`，生成
`docs/lineage.md`：mermaid 依赖图 + 构建顺序 + 影响分析表。

当前 12 张表、10 条依赖、0 处异常。改 `dwd.dwd_event_detail` 的结构之前，
查一下影响表就知道有 6 张 ADS 表会跟着变。

`python -m governance.lineage --check` 只做检查不写文件，可以塞进 CI。

## 2. 口径唯一：一个名字只能有一种算法

```bash
python -m governance.metrics_audit
```

检查 `metrics/metrics.yaml`：

- 必填字段是否齐全（name / label / formula / tables / grain / owner）
- 指标名是否重复
- `tables` 是否指向血缘里真实存在的表
- **同义词是否跨指标冲突**（同一个词指向两个指标，是最隐蔽的口径事故）

当前 31 个指标、0 个错误、15 个提醒（缺 note）。

**提醒不阻塞**，它是一张口径债务清单。治理实务里 warn 就该长期存在，
每周清几条，而不是为了全绿去删规则。

## 3. 数据质量：13 条规则，blocker 一票否决

```bash
python -m quality.run_checks
```

分四类：唯一性、完整性、有效性、一致性。其中两条是踩坑换来的：

- `q_dwd_matches_ods`：防「建表失败但旧表还在」的静默故障
- `q_funnel_paid_le_trial`：付费人数不可能大于试用人数，跨表逻辑校验

## 4. 分级与脱敏：PII 不出 ODS

见 `docs/04-数据分级与脱敏.md`。落地方式是 ODS 保留明文、DWD 一律 md5 截断，
并用 `q_pii_no_plaintext` 规则守住：DWD 的 props 里出现 email/phone 字段即 blocker。

## 一句话总结

> 治理的验收标准不是「有没有文档」，而是「改错了会不会被拦住」。
> 血缘拦住改表、审计拦住重名口径、质量规则拦住脏数据、脱敏规则拦住 PII 外泄。