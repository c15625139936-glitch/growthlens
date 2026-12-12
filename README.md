# GrowthLens 增长透镜

面向 3-50 人 AI SaaS 与产业带代运营团队的增长数据台：把注册到续费的每一步变成可查的数，再用 AI 给出下一步动作。

这条仓库是《GrowthLens 六周落地手册》的可执行版本。手册讲为什么，仓库装怎么做。

## 六周进度

| 周次 | 目标 | 状态 |
|---|---|---|
| W1 | 数据底座：造数、ODS、DWD | 进行中 |
| W2 | 离线数仓与指标：DWS、ADS、指标字典 | 待开始 |
| W3 | 实时链路：Kafka、Flink、预警 | 待开始 |
| W4 | 治理与语义层：质量规则、血缘、脱敏 | 待开始 |
| W5 | AI 层与评测：双引擎 NL2SQL、五道闸、三套评测集 | 已完成（混合 80%） |
| W6 | 商业化：看板、定价页、试点 | 待开始 |

## 目录

```
growthlens/
├── docker-compose.yml        # 第 1 周：pg + minio + metabase
├── docker-compose.stream.yml # 第 3 周：redpanda + flink
├── Makefile                  # 常用命令入口
├── seed/                     # 造数：把结论埋进数据里
├── sql/                      # ods / dwd / dws / ads 分层
├── streams/                  # Kafka producer 与 Flink SQL
├── metrics/metrics.yaml      # 指标语义层
├── quality/                  # 数据质量规则与巡检
├── ai/                       # NL2SQL、校验闸、诊断 Agent
├── eval/                     # 三套评测集（同源/留出/盲测）与跑分
└── docs/                     # 项目定义、指标字典、选型说明
```

## 三分钟跑起来

前置：Docker、Docker Compose、Make、Python 3.11+。

```bash
cp .env.example .env
# Postgres 用本机已有的实例即可（macOS 常见），先建角色和库：
#   psql -d postgres -c "CREATE ROLE postgres LOGIN SUPERUSER PASSWORD 'gl';"
#   psql -d postgres -c "CREATE DATABASE growthlens OWNER postgres;"
make up            # 起 MinIO(9000) / Metabase(3000)
make install       # 装 Python 依赖
make db-init       # 建库表：ODS
make seed          # 造数，默认 5000 用户 / 约 3 万事件
make dwd           # 清洗：去重、脱敏、会话化
make check         # 跑一遍数仓自检
```

跑完看一眼板（不依赖 Docker，秒起）：

```bash
streamlit run dashboard/app.py
```

打开 http://localhost:8501 就是三张核心视图：渠道漏斗、同期群留存、客户健康。

## 造数的原则

不是随机生成，是**把结论埋进去**。渠道的激活率与付费率按真实业务常识设定（referral 最高、ads 最低），这样第 2 周的分析能反向验证生成设定；全随机的数据只能分析出噪声，也就没有故事可讲。

## 规模参数

```bash
make seed USERS=300000   # 约 180-200 万事件，约 1-2 分钟生成
```

## 数据分级

手机号、邮箱按 md5 前 16 位存哈希，明文不入库。字段级分级见 `docs/04-数据分级与脱敏.md`。

## 许可

个人项目，未授权商用。
## 评测结果

同一套盲测 15 条（从未参与调优），三种引擎实跑：

| 引擎 | 通过 | 准确率 | 特点 |
|---|---|---|---|
| `rule` 规则编译 | 6/15 | 40.0% | 零成本、毫秒级、只认标准问法 |
| `llm` 纯模型 | 11/15 | 73.3% | GLM-4-Flash + 自修复 |
| `auto` 混合 | 12/15 | **80.0%** | 规则优先 + 置信度闸 + 模型兜底 |

```bash
make eval-blind    # 规则引擎
make eval-llm      # 模型引擎（需 .env 配 LLM_API_KEY）
```

细节与失败归因见 `docs/06-ai-layer.md`。
