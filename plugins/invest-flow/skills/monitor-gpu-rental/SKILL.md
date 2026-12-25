---
name: monitor-gpu-rental
description: "Weekly GPU rental price (compute cost) monitor for H100 / H200 / B200 / B300: two public daily indices (Silicon Data, Ornn OCPI) cross-checked against each other, leading signals (long-term contracts, forward curve, HBM, capex, neocloud capacity), current readings with four-week changes and the rules that would relabel them (no market view, no target range), and a concise plain-language HTML page. Use for 算力监控, GPU 租金, 显卡租赁价格, 算力价格周报, H100/B200 租金走势, 算力是紧还是松, or updating the weekly GPU rental report."
---

# GPU Rental Monitor（算力监控）

每周回答三个问题：租一张 AI 显卡现在多少钱、过去四周涨了还是跌了、接下来盯什么。只陈述读数和有出处的事实，不预测价格，不给目标区间。

脚本负责所有价格、涨跌、走势和改判条件；你负责查证背景、写事实说明。不要手工改脚本算出的数字。

输出目录 `./output/monitor/`，每次三个同名文件（已存在则整组加 `(1)`、`(2)`，不覆盖）：

- `monitor-gpu-rental-{YYYY-MM-DD}.md`：完整报告
- `monitor-gpu-rental-{YYYY-MM-DD}.html`：网页，单文件、离线可开，给非专业读者看
- `monitor-gpu-rental-{YYYY-MM-DD}.json`：快照，下一期靠它写出「上期为……」

## Workflow

### 1. 更新价格

```bash
python plugins/invest-flow/skills/monitor-gpu-rental/scripts/gpu_rental.py fetch
python plugins/invest-flow/skills/monitor-gpu-rental/scripts/gpu_rental.py show --as-of YYYY-MM-DD
```

- 缓存固定在 `output/cache/market-data/gpu-rental/series.csv`，只增不删。公开页面只给最近 30 天（Silicon Data）和 3 个月（Ornn），更长的历史靠每周累积，不要删缓存。
- 某一项抓取失败会打印「未更新」并沿用旧值；把它写进 `missing`。全部失败时停下来告诉用户，不要用旧数据出新报告。
- 一年前的对照点缺失时，用 `gpu_rental.py add` 补录指数官方文章里公布过的历史值，必须带 `--url`。

### 2. 查背景

按 `references/data-sources.md` 查领先指标和其他口径报价，优先用当前会话的 Firecrawl 技能，不可用时用内置网页搜索。

- 只写有出处、有日期的数字；抓不到就写进 `missing`，不要估。
- 搜索摘要只是线索，写进报告前打开原页核对。只看到转述的，要写明是转述。
- 公司对自己业务的说法（卖光、涨价），写明是公司自己的说法。

### 3. 写 notes

复制 `assets/notes-template.json` 到 `output/cache/market-data/gpu-rental/notes-{YYYY-MM-DD}.json` 后填写。内容规则和写法见 `references/judgment-rules.md`，动笔前读完。

### 4. 生成

```bash
python plugins/invest-flow/skills/monitor-gpu-rental/scripts/render_gpu_rental.py \
  --notes output/cache/market-data/gpu-rental/notes-YYYY-MM-DD.json
```

脚本会一次列出 notes 的全部问题（超过 40 个汉字、缺来源、缺日期等），并拒绝操作建议、涨跌看法和目标区间。改 notes 重跑，不要改生成的文件。

### 5. 检查并汇报

- 打开网页，在桌面和手机宽度各看一遍：文字不溢出，图上的标签不重叠。
- 核对大标题、要点与页面上的涨跌数字、市场状态不矛盾。
- 用 150 字以内的中文汇报：H100 / H200 / B200 最新值与周变化、一个最重要的信号、走势有没有变、哪些来源没抓到。

## 边界

- 租金涨跌不等于相关股票涨跌。要研究公司，转 `research-stock`；要找板块，转 `monitor-ai-infrastructure`。
- 两家指数的条款（[Silicon Data](https://www.silicondata.com/terms-of-use)、[Ornn](https://data.ornn.com/terms)，2026-12-23 查阅）都限制未经书面同意的展示、转发、自动下载和存成数据库。没有书面同意，不要把报告放到别人能打开的网站上；长期自动抓取前也应先取得同意。
