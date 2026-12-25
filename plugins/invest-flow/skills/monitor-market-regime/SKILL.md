---
name: monitor-market-regime
description: "Read-only index market-regime synthesis (只适用于指数，不用于个股、ETF 和自定义小篮子) combining monitor-index-cycle (primary bull/bear state), monitor-nhnl-bottom (auxiliary turning-point breadth prompts), and monitor-index-valuation (shared 10-year valuation cache, display only). Use for 周期判断, 指数牛熊×宽度×估值汇总, 检查 SOX/NDX/SPX/科创50 当前周期阶段与宽度是否冲突, or generating multi-index regime comparison reports."
---

# Market Regime Index Synthesis（周期判断）

**本 skill 只适用于指数**，不适用于个股、ETF 和自定义小篮子。适用性由 `assets/index-registry.json` 决定；未登记代码、ETF、个股与名义成分 < 20 只的篮子一律报错退出并给出替代建议。

在 `monitor-index-cycle`、`monitor-nhnl-bottom`、`monitor-index-valuation` 三个独立子 skill 之上做**只读汇总**，不合并它们的数据源与口径，也不重算任何子指标。回答四个问题：现在处于牛熊周期哪个阶段、宽度有没有提示拐点、两者冲突时看哪条线裁决、历史上同类情形后来怎样。只陈述状态、分界和历史统计，不告诉读者该怎么操作。

核心原则（详见 `references/regime-rules.md`）：

1. **cycle 定牛熊**：标题中的「牛市 / 反弹（牛市待确认）/ 熊市」只来自 `monitor-index-cycle`。
2. **nhnl 只提示拐点**：以附加提示形式出现，不独立宣称牛熊。
3. **冲突只作提示**：写明宽度与周期不一致的事实和裁决线，不改写牛熊状态，也不给操作建议。
4. **估值只展示**：给出 10 年分位与盈利周期失真提示，不影响牛熊状态。
5. **不打分**：不输出 0–100 置信度或高/中/低档位。
6. **只写历史次数，不估概率**：待确认反弹写「历史同类情形共 N 次，其中 X 次后来升级为牛市」，由 `calculate_cycles.rally_history()` 从周期数据算出；少于 10 次只写「样本不足」。
7. **不重算指标**：复用子 skill 函数、解析器与固定缓存。

输出目录：`./output/monitor/`，文件名：`monitor-market-regime-{CODE}-{YYYY-MM-DD}.md` 与 `monitor-market-regime-{CODE}-{YYYY-MM-DD}.html`；渲染 HTML 时同时写出同名快照 `.json`（已存在时追加 `(1)`、`(2)`，不覆盖）。

## Workflow

### 第 0 步：校验适用范围

- 使用 `assets/index-registry.json` 校验目标代码（别名大小写不敏感，统一映射到标准代码 `{CODE}`，如 `STAR50` → `000688`、`纳指` → `NDX`）。
- 宽基完整适用；板块/行业适用并在顶部标注代表范围（如「只代表半导体行业，不代表大盘」）；名义成分 20–99 只另加「宽度样本小，单只股票影响大」提示（与类型无关）。
- ETF 提示改用对应指数；个股提示改用 `research-*` 或 `chain-alpha-position-plan`；未登记或名义成分 < 20 只直接报错退出。

### 第 1 步：读取固定缓存与子报告

先刷新数据，不要另写抓数脚本（退出码非 0 时按输出处理过期或落后的数据）：

```bash
python plugins/invest-flow/skills/market-data-router/scripts/refresh_index_data.py --code {CODE}   # 全部指数用 --all
```

它只更新下表的指数收盘和估值，以及计算宽度要用的成分股日线；周期 JSON 和每日宽度仍需分别用 `calculate_cycles.py`、`build_nhnl.py` 重算。

| 数据 | 固定位置 | 来源 |
|---|---|---|
| 指数收盘 | `output/cache/market-data/index-cycle/{CODE}-close.csv` | `market-data-router/scripts/index_closes.py fetch --code {CODE}` |
| 周期 JSON | `output/cache/market-data/index-cycle/{CODE}-cycles.json` | `calculate_cycles.py --format json` |
| 每日宽度 | `output/cache/market-data/nhnl/nhnl_daily_{CODE}.csv` | `build_nhnl.py --preset {code} --cache-dir` |
| 估值序列 | `output/cache/market-data/index-valuation/{VAL_CODE}-pe.csv` | `market-data-router/scripts/index_valuation.py` 共用缓存 |

- 设置了 `INVESTFLOW_CACHE_DIR` 时，上表的 `output/cache/market-data` 换成该目录（也可用 `--cache-root` 指定）。
- 宽度状态通过 `monitor-nhnl-bottom/scripts/render_nhnl_html.py` 的 `parse_report()` 读取同周 `monitor-nhnl-bottom-{CODE}-*.md`，同时保留脚本状态与人工复核状态。
- 检查新鲜度：cycle 需等于最新完整交易日；nhnl 需与 cycle 在同一 ISO 周（否则标「过期」且不判冲突）；估值距 cycle 截止日超过 14 天标「过期」但仍展示。
- 缺宽度数据的登记指数允许继续运行，宽度栏写「无数据」，不判冲突。

### 第 2 步：运行汇总脚本

先阅读 `references/regime-rules.md`，再运行：

```bash
python plugins/invest-flow/skills/monitor-market-regime/scripts/build_regime.py \
  --code SOX \
  --format markdown \
  --write
```

- 多指数对照：追加 `--compare NDX`（可重复）。
- 指定截止日或报告文件：`--as-of YYYY-MM-DD`、`--latest-trading-day YYYY-MM-DD`、`--cycles-json`、`--close-file`、`--cycle-bull-report`、`--nhnl-csv`、`--nhnl-report`、`--prev-nhnl-report`、`--valuation-file`。
- 明确指定周状态：`--week-in-progress` 或 `--week-complete`（默认按日期自动判断）。
- 输出结构化 JSON：`--format json`。

### 第 3 步：由 AI 撰写「核心结论」、核对成稿并生成 HTML 速览页

- 模板见 `assets/report-template.md`，确保完整包含：0. 适用范围标注、**核心结论（AI 一句话总结 + 2–3 条核心锚点）**、1. 一分钟白话速读（3–5 条）、2. 阶段卡、3. 三维读数卡、4. 历史同类情形（仅待确认时，紧跟阶段卡）、5. 冲突解读（有提示 / 待观察 / 过滤说明时）、6. 关键价位梯子（含 `转牛观察日` 与梯子下方的 NH-NL 非点位触发条件）、7. 下次复查条件、8. 可选多指数对照、9. 免责声明。
- **固化步骤（AI 总结 `## 核心结论`）**：`build_regime.py --write` 会生成带默认占位结论的 Markdown 初稿；**在运行 `render_regime_html.py` 之前，agent 必须结合本次周期定性、裁决线点位、10 年估值分位、宽度状态与历史同类情形（若有）润色/改写 `## 核心结论`**，要求：
  1. **首段一句话直答**：说清现在处于牛市 / 熊市 / 反弹（牛市待确认），不写「疑似见底」；若为待确认阶段，照抄初稿里「历史同类情形共 N 次……」那一句（样本不足时照抄「样本不足」），**不得换算成百分比、概率或「大概率」这类说法**；
  2. **下附 2–3 条短锚点**：点明状态分界（升级、作废或转熊的点位）和仍在变化的事实（如盈利、宽度）；
  3. **网页阅读友好**：面向只看 HTML 页面的读者，**严禁在结论中出现 `.md` / `.csv` / `.json` 等文件名引用**，不输出置信度打分，不修改既有周期状态；
  4. **不写操作建议和方向判断**：不出现「不追涨」「控制仓位」「以防守为主」「看涨」这类说法，换个说法也不行（如「保持在场」「不宜抢跑」）。`build_regime.py` 和 `render_regime_html.py` 写文件前会用 `market-data-router/scripts/report_wording.py` 检查，命中就报错退出；关键词只能挡住常见写法，仍要自己通读一遍。
- Markdown 成稿定稿后，运行离线 HTML 速览页渲染脚本（只读本地缓存，不联网，自动提取 `## 核心结论` 醒目渲染在三维读数卡下方的说明框顶部，并链接回文字版报告与已存在的子报告）：

```bash
python plugins/invest-flow/skills/monitor-market-regime/scripts/render_regime_html.py \
  --report output/monitor/monitor-market-regime-SOX-2026-12-22.md
```

- 同一次运行会写出与 HTML **同名**的快照 JSON（如 `…-SOX-2026-12-22(1).html` 配 `…-SOX-2026-12-22(1).json`），内容与 `build_regime.py --format json` 同结构，截止日与该页面一致，供网站发布等下游程序读取，不必从 HTML 反解析。`conclusion.authored` 标明页面上的「核心结论」是否已由 agent 改写；仍是脚本初稿时为 `false`。`history` 只由渲染脚本写入，供网站主页使用：历次牛熊分段（进行中的一轮止于本轮极值）、已结束牛市 / 熊市的次数与中位幅度（数据里的首轮也计入，个别周期报告手工排除首轮时会略有出入）、近 10 年周收盘与 P/E、近 156 周宽度比率，截止日均与页面一致。没有周期数据时为 `null`，缺收盘、P/E 或宽度缓存时对应序列为空。它体积大，写报告时不必读取。

- `--report` 模式按报告头部隐藏标记 `<!-- regime-inputs: … -->`（无标记的旧报告退回 `行情数据截至`）钉住原报告的行情 / 宽度截止日重建快照，缓存后续更新也不会让 HTML 与所链 `.md` 结论错位；显式传入的 `--as-of` 等参数优先。
- 也支持直接传 `--code SOX` 或 `--snapshot-json <path>`；此时自动链接同日、同行情截止日的 `monitor-market-regime-{CODE}-{YYYY-MM-DD}.md`（取最新修订版）。缺数据时显示「无数据」占位，且不挂该维度的子报告链接；子报告链接只取分析日及之前的文件。
- HTML 只覆盖单一指数：顶部先展示三维读数卡（突出周期主判定与 10 年估值分位），紧接说明框顶部醒目展示 AI 撰写的「核心结论」（自动读取报告 `## 核心结论` 段落），下方写明当前状态与裁决线、分层宽度辅助提示（仅强宽度信号高亮，状态说明/待观察/未验证保持低对比）、估值分位说明及待确认反弹的历史同类情形（次数、定义、样本范围和局限直接显示，样本清单折叠）；随后为直接展开且零内部术语（不出现 `monitor-index-cycle` 等 skill 名）的白话速读、全宽价格主图与 10 年 TTM P/E 估值分位图、关键价位梯子与下次复查条件、独立的「宽度辅助参考（NH-NL）」区块（简述数据条 + 周比率图 + 非点位触发条件），27 格冲突矩阵（含当前格冲突解读）默认折叠收纳至页面底部附录；多指数对照只在 Markdown（`build_regime.py --compare`）中输出。
- 在 agent 会话中交付生成的中文 Markdown 报告与 HTML 速览页路径及核心摘要；如需补充人工复核背景，仅引用子报告既有事实，不修改周期状态、提示类别或历史次数。

### 第 4 步：验收检查

- [ ] 标题中的牛熊状态与 `monitor-index-cycle` JSON 完全一致。
- [ ] 报告不含任何置信度打分（0–100 或高/中/低档位）。
- [ ] 每条提示均写明裁决线；首次出现分界线处写明「不是买卖点」；牛市无提示时写明「没有预警不等于安全」。
- [ ] 待确认反弹只写历史次数，N、X 与报告里的样本清单一致；样本不足时没有任何次数或比例。
- [ ] `report_wording.py` 检查通过，通读后也没有换了说法的操作建议。
- [ ] nhnl 与 cycle 不在同一周时标「过期」且未判冲突；脚本与复核状态不一致时两者都列出并按复核判断。
- [ ] 估值仅展示 10 年分位与失真提示（盈利周期股固定提醒），未影响牛熊状态。
- [ ] 已由 AI 撰写/润色 `## 核心结论`（一句话直答当前所处阶段 + 2–3 条关键锚点，无 `.md` 文件名引用），并在 HTML 说明框顶部醒目展示。
- [ ] 快照 JSON 与 HTML 同名成对，`conclusion.authored` 为 `true`。
- [ ] 已写入 `output/monitor/monitor-market-regime-{CODE}-{YYYY-MM-DD}.md` 与 `.html`（未覆盖旧文件，HTML 自包含且链接可打开）。

## Output Requirements

- 中文输出；保留 P/E、TTM、NH-NL、ISO、ETF 等常用英文术语。
- 严格遵守 `assets/report-template.md` 必选章节。
- 结尾免责声明：`本报告为公开数据的客观汇总与规则提示，不构成投资建议。`

## Resources

- `assets/index-registry.json`：指数登记表、别名、代表范围、成分数、ETF 跳转与已知个股清单。
- `assets/report-template.md`：第一期 Markdown 报告模板。
- `references/regime-rules.md`：七条原则、27 种冲突矩阵、6 条细则、价位梯子与历史回放依据/局限。
- `scripts/build_regime.py`：只读汇总脚本（适用范围校验、日期对齐、冲突规则、价位梯子、Markdown/JSON 输出）。
- `scripts/render_regime_html.py`：离线单文件 HTML 速览页渲染器（代表范围徽标、顶部三维读数卡、主次分离的状态横幅、白话速读、全宽价格主图与 10 年估值分位图、价位梯子与下次复查条件、NH-NL 宽度辅助参考区块（简述数据条 + 周比率图 + 非点位触发）、页面底部默认折叠的 27 格冲突矩阵附录，链接回 md 与子报告；快照参数与 `build_regime.py` 共用同一套 CLI 定义）。
- `scripts/replay_regime.py`：历史回放脚本（复用 `calculate_cycles.detect()` 与 `build_nhnl.classify()` 复现统计）。
