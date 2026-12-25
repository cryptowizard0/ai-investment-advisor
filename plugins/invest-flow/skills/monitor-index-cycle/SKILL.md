---
name: monitor-index-cycle
description: "Create, verify, and update stock-index bull/bear market cycle tables using close-to-close reversal thresholds with failed-rally voiding (a 20% rebound that undercuts its trough within 180 days without beating the prior bear's peak is folded back into the bear), rally-pending-bull status (反弹（牛市待确认）) with void and bull-confirm lines, P/E valuation-vs-earnings decomposition, turning-point dates, duration, amplitude, P/E at extrema, evidence-backed causes, and explicit data-cutoff dates. Use for requests such as 指数牛熊周期表, 更新牛市/熊市历史, 判断指数是否进入牛市或熊市, 跟踪 SOX/纳指/科创板等指数周期, or maintaining existing market-cycle Markdown reports."
---

# Index Bull/Bear Cycle Tracking

建立或更新指数牛熊周期表。本 skill 负责**价格层的牛熊大方向定性**（与宽度辅助工具 `monitor-nhnl-bottom` 分工明确）：统一用收盘价确认，涨跌满 20% 当天触发转向观察；但熊市底部涨满 20% 后，在站上前一轮熊市起点或起涨满半年（180 天）后再创新高之前，**不提前标注“牛市”，统一标注为“反弹（牛市待确认）”**；若半年内跌破起涨点、且没超过前一轮熊市起点，该段反弹作废并入前一轮熊市。P/E 只用于峰谷注释和估值/盈利拆分，不参与牛熊判定。报告只陈述状态、分界和历史统计，不写操作建议，也不估计结局概率。

输出目录：`./output/monitor/`（命名与 `monitor-nhnl-bottom`、`monitor-index-valuation` 统一为大写标准代码 + 分析日期 `{CODE}-{YYYY-MM-DD}`；同日重复生成按仓库惯例追加 `(1)`、`(2)`）：

- 牛市：`monitor-index-cycle-bull-{CODE}-{YYYY-MM-DD}.md`
- 熊市：`monitor-index-cycle-bear-{CODE}-{YYYY-MM-DD}.md`
- 速览页：`monitor-index-cycle-{CODE}-{YYYY-MM-DD}.html`（牛熊合一，与当日牛熊两份 md 配对）

## 运行频率与报告触发

- **固定频率**：每个交易日收盘后执行一次轻量状态检查，使用最新完整交易日的收盘价核对 close-to-close 反转阈值。
- **完整报告触发**：仅当牛熊状态发生变化，或预先安排的定期复核需要刷新证据、估值和成因时，才更新完整周期报告。
- 状态未变化且不在定期复核点时，只记录轻量检查结果，不生成重复的完整报告。

## Web Research Routing

- 需要联网时优先使用当前会话可用的 Firecrawl search/scrape skill；不可用或失败时回退到 web search/browser。
- 价格优先指数公司或交易所官方 EOD 历史数据；P/E 使用同一供应商、同一算法的指数级序列。
- 新闻只用于解释原因，不得用二手报道替代价格与估值原始数据。

## Workflow

### 1. 锁定标的和现有状态

- 确认指数名称、代码、时区、分析日期、最新完整交易日和阈值（默认 20%）。
- **纳指统一用纳斯达克 100（NDX，Yahoo `^NDX`）**，与 `monitor-index-valuation`、`monitor-nhnl-bottom` 同口径；既有的 COMP（Nasdaq Composite）周期表保留作历史参照，不再作为纳指主口径。
- 若已有报告，先读取牛市和熊市两个文件，确认最后一个已完成极值和当前周期方向。
- 若是新指数，从 `assets/` 复制两个模板，替换占位符后再填表。

### 2. 获取单一价格序列

- 已登记的 10 个指数（SOX、NDX、SPX、DJI、000688、399006、000300、HSTECH、HSI、N225）直接运行共用脚本，不要另写抓数脚本。脚本抓全历史、与旧文件比对后整份替换，退出码非 0 时按输出处理过期或落后的数据：

```bash
python plugins/invest-flow/skills/market-data-router/scripts/index_closes.py fetch --code {CODE}
```

- 要连同估值和成分股一起刷新时，改用 `python plugins/invest-flow/skills/market-data-router/scripts/refresh_index_data.py --code {CODE}`；它不会重算 `{CODE}-cycles.json`，仍需执行第 3 步。
- 报告里的价格来源照抄 `index_closes.py show --code {CODE}` 的输出。
- 未登记的指数才自行下载：未经混源的日频 EOD 收盘序列；更新现有表时至少覆盖最后一个已确认峰/谷至截止日。
- 对拆分、指数重定基或异常零值做检查。不得把 ETF 价格与指数价格拼接。
- 未登记的指数将数据整理为至少含 `date,close` 的 CSV，固定落盘到 `output/cache/market-data/index-cycle/{CODE}-close.csv`（`{CODE}` 统一大写标准代码，供本 skill 复跑与 `monitor-market-regime` 只读汇总）。

### 3. 计算峰谷和当前周期

先完整阅读 `references/methodology.md`，再运行：

```bash
python plugins/invest-flow/skills/monitor-index-cycle/scripts/calculate_cycles.py \
  --prices-file output/cache/market-data/index-cycle/{CODE}-close.csv \
  --seed-kind auto \
  --as-of 2026-12-18 \
  --format markdown

# 同时保存结构化周期 JSON 供第 6 步速览页与 monitor-market-regime 读取
python plugins/invest-flow/skills/monitor-index-cycle/scripts/calculate_cycles.py \
  --prices-file output/cache/market-data/index-cycle/{CODE}-close.csv \
  --seed-kind auto \
  --as-of 2026-12-18 \
  --format json > output/cache/market-data/index-cycle/{CODE}-cycles.json
```

- 作废规则要拿本轮牛市和前一轮熊市的起点比较，所以价格序列至少覆盖到上一轮熊市的起点；最稳妥的是全历史加 `--seed-kind auto`。`bull` / `bear` 表示 CSV 首行是已知谷底 / 峰值。
- `--guard-days` 默认 180；`0` 关闭作废，回到纯 20% 口径（仅在用户要求旧口径时使用，并在报告里写明）。
- 输出三部分：周期表（当前处于待确认阶段时周期列写“反弹”、状态写“进行中（牛市待确认）”）、作废的反弹清单、当前状态（作废线、转牛线、转牛观察日、反向确认线）；待确认阶段另附历史同类情形的次数、定义、局限和样本清单。`--format json` 的结构是 `{params, cycles, voided_rallies, current}`，固定落盘到 `output/cache/market-data/index-cycle/{CODE}-cycles.json`，可直接喂给第 6 步 `render_cycle_html.py --cycles-json` 及 `monitor-market-regime`。
- 脚本只计算价格周期，不计算 P/E、原因或均值。
- 复核原始极值价格和公式，不要只复制脚本输出。

### 4. 补充 P/E 与原因

- 记录峰谷当日的指数级 TTM P/E；起始值、结束值和历史比较必须同源同口径。
- 无日频观测时可在极短区间内按价格比例估算，但必须标记 `≈`、写明公式与“盈利不变”假设。
- P/E 序列统一取共用缓存 `output/cache/market-data/index-valuation/{CODE}-pe.csv`（`date,pe`，口径与截止日见同目录 `{CODE}.meta.json`），不在会话中临时找源；缓存缺失或过期时先运行 `python plugins/invest-flow/skills/market-data-router/scripts/index_valuation.py fetch --code {CODE}`（10 个已登记指数：SOX / NDX / SPX / DJI / 000688 / 399006 / 000300 / HSTECH / HSI / N225）。其他指数或自建序列用该脚本的 `import` 子命令登记；同一文件不能混入不同口径，脚本会拒绝。
- 分位定义与 `monitor-index-valuation` 共用（`index_valuation.windowed_percentile`：窗口内严格低于该值的占比、按日历年回溯、少于 20 个观测不给分位），同一序列、同一日期、同为 10 年窗口时两边分位相同。
- 用拆分脚本填"估值变化 / 隐含盈利变化 / 类型"三列，并给出当前反弹（牛市待确认）的估值格：

```bash
python plugins/invest-flow/skills/monitor-index-cycle/scripts/pe_decompose.py \
  --prices-file output/cache/market-data/index-cycle/{CODE}-close.csv \
  --pe-file output/cache/market-data/index-valuation/{CODE}-pe.csv \
  --percentile-years 10
```

  - 熊市隐含盈利跌超 10% 标"盈利杀"，否则"估值杀"；
  - 估值格（如"估值已重置"：低点 P/E 分位 ≤ 60% 且盈利没掉）只描述低点估值与盈利的组合，不据此推断结局；
  - 分位样本短于要求年数时，脚本会写出实际样本起点，报告照抄。
- **P/E 回撤不能判定熊市，P/E 上涨也不能判定牛市。** 牛熊确认和作废只看指数收盘价；估值格只作描述。
- 用当期公开资料解释主要驱动，并区分已证实事实、媒体归因和自己的推断。

### 5. 输出两个报告（按日期命名）

- 已完成周期：终止日写真实峰/谷日；持续天数按自然日差；幅度按峰谷收盘价计算。
- 当前周期：终止日列写“截至截止日的最高/最低收盘日”，并在脚注明尚未确认最终极值。
- 历史均值只包含已完成周期；当前未完成周期不得纳入。
- 正文顶部使用统一格式标注分析日期与行情截止日：`> **分析日期：YYYY-MM-DD；行情数据截至：YYYY-MM-DD。**`（与 `monitor-nhnl-bottom`、`monitor-index-valuation` 一致）。
- 完整报告按当日生成快照：`monitor-index-cycle-bull-{CODE}-{YYYY-MM-DD}.md` 与 `monitor-index-cycle-bear-{CODE}-{YYYY-MM-DD}.md`（`{CODE}` 统一大写标准代码）。
- 若 20% 反转已确认，关闭上一周期，并在另一张表新增从该峰/谷回溯开始的当前周期。
- 若有反弹被作废：从牛市表删掉那一行，熊市表把前后两段合并成一段（起点取前一段，终点取新低），并在熊市表"作废的反弹"附表里登记；牛市表序号随之重排。
- 当前处于 `pending`（反弹、牛市待确认）状态时，**结论与标题不得直接标成“牛市”**，统一用“反弹（牛市待确认）”或“熊市反弹”等话术；牛市表加 `## 当前反弹：状态分界与历史同类情形` 一节，写四条线、`calculate_cycles.py` 输出的历史次数和样本清单（`references/methodology.md` 第 2.2 节）和估值格（第 4.2 节）；正式转牛坐实后删掉这一节。
- 速览页直接从 md 抽取以下内容，格式要守住：
  - 顶部引用块里的 `> **结论：一句话结论。** 细节……`；确认线写成 `熊市确认线为 **数值**` 或 `牛市确认线为 **数值**`；
  - 紧随其后的 `> **当前位置：最新收盘 X（YYYY-MM-DD），较本轮最高收盘 E（YYYY-MM-DD）−Y%；熊市确认线 Z，还需下跌 W%。**`（熊市中写"本轮最低收盘 … +Y%；牛市确认线 Z，还需上涨 W%"；无进行中熊市的熊市表也写当前牛市/反弹的位置）；
  - 处于反弹（牛市待确认）状态时，两张表的这一行都在句号前追加 `；反弹观察：作废线 V，还需下跌 a%；转牛线 S，还需上涨 b%；转牛观察日 YYYY-MM-DD`（解析器同时向后兼容旧写法 `牛市待定 / 坐实线 / 坐实日`）；
  - `## 一分钟白话速读`：3-5 条编号大白话，每条以**加粗的一句话结论**开头（≤30 字，是结论不是话题标签）。前面写事实（状态、关键线、历史次数/驱动），不写"新规则下表更干净"之类的元信息；含进行中周期的那张表，最后两条固定为：
    - `**天数：本轮X市已走 N 天，历史中位数 M 天，走到约 P%。**`（处于反弹待确认时写 `**天数：本轮反弹已走 N 天，对照牛市历史中位数 M 天，走到约 P%。**`）：N 从起点算到数据日；细节写均值、最短/最长、幅度中位数和另一方向的中位数；
    - `**估值：PE TTM V 倍，低于/高于 N 年中位数 M 倍（处于 P% 分位）。**`：与第 4 步 `pe_decompose.py --percentile-years`（默认 10 年）同窗口；样本不足 N 年时写 `YYYY 年以来中位数`；没有同源序列时如实写"没有同源 PE TTM 序列，给不出历史中位数位置"，可附快照读数但不能拿别的口径冒充；
  - 周期表保持在 `<!-- cycle-table:start -->` 与 `<!-- cycle-table:end -->` 之间，表头含 序号/起始日/终止日/持续天数/幅度/主要原因，当前周期的序号带"本轮至今"或"本轮反弹"。

### 6. 生成 HTML 速览页

两个 md 都定稿后运行一次（`--report` 给当日牛熊任一份即可，另一份按文件名自动找到；默认输出同目录配对的 `monitor-index-cycle-{CODE}-{YYYY-MM-DD}.html`）：

```bash
python plugins/invest-flow/skills/monitor-index-cycle/scripts/render_cycle_html.py \
  --report output/monitor/monitor-index-cycle-bull-{CODE}-{YYYY-MM-DD}.md \
  --cycles-json output/cache/market-data/index-cycle/{CODE}-cycles.json \
  --prices-file output/cache/market-data/index-cycle/{CODE}-close.csv \
  --pe-file output/cache/market-data/index-valuation/{CODE}-pe.csv --pe-source "StockCheck SOX.GI 周度"
```

- `--cycles-json` 推荐传第 3 步 `output/cache/market-data/index-cycle/{CODE}-cycles.json`（`calculate_cycles.py --format json` 的输出）：直接读取结构化的当前位置、待定/坐实/作废/确认线、作废的反弹清单、精确峰谷收盘和 `threshold`/`guard_days` 参数，不再脆弱依赖 Markdown 正则；Markdown 只负责标题、白话速读和人工归因原因（不传时兼容旧流程从 md 抽取）。
- `--prices-file` 推荐传第 2 步固定落盘的 `output/cache/market-data/index-cycle/{CODE}-close.csv`：总图画真实周线并标出作废的反弹。不传时优先使用 `--cycles-json` 的精确峰谷收盘（并标出作废点），都没有时再按表中幅度从最新收盘倒推峰谷点位（标 ≈）。
- `--pe-file` 传第 4 步的同源 `date,pe` 序列：页面按数据日前最新观测重算"估值："那条（默认近 10 年窗口，与 `pe_decompose.py --percentile-years` 对齐；`--percentile-years 0` 用全序列；若全样本长于窗口则在展开细节里附带全样本中位数/分位），覆盖 md 里的同名条目；同时画**滚动 P/E 分位图**（见下）。"天数："那条总是由周期表重算。没有 PE 序列时保留 md 里的"估值："条；md 也没有就显示"没有同源 PE TTM 序列"。

- 页面自包含（内联 SVG 图表与样式，无外部资源），离线可开，跟随浅色/深色模式。
- 内容（自上而下）：状态卡（"牛市进行中/反弹（牛市待确认）/熊市进行中/当前没有进行中的牛市或熊市"+结论句）、当前位置条（常规：最新收盘落在确认线与本轮极值之间；反弹观察：落在作废线与转牛线之间，并写转牛观察日和熊市确认线）、**全历史牛熊总图**（对数坐标，蓝底牛市、红底熊市、虚线框反弹（牛市待确认），指数线按牛熊着色，空心圆为作废的反弹，悬停看每段起止与幅度）、**滚动 P/E 分位图**（仅传 `--pe-file` 时出现：每个周度观测按其前 N 年窗口用 `index_valuation.windowed_percentile` 排位，0–100% 纵轴叠在牛熊底色上，最新一点等于"估值："条的分位；样本不足 N 年的段画虚线；已完成的牛市峰值/熊市谷底打点标分位，按 `pe_decompose` 估值格同口径——拐点 P/E 按价格比例估算标 ≈、只用拐点之前的观测排位；十字线悬停看日期/P/E/分位，下附峰谷分位明细表）、指标卡（本轮幅度与天数、牛市均值、熊市均值、确认线）、一分钟结论（md 的白话速读 + 重算的"天数："与"估值："两条，标题常显，细节可展开）、先牛后熊上下两段的历次幅度与持续天数柱状图（每段两图并排，本轮/上一轮高亮，虚线为历史均值）和明细表；右上角"牛市完整报告/熊市完整报告"各链回对应 md。
- 生成后用浏览器打开看一眼：结论是否完整、总图与柱状图标签有无重叠、两个 md 链接能否打开。

### 7. 验证

- 独立复算：幅度、持续天数、20% 阈值和最新回撤。
- 检查牛市终点是否与熊市起点一致、熊市终点是否与下一轮牛市起点一致。
- 检查当前行没有误纳入历史均值，文件名符合 `{CODE}-{YYYY-MM-DD}`（大写代码 + 分析日期），且报告中的截止日为最新完整交易日。
- 检查作废清单与熊市表合并一致：每段作废的反弹都落在某一段熊市的起止日之间，牛市表里不再出现它。
- 每个关键数字和原因都应有来源；无法确认时写“不确定”。

## Output Requirements

- 中文输出；保留 P/E、EOD 等常用英文术语。
- 必须包含：统计日期、数据截止日、完整周期表、当前状态、计算依据、P/E 口径、原因与来源、免责声明。
- 首次写到作废线、转牛线或确认线时注明：这些是固定规则算出的状态分界，不是买卖点。
- 不写操作建议、涨跌看法和结局概率。`render_cycle_html.py` 会用 `market-data-router/scripts/report_wording.py` 检查两份 md 和网页，命中就报错退出；关键词挡不住换了说法的建议，仍要通读。
- 免责声明：`本表为公开数据的客观整理与周期统计，不构成投资建议。`
- 每次更新完整报告都要同步重新生成该指数的 HTML 速览页，并在回复里同时给出两份 md 与 html 的路径。

## Resources

- `scripts/calculate_cycles.py`：用日频收盘价、反转阈值和失败反弹作废规则识别已完成及当前牛熊周期，输出作废清单和反弹（牛市待确认）/坐实状态。
- `scripts/pe_decompose.py`：按同源 P/E 序列把每段周期拆成估值变化与隐含盈利变化，并给出当前反弹（牛市待确认）的估值格。
- `scripts/render_cycle_html.py`：从定稿的牛熊两份 md（可选收盘 CSV 与 `--cycles-json`）生成当日配对的 HTML 速览页，含全历史牛熊总图与（传 `--pe-file` 时）滚动 P/E 分位图。
- `references/methodology.md`：确认与作废规则及取值依据、反弹（牛市待确认）与历史同类情形、P/E 拆分与估值格、均值口径、更新检查表。
- `assets/monitor-index-cycle-bull-template.md`：新指数牛市表模板。
- `assets/monitor-index-cycle-bear-template.md`：新指数熊市表模板。
