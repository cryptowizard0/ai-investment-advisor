---
name: monitor-nhnl-bottom
description: "Elder-style NH-NL breadth state machine for major-bottom detection and top-exhaustion warning on an index or sector universe: 252-day new-high/new-low counts, capitulation spikes, valid bullish divergences, breadth bull-confirmation thresholds rescaled by universe size, plus index-level Impulse/value-zone/false-breakout reads. Auxiliary breadth read alongside monitor-index-cycle. Use for 探底状态机, 新高新低指标, NH-NL 宽度分析, 判断大底/投降/宽度确认, 判断当前处于宽度转熊预警还是宽度回调, or monitoring SOX/NDX/行业指数 breadth."
---

# NH-NL Breadth Bottom State Machine

基于埃尔德《以交易为生 II：卖出的艺术》第 10 章"探索底部"（Groping for a Bottom）的宽度状态机：对一个指数/行业样本自算 **252 个交易日（约 52 周）** 新高−新低（NH-NL），把书中面向全美股的绝对阈值等比换算到任意样本规模，输出"当前处于宽度状态机哪个阶段"的可复核判定。既判大底（S1-S4），也报顶部预警（新高衰竭）。

**角色边界**：指数价格层的牛熊大方向以 `monitor-index-cycle` 为主；本 skill 作为**宽度辅助工具**，反映成分股内部健康度与顶底拐点，其状态名称（如宽度牛市确认、宽度转熊预警）不等同于指数价格 ±20% 牛熊判定。

输出目录：`./output/monitor/`，命名与 `monitor-index-cycle`、`monitor-index-valuation` 统一为大写标准代码 + 分析日期 `{CODE}-{YYYY-MM-DD}`，每次产出两份（文件已存在则加 `(1)` 后缀，不覆盖）：

- 完整报告：`monitor-nhnl-bottom-{CODE}-{YYYY-MM-DD}.md`（`{CODE}` 如 `SOX`、`NDX`）
- HTML 速览页：`monitor-nhnl-bottom-{CODE}-{YYYY-MM-DD}.html`，与 md 同名同目录，**一份报告一页**（同一轮跑多个指数也各出各的）。速览页只放结论、图表与触发器，右上角"查看完整报告"链接指回 md

## 核心口径（不可混用）

- NH/NL：复权收盘价 > / < 此前 252 个交易日极值；上市不足 252 日的成员当日不计入分母。
- 周线 NH-NL = 日值 **5 日滚动求和**（不是"周线图上的周末值"）。
- 比率化：`weekly_ratio = Σ5日(日净值/当日可判家数)`，取值 [-5, +5]，用于跨样本移植阈值。
- 阈值（比率 | 折算到 N 家样本的家次 = 比率 × N）：投降线 −0.571（书中 −4000）、历史极限 −0.857（书中 −6000）、宽度牛市确认 +0.357（书中 +2500）。换算是操作化取值，非书中原文。

## 状态机（P0-P6 + 判定期，均为宽度层状态）

| 状态 | 判据 | 状态含义 |
|---|---|---|
| P1 宽度投降 | 周比率 ≤ −0.571 | 大批成分股跌破 52 周低点 |
| P2 宽度生还 | 投降后回正（上穿 0） | 新低减少、比率回正，尚无有效底背离 |
| P3 宽度底背离 | 价格新低 + 比率低点浅 ≥40% + 两底间回正 | 价格新低，但新低家数明显减少 |
| P4 宽度战术确认 | P3 后日线 NH-NL 二次上穿新低线（双螺旋） | 底背离后日线宽度第二次转强 |
| P5 宽度牛市确认 | 近 4 周比率 ≥ +0.357 | 近期有大批成分股创 52 周新高 |
| P6 宽度回调 | 26 周内有确认、当前回落未枯竭 | 曾有宽度确认，当前从高位回落 |
| P0 宽度转熊预警 | 连续 ≥3 周零新高 且 新低已出现 | 没有新高，新低开始出现 |
| PX 宽度判定期 | 零新高但也零新低 | 新高新低都没有，方向未定 |

双螺旋交叉只在 P3 成立后才有信号意义，平时的例行交叉是噪音。

**报告只陈述宽度状态**：写成分股发生了什么、哪些读数会让状态改变，不写读者该怎么操作（不出现「不追涨」「不接飞刀」「禁买」「买入许可」「维持防守」这类说法，换个说法也不行）。Impulse 只写红 / 绿 / 蓝和动能方向。`render_nhnl_html.py` 会用 `market-data-router/scripts/report_wording.py` 检查，命中就报错退出。

## Workflow

### 1. 确定样本与基准

- 内置 10 个已登记指数：`--preset sox|ndx|spx|dji|000688|399006|000300|hstech|hsi|n225`。清单在 `assets/{code}-constituents.txt`，由 `monitor-market-regime/assets/index-registry.json` 引用；生效日期、核对日期和来源写在文件头，报告里的“口径日期”取自这里。
- 调仓后只改对应清单和文件头（代码用 Yahoo 格式，如 `688002.SS`、`300750.SZ`、`0700.HK`）；日线池里已移出股票的文件保留不删。
- 其他指数/行业：整理成分清单为一行一个 ticker 的文本文件，用 `--tickers-file` + `--index-symbol` + `--label {CODE}`（脚本会自动将 `{CODE}` 规范为大写）。样本 <20 时先警告用户颗粒过粗。
- 纳指统一用纳斯达克 100（`--preset ndx`，对应 `^NDX`），与 `monitor-index-cycle`、`monitor-index-valuation` 同口径。

### 2. 运行脚本

先完整阅读 `references/methodology.md`，再运行：

```bash
# 刷新指数收盘和成分股日线（重叠的股票只抓一次；估值 7 天内已抓取会跳过）
python plugins/invest-flow/skills/market-data-router/scripts/refresh_index_data.py --code SOX
# 从日线池和指数收盘缓存计算宽度
python plugins/invest-flow/skills/monitor-nhnl-bottom/scripts/build_nhnl.py \
  --preset sox --cache-dir --format markdown
```

- `--preset` 默认只读缓存、不联网：成分股取 `daily-bars/`，指数收盘取 `index-cycle/{CODE}-close.csv`（由 `index_closes.py` 写入）。缺任何一份都会报错并提示怎么补。`--online` 改为直接抓取、不写缓存：成分股用 yfinance，指数收盘用登记表里的数据源。
- 宽度截止日取成分股收盘覆盖率 ≥95%（`--min-coverage`）的最后一个交易日，不看指数是否已有收盘价。少数长期停牌的股票（不超过成分股的 5%）不拖累截止日，抓取失败的会；超过 5% 同时停更时按数据滞后处理。指数收盘也截到这一天。
- 输出里的“数据提示”（舍去的交易日、剔除的异常日期、中间缺数据、缺失、过期、停牌、指数与宽度截止日不一致）要写进报告，不能略过。

- 需要至少 lookback+252 个交易日历史（默认 `--start 2021-01-01`，`--lookback 252`）。
- 离线复现/回测用 `--prices-file`（宽表收盘 CSV）+ `--index-file`。
- `--as-of` 可截断到历史日期做事后验证。
- `--cache-dir` 不带值即写入共享缓存的 `nhnl/`（默认 `output/cache/market-data/nhnl`，设置了 `INVESTFLOW_CACHE_DIR` 时在该目录下）：写出的 `nhnl_daily_{CODE}.csv` 是第 5 步 HTML 速览页和 `monitor-market-regime` 的共用图表/宽度数据源。

### 3. 人工复核（脚本不替你判断的部分）

- **S3 背离结构**：对照周线图确认两底形态与期间回正；样本小时机械判定可能漏报/误报。
- **S4 末跌缩量**：对比最后一次探底与前几次探底的成交额。
- **加权失真**：对比指数跌幅与成员中位跌幅，市值加权指数可能被一两只权重股撑住表面。
- 距离感：报告成员距各自 52 周低点的中位距离，说明投降信号结构上有多远。

### 4. 写报告

- 从 `assets/report-template.md` 复制骨架，融合脚本输出与人工复核结论。
- 必须包含：状态判定与理由、两侧触发器（恶化路径/修复路径的具体阈值与前哨个股）、历史命中回顾、口径与阈值换算说明。
- 速览页直接从 md 抽取以下三节，格式要守住：
  - `## 〇、一分钟白话速读`：编号条目，每条以**加粗的一句话结论**开头（≤30 字，是结论不是"红绿灯"这类话题标签），细节跟在后面；
  - `## 一、状态判定：{CODE} — {状态名}`：人工复核推翻脚本时写成 `{脚本CODE}（名义）— 实质为 {CODE} …`。速览页默认取标题里第一个代码；只有出现"实质为 {CODE}"才按人工推翻处理（状态名里出现的代码，如 PX 的"P6/P0 判定期"，不算推翻）；
  - `## 五、两侧触发器`：条目写成 `- **恶化路径**：…` / `- **修复路径**：…`（可加 `- **标签时钟**：…`），第一句即触发条件。

### 5. 生成 HTML 速览页

md 定稿后，每份报告各运行一次（默认输出到 md 同名 `.html`）：

```bash
python plugins/invest-flow/skills/monitor-nhnl-bottom/scripts/render_nhnl_html.py \
  --report output/monitor/monitor-nhnl-bottom-{CODE}-{YYYY-MM-DD}.md \
  --breadth output/cache/market-data/nhnl/nhnl_daily_{CODE}.csv
```

- 页面自包含（内联 SVG 图表与样式，无外部资源），离线可开，自动跟随浅色/深色模式。
- 内容：状态徽章（图标+代码+状态含义）、状态机位置条（人工改判时标出脚本名义状态）、四张指标卡（指数收盘与距 52 周高、本周新高/新低家次、周比率刻度条、周线 Impulse 红绿灯）、一分钟结论（标题常显，细节可展开）、近一年指数周收盘与周比率图（含投降线/确认线及折算家次，悬停看当周数据）、两侧触发器卡片、近 8 周数据表。
- 生成后用浏览器打开看一眼：结论标题是否都是完整结论、图表有无标签重叠、md 链接能否打开。

### 6. 验证

- 抽查 2-3 个历史投降周：用 `--as-of` 重跑确认状态机在当时给出 P1。
- 核对最新收盘价与数据源一致；周线表末行若为进行中一周需标注。

## Output Requirements

- 中文输出；NH-NL、Impulse、EMA 等术语保留英文。
- 报告开头必须有**"一分钟白话速读"**：3-5 条大白话结论（数人头/红绿灯等比喻，不出现术语），读者只看这节就能明白当前状态；技术细节放后面各节。
- 必须包含：分析日期、数据截止日、样本与口径、阈值表（比率+折算家次）、状态判定、近 8 周宽度表、历史事件、指数层读数、人工复核结论、两侧触发器。
- 免责声明：`本报告为成分股宽度状态判读（辅助 monitor-index-cycle 观察顶底拐点，不等同于指数价格牛熊判定），不构成投资建议。`
- 每次都要交付 HTML 速览页，并在回复里同时给出 md 与 html 的路径。

## Resources

- `scripts/build_nhnl.py`：宽度计算、阈值换算、状态机、指数层读数（支持离线数据）。
- `scripts/render_nhnl_html.py`：从定稿 md + 日度宽度 CSV 生成带图表的 HTML 速览页（一份报告一页）。
- `references/methodology.md`：书中方法逐条量化、阈值换算推导、SOX 历史命中验证、边界条件。
- `assets/report-template.md`：监控报告骨架。
