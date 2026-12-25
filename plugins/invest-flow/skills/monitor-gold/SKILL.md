---
name: monitor-gold
description: "Weekly gold risk monitor: seven script-fetched indicators in five dimensions (real rates, hedge-fund crowding, silver speculation, futures premium over Treasury yields, gold vs S&P 500) scored 0-100 into one risk score with 30/60/80 zones, change versus the previous run, sourced pricing anchors, a plain-language HTML page and a snapshot; stop-loss, position and options advice stays in the Markdown report. Use for 黄金监控, 黄金风险, 金价泡沫, 黄金泡沫风险评分, 实际利率与金价, 黄金持仓拥挤, 金银比, 黄金止损与仓位建议, or updating the gold risk report."
---

# Gold Risk Monitor（黄金监控）

每周回答一个问题：现在的金价，承受着多大压力？看五个方面：利率侵蚀、多头拥挤、白银投机、期货溢价、相对估值。

脚本负责取数、打分、加权、区间和对比；你负责查证支撑金价的因素、写判断。不要手工改脚本算出的数字，也不要自己上网找读数代替脚本。

输出目录 `./output/monitor/`，每次三个同名文件（已存在则整组加 `(1)`、`(2)`，不覆盖）：

- `monitor-gold-{YYYY-MM-DD}.md`：完整报告，只有它含操作建议
- `monitor-gold-{YYYY-MM-DD}.html`：网页，单文件、离线可开，给非专业读者看
- `monitor-gold-{YYYY-MM-DD}.json`：快照，供网站发布和下一期对比判断

七个指标的权重、标尺、过期天数和取数口径只写在 `assets/indicators.json`。

## Workflow

### 1. 频率检查

```bash
python plugins/invest-flow/skills/monitor-gold/scripts/gold.py due
```

每周一次。持仓报告通常在美东周五下午公布，新加坡时间周六上午以后运行能用上最新一期。日期按新加坡时间，也可用 `--date` 指定，之后每步用同一个日期。

退出码 3 表示距上次例行更新不足 7 天：定时任务只输出那一行提示就结束。发生重大事件（美联储决议、CPI 意外、地缘冲突、金价或实际利率剧烈波动）或用户要求立即更新时可以提前运行，第 2 步加 `--trigger "原因"`。原因会显示在报告和网页上，只写发生了什么事，不写操作建议；提前运行不影响每周的节奏。

### 2. 取数并记录

```bash
python plugins/invest-flow/skills/market-data-router/scripts/index_closes.py fetch --code SPX
python plugins/invest-flow/skills/monitor-gold/scripts/gold.py record
python plugins/invest-flow/skills/monitor-gold/scripts/gold.py show
```

历史在 `output/cache/market-data/gold/readings.json`（设置了 `INVESTFLOW_CACHE_DIR` 时在它下面的 `gold/`），只追加，旧行不改。当天的读数有错，来源修好后用 `record --replace` 重取；重取时仍失败的来源沿用更早一次的读数，不会留下被更正的那个。

- 某个来源失败时，其他指标照常更新，失败的沿用上次读数，报告会标明。把失败原因写进 notes 的 `missing`。
- 首次运行缺任何一项都不会记录。告诉用户缺什么，不要估算，也不要手工补数。

来源、口径和常见故障见 `references/data-sources.md`。

### 3. 查证支撑因素

金价靠什么撑着，脚本算不出来。查三项：地缘风险、利率环境（美联储的方向和市场预期）、央行购金。每项要有一个写明日期的来源，优先用美联储、世界黄金协会等一手来源。优先用当前会话的 Firecrawl 技能，不可用时用内置网页搜索；搜索摘要只是线索，引用前打开原页核对。

### 4. 写判断

复制 `assets/notes-template.json` 到历史文件旁边的 `notes-{日期}.json` 后填写。先看 `show` 的结果，再读完 `references/judgment-rules.md` 动笔。

止损位、仓位和期权建议只写在 `strategy` 里，脚本只把它放进 `.md`。别的字段出现止损、清仓、减仓、看跌这类词会被拒绝；描述持仓时写明是谁，例如「对冲基金减仓」「对冲基金仓位占 28.5%」可以通过。

### 5. 生成

```bash
python plugins/invest-flow/skills/monitor-gold/scripts/render_gold.py \
  --notes output/cache/market-data/gold/notes-YYYY-MM-DD.json
```

脚本会一次列出 notes 的全部问题。改 notes 重跑，不要改生成的文件。

### 6. 检查并汇报

- 打开网页，在桌面和手机宽度各看一遍：文字不溢出，大标题与风险分、区间不矛盾。
- 通读网页文字，确认没有操作建议。关键词检查只能挡住常见写法，挡不住换个说法的建议。
- 用中文简报汇报：风险分和较上次的变化、所在区间、变化最大的两个指标和原因、最弱的支撑因素、操作建议、哪些没取到。风险分跨过区间时，第一行写【区间变化】。

## 边界

- 风险分衡量「压力有多大」，不预测涨跌，标尺也没有证明能预测回调。不要写成概率。
- 只用收盘数据，不做实时行情和盘中更新。
- 金银和期货价格来自 Yahoo Finance，条款规定未经书面许可不得转发。没有许可，不要把报告放到别人能打开的网站上。
