---
name: monitor-ai-capex
description: "AI capital-expenditure risk monitor updated every three days: eight indicators in three pillars (financing, compute demand, payback) scored 0-100 and averaged into one coefficient with 30/50/70 zones, change versus the previous run, zone-crossing alerts, and a concise plain-language HTML page. Use for 资本开支监控, AI 资本开支风险, capex 风险, 云厂商开支会不会砍, 甲骨文 CDS, 大厂发债认购, AI 泡沫风险系数, or updating the AI capex risk report."
---

# AI Capex Risk Monitor（资本开支监控）

每三天回答一个问题：大厂砸钱建 AI 算力，这股劲还撑得住吗。看三头：钱借不借得到（融资端）、算力有没有人要（算力需求）、花出去赚不赚得回来（回报端）。

脚本负责打分、加权、区间和对比；你负责查读数、写判断。不要手工改脚本算出的数字。

输出目录 `./output/monitor/`，每次三个同名文件（已存在则整组加 `(1)`、`(2)`，不覆盖）：

- `monitor-ai-capex-{YYYY-MM-DD}.md`：完整报告
- `monitor-ai-capex-{YYYY-MM-DD}.html`：网页，单文件、离线可开，给非专业读者看
- `monitor-ai-capex-{YYYY-MM-DD}.json`：快照，供网站发布和下一期对比判断

八个指标的权重、标尺和取数口径只写在 `assets/indicators.json`。

## Workflow

### 1. 频率检查

```bash
python plugins/invest-flow/skills/monitor-ai-capex/scripts/ai_capex.py due
```

退出码 3 表示距上次不足 3 天：定时任务只输出那一行提示就结束，不做其他事。用户明确要求立即更新时可以继续，第 3 步加 `--force`。日期按新加坡时间，也可用 `--date` 指定，之后每步用同一个日期。

### 2. 取读数

```bash
python plugins/invest-flow/skills/monitor-gpu-rental/scripts/gpu_rental.py fetch
python plugins/invest-flow/skills/monitor-ai-capex/scripts/ai_capex.py draft
```

`draft` 写出 `output/cache/market-data/ai-capex/draft-{日期}.json`：两项 GPU 和 Anthropic 股价自动填好，其余标「待查」并预填上次的值。逐项按 `how` 查证，改好 `value`、`asof`、`source`、`url`。查证要求见 `references/data-sources.md`。

- 没有新数据就保留上次的 `value` 和 `asof`，页面会标「沿用上次」。
- 不编造、不估算。首次运行没有上次的值可用，查不到就停下来告诉用户。

### 3. 记录

```bash
python plugins/invest-flow/skills/monitor-ai-capex/scripts/ai_capex.py record
python plugins/invest-flow/skills/monitor-ai-capex/scripts/ai_capex.py show
```

历史在 `output/cache/market-data/ai-capex/readings.json`，只追加，旧行不改。当天填错了，改 draft 后用 `record --replace`。

### 4. 写判断

复制 `assets/notes-template.json` 到 `output/cache/market-data/ai-capex/notes-{日期}.json` 后填写。先看 `show` 的结果，再读完 `references/judgment-rules.md` 动笔。

### 5. 生成

```bash
python plugins/invest-flow/skills/monitor-ai-capex/scripts/render_ai_capex.py \
  --notes output/cache/market-data/ai-capex/notes-YYYY-MM-DD.json
```

脚本会一次列出 notes 的全部问题。改 notes 重跑，不要改生成的文件。

### 6. 检查并汇报

- 打开网页，在桌面和手机宽度各看一遍：文字不溢出，大标题与系数、区间不矛盾。
- 用中文简报汇报：综合系数和较上次的变化、所在区间、三个支柱的分数、变化最大的两个指标和原因、哪些没查到。系数跨过区间时，第一行写【区间变化】。直接给方向，不贴网址。

## 边界

- 系数衡量「开支会不会放慢」，不是股价涨跌的预测。要研究公司，转 `research-stock`；要找板块，转 `monitor-ai-infrastructure`；要看租金细节，转 `monitor-gpu-rental`。
- 两项 GPU 读数由 Silicon Data 和 Ornn 的指数算出，两家条款都限制未经书面同意的展示。没有同意，不要把报告放到别人能打开的网站上；详见 `monitor-gpu-rental` 的边界说明。
