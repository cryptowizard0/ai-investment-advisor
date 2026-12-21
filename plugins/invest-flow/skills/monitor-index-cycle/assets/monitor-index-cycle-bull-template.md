# {{INDEX_NAME}}历史牛市周期

> **分析日期：{{ANALYSIS_DATE}}；市场数据截至 {{MARKET_DATA_DATE}} 收盘。**
>
> **结论：{{ONE_LINE_CONCLUSION}}** {{CONCLUSION_DETAIL，含"当前熊市确认线为 **数值**"}}
>
> **当前位置：最新收盘 {{LATEST_CLOSE}}（{{MARKET_DATA_DATE}}），较本轮最高收盘 {{RUNNING_PEAK}}（{{PEAK_DATE}}）{{DRAWDOWN_PCT}}；熊市确认线 {{BEAR_CONFIRM_LEVEL}}，还需下跌 {{DISTANCE_PCT}}{{；牛市待定：作废线 {{VOID_LINE}}，还需下跌 {{VOID_DISTANCE_PCT}}；坐实线 {{SETTLE_LINE}}，还需上涨 {{SETTLE_DISTANCE_PCT}}；坐实日 {{SETTLE_DATE}}（仅牛市待定时写这一段）}}。**

## 一分钟白话速读

{{3-5 条编号大白话，每条写成 `1. **一句话结论（≤30 字）。** 细节……`：现在处于什么状态（牛市待定时说清"可能只是反弹"）、本轮走了多远多久、和历史均值比如何、离作废线/坐实线/转向确认线还有多远、接下来盯什么。含进行中周期的那张表最后两条固定为 `**天数：本轮X市已走 N 天，历史中位数 M 天，走到约 P%。**` 与 `**估值：PE TTM V 倍，低于/高于 N 年中位数 M 倍（处于 P% 分位）。**`（默认 10 年窗口，与 `pe_decompose.py` 对齐；样本不足写 `YYYY 年以来`，无同源序列如实写明）。HTML 速览页据此抽取，并重算这两条。}}

## 牛市周期表

口径：收盘价 close-to-close 20% 确认；涨满 20% 后半年内跌破起涨点、且没超过前一轮熊市起点的反弹已作废并入熊市（见熊市表"作废的反弹"）。

<!-- cycle-table:start -->
| 序号 | 起始日 | 终止日/当前最高日 | 持续天数 | 幅度 | 起始 P/E | 结束 P/E | 估值变化 | 隐含盈利变化 | 主要原因 |
|:--:|:--:|:--:|--:|--:|--:|--:|--:|--:|:--|
| 本轮至今 | {{START_DATE}} | {{EXTREME_DATE}} | {{DAYS}} | {{RETURN}} | {{START_PE}} | {{END_PE}} | {{PE_CHANGE}} | {{EARNINGS_CHANGE}} | {{CAUSE}} |
<!-- cycle-table:end -->

## 待定牛市：坐实还是作废

{{仅当本轮牛市处于待定状态时保留本节，否则删除。}}

| 线 | 数值 | 距最新收盘 | 含义 |
|:--|--:|--:|:--|
| 作废线 | {{VOID_LINE}} | {{VOID_DISTANCE_PCT}} | 收盘跌破即作废成反弹，前一轮熊市延续 |
| 坐实线 | {{SETTLE_LINE}} | {{SETTLE_DISTANCE_PCT}} | 收盘超过即坐实新牛市 |
| 坐实日 | {{SETTLE_DATE}} | — | 此后再创本轮新高也算坐实 |
| 熊市确认线 | {{BEAR_CONFIRM_LEVEL}} | {{DISTANCE_PCT}} | 跌满 20% 确认新熊市 |

{{结局概率：点估计 + 合理区间 + 主要依据（事件统计、估值格），按 references/methodology.md 第 2.2、4.2 节写；注明样本小、只是粗略参考。}}

{{估值格：所在格、低点 P/E 与分位（注明分位样本起点）、前一轮熊市的 P/E 与隐含盈利变化、隐含 TTM 盈利近 13 周趋势、"盈利是否拐头"跟踪项。}}

## 当前状态与计算依据

{{CURRENT_STATUS_AND_CALCULATION}}

## P/E 口径

{{PE_METHODOLOGY，写明 P/E 只作注释和概率修正，不参与牛熊判定}}

## 数据来源

{{SOURCES}}

## 免责声明

本表为公开数据的客观整理与周期统计，不构成投资建议。
