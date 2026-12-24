---
name: monitor-index-valuation
description: "Use when you need an index valuation price-sensitivity table — how a ±X% index move maps the TTM P/E (整体法 aggregate caliber) onto its N-year percentile — with single-caliber (口径) consistency guardrails and cyclical-earnings distortion checks. Triggers: 指数估值敏感性分析, 分位数敏感性表, 纳指/科创50/沪深300 PE 分位, '指数再涨跌 X% 估值到历史什么位置', index PE percentile sensitivity."
---

# Index PE Sensitivity

## Web Research Routing

- 当任务需要联网搜索、网页抓取或多页研究，且当前 agent 会话已安装对应 Firecrawl skill 时，优先使用 `firecrawl-search`（发现来源）、`firecrawl-scrape`（单页提取）、`firecrawl-crawl`（站点遍历）或 `firecrawl-deep-research`（多来源深研）。
- Firecrawl skill 不可用或调用失败时，再回退到当前会话提供的 web search / browser 工具。
- 工具优先级不得降低证据标准：估值口径优先交易所/指数公司官方与主流估值数据源，并全程保持单一口径。

## Overview

本 skill 生成一张「指数价格敏感性 × N 年估值分位」表，回答：**"如果指数再涨/跌 X%，估值会到历史什么位置？"**

方法：以指数 **TTM P/E（整体法 = Σ总市值 ÷ Σ滚动净利润）** 为基准，按价格档位（默认 ±5% / ±10%）线性传导到 P/E（盈利视为不变），再把每个 P/E 映射到 N 年历史经验分位；最后解读分位定位、上下不对称性、曲线陡峭/钝化，并做口径一致性与盈利周期失真检查。

默认口径：指数整体法；默认窗口：10 年（与 `monitor-index-cycle` 统一）。详见 `references/methodology.md`。

输出目录：`./output/monitor/`

## 运行频率与事件触发

- **固定频率**：每月执行一次完整指数估值敏感性更新。
- **补充触发**：指数自上次完整报告以来上涨或下跌至少 5%、指数成分发生调整、或成分股盈利口径/盈利周期出现足以改变 aggregate earnings caliber 的重大变化时，提前重跑。
- 补充更新必须沿用同一估值口径和历史窗口；若口径变化，必须明确标注并避免与旧分位直接比较。

## Trigger

在对话中使用：
- `/monitor-index-valuation <指数>`
- 示例：`使用 invest-flow:monitor-index-valuation 分析 科创50`
- 示例：`给纳斯达克100做一张估值敏感性/分位表`
- 示例：`沪深300 再跌 10% PE 到历史什么分位`

## Workflow

### 1) 锁定标的与口径
- 确认指数、大写标准代码 `{CODE}`、分析日期。分位窗口默认统一为 **10 年**（`--windows`，默认 `10`，与 `monitor-index-cycle` 估值读数同窗口一致；如需对照其他周期可显式传入如 `--windows 10,5`）。
- **纳指统一用纳斯达克 100（NDX）**：Nasdaq Composite 没有可用的指数级估值序列，三个大盘 skill（cycle / nhnl / valuation）都以 NDX 为纳指口径。
- **先锁口径**：基准 = 整体法 TTM P/E。A 股优先 Choice，取不到用同族整体法源（中证指数官方 / 理杏仁「市值加权」/ 乐咕乐股）并标注。
- 严禁使用 ETF 资料页口径或算术平均值口径（会失真且不可与整体法混比）。细则见 `references/methodology.md` 第 1 节。

### 2) 取当前值与历史分布（共用缓存）
- 估值序列统一从共用缓存读取，不在会话中临时找源：`output/cache/market-data/index-valuation/{CODE}-pe.csv`（及 `-pb.csv`）+ `{CODE}.meta.json`（数据源、口径、频率、截止日）。
- 缓存由 `market-data-router` 的共用脚本维护：
  - 10 个已登记指数（SOX / NDX / SPX / DJI / 000688 / 399006 / 000300 / HSTECH / HSI 为 StockCheck 周度 P/E 与 P/B；N225 为日经官方日度市值加权 PER 与 PBR）：`python plugins/invest-flow/skills/market-data-router/scripts/index_valuation.py fetch --code SOX --code NDX`
  - 自建整体法序列或其他来源的指数序列：`... index_valuation.py import --code SOX --metric pe --file sox_pe_weekly_full.csv --value-column pe --source "自建整体法" --caliber "整体法（Σ市值 ÷ Σ净利润）"`；同一文件不允许混入不同口径，脚本会拒绝。
  - 要同时刷新收盘和成分股时用 `python plugins/invest-flow/skills/market-data-router/scripts/refresh_index_data.py --code SOX`，估值 7 天内已抓取会跳过。
  - 速查当前分位：`... index_valuation.py show --code SOX --metric pe,pb`
- 优先级：最新的自建整体法序列 > 指数公司 / 主流供应商的指数级序列 > 其他；元数据里如实记录口径等级（如"供应商指数级，聚合公式未公开"），报告照抄。
- 拿不到序列时才退回分位锚点（min / 20% / 50% / 80% / max + 当前分位）插值，并标注插值较粗略。

### 3) 生成敏感性表
- `新 P/E = P/E₀ × (1 + 价格档位)`；对每档映射到 **10 年**历史分位（样本不足 10 年时自动标为 `YYYY 年以来`）。
- 分位定义与 `monitor-index-cycle` 共用（`index_valuation.windowed_percentile`）：窗口内**严格低于**该值的观测占比；窗口按日历年回溯；窗口内少于 20 个观测不给分位。不要在报告里另算一套。
- 用脚本计算并生成报告骨架：
  - 序列法（首选）：`python plugins/invest-flow/skills/monitor-index-valuation/scripts/generate_report.py --index 纳斯达克100 --code NDX --series-file output/cache/market-data/index-valuation/NDX-pe.csv --index-close 21500`（当前值默认取 `--date` 当日或之前的最新观测，数据源默认取缓存元数据；传入 `--index-close` 可同时记录基准收盘并输出各档位对应点位，便于核对 ±5% 重跑门槛）
  - 周期指数加第二把尺：`... --code SOX --series-file .../SOX-pe.csv --alt-series-file <forward-pe或ps序列> --alt-metric "Forward P/E"`（传统重资产周期指数可传 `--alt-series-file .../SOX-pb.csv --alt-metric P/B`）
  - 锚点法：`... --base 232.5 --anchors "36.31:0,43.26:20,83.91:50,159.29:80,232.51:98.07,263.72:100" --current-percentile 98.07 --source "理杏仁·整体法"`（锚点法必须显式给 `--source`；`--current-percentile` 只用于锚点法，与序列同用会报错）
- 文件命名：统一采用 `monitor-index-valuation-{CODE}-{YYYY-MM-DD}.md`（`{CODE}` 统一大写标准代码，如 `SOX`、`NDX`、`000688`；无代码时退回指数名）；重名自动追加 `(1)`、`(2)`。

### 4) 解读（必答三条）
- 当前分位定位（>90 极端偏高 / 70–90 偏高 / 30–70 中性 / <30 偏低）。
- 上下不对称性（上方是否很快触顶、下方是否快速释放）。
- 敏感度 / 曲线形态（价格每 ±5% 分位摆动几个点；陡峭 vs 钝化）。

### 5) 口径与失真检查
- 口径一致性复核（是否混源）。
- 盈利周期检查：成分盈利是否处于周期顶/底？若是，整体法 P/E 会被动抬高或压低、分位失真，需说明"高分位 ≠ 单纯贵""低分位 ≠ 单纯便宜"。
- **第二把尺按指数属性选用**（不要把 P/B 机械套在轻资产科技指数上）：
  - **传统重资产周期指数**（银行、煤炭、钢铁、航运、传统制造等）：并列 **P/B** 有明确锚定意义；
  - **科技与半导体指数**（SOX、NDX、科创 50 等）：优先看 **Forward P/E（远期一致预期 P/E）** 或 **P/S（市销率）**，并结合 `monitor-index-cycle` 的隐含 TTM 盈利 13 周趋势判断盈利是否拐头；缓存现成的 P/B 仅可作为**辅助参考**，须明确注明轻资产化（ROE 中枢抬升）与美股股票回购会系统性推高 P/B 历史分位，**不得单凭 P/B 高分位推翻 P/E 读数**。

## Output Requirements

- 语言：中文；财务与技术术语可保留 English。
- 必须包含：数据源与口径标注、分析日期、当前值与当前分位、敏感性表（含"较现在"分位变化）、三条解读、口径与失真检查、免责声明。
- 每个关键数字标注时间点与来源；无法确认时写"不确定"，不得编造。
- 全程单一口径；若不得不换口径或换窗口，必须显式说明，不得静默混用。
- 结尾注明：本报告为公开数据的客观呈现与统计定位，不构成投资建议。

## Resources

### scripts/
- `generate_report.py`: 计算敏感性表（价格扰动 → P/E → 10 年分位，支持共用缓存序列或锚点插值、可选基准点位与第二把尺），渲染中文报告骨架，处理日期与重名。
- 共用：`../market-data-router/scripts/index_valuation.py` 维护估值序列缓存并提供与 `monitor-index-cycle` 一致的分位定义。

### references/
- `methodology.md`: 口径铁律、计算步骤、解读要点、整体法失真检查、数据源速查。
- `report-template.md`: 标准中文 Markdown 报告模板。
