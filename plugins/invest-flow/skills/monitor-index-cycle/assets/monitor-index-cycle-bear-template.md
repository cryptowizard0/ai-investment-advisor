# {{INDEX_NAME}}历史熊市周期

> **分析日期：{{ANALYSIS_DATE}}；行情数据截至：{{MARKET_DATA_DATE}}。**
>
> **结论：{{ONE_LINE_CONCLUSION}}** {{CONCLUSION_DETAIL，含"当前牛市确认线为 **数值**"；若无进行中熊市则写"当前熊市确认线为 **数值**"}}
>
> **当前位置：最新收盘 {{LATEST_CLOSE}}（{{MARKET_DATA_DATE}}），较本轮{{最低/最高}}收盘 {{RUNNING_EXTREME}}（{{EXTREME_DATE}}）{{OFFSET_PCT}}；{{牛市/熊市}}确认线 {{CONFIRM_LEVEL}}，还需{{上涨/下跌}} {{DISTANCE_PCT}}{{；反弹观察：作废线 {{VOID_LINE}}，还需下跌 {{VOID_DISTANCE_PCT}}；转牛线 {{SETTLE_LINE}}，还需上涨 {{SETTLE_DISTANCE_PCT}}；转牛观察日 {{SETTLE_DATE}}（仅反弹（牛市待确认）时写这一段）}}。**

## 一分钟白话速读

{{3-5 条编号大白话，每条写成 `1. **一句话结论（≤30 字）。** 细节……`：现在处于什么状态（反弹待确认时说清上一轮熊市可能还没走完）、本轮走了多远多久、和历史均值比如何、离转向确认线还有多远、哪些读数会改变状态。只写状态、分界和历史次数，不写操作建议或概率。含进行中周期的那张表最后两条固定为 `**天数：本轮X市已走 N 天，历史中位数 M 天，走到约 P%。**` 与 `**估值：PE TTM V 倍，低于/高于 N 年中位数 M 倍（处于 P% 分位）。**`（默认 10 年窗口，与 `pe_decompose.py` 对齐；样本不足写 `YYYY 年以来`，无同源序列如实写明）。HTML 速览页据此抽取，并重算这两条。}}

## 熊市周期表

作废线、转牛线、牛市确认线和熊市确认线（转熊裁决线）是固定规则算出的状态分界，不是买卖点。

口径：收盘价 close-to-close 20% 确认；熊市里涨满 20% 但半年内又跌破起涨点、且没超过熊市起点的反弹已作废，熊市连续计算（见下方"作废的反弹"）。熊市本身不作废。

<!-- cycle-table:start -->
| 序号 | 起始日 | 终止日/当前最低日 | 持续天数 | 幅度 | 起始 P/E | 结束 P/E | 估值变化 | 隐含盈利变化 | 类型 | 主要原因 |
|:--:|:--:|:--:|--:|--:|--:|--:|--:|--:|:--:|:--|
| 本轮至今 | {{START_DATE}} | {{EXTREME_DATE}} | {{DAYS}} | {{RETURN}} | {{START_PE}} | {{END_PE}} | {{PE_CHANGE}} | {{EARNINGS_CHANGE}} | {{估值杀/盈利杀/—}} | {{CAUSE}} |
<!-- cycle-table:end -->

## 作废的反弹

按 `calculate_cycles.py` 输出的作废清单填写；没有则写"无"。

| 起涨日 | 见顶日 | 持续天数 | 涨幅 | 确认日 | 作废日 | 所在熊市 |
|:--:|:--:|--:|--:|:--:|:--:|:--:|
| {{RALLY_START}} | {{RALLY_PEAK}} | {{DAYS}} | {{RETURN}} | {{CONFIRMED}} | {{VOIDED}} | {{BEAR_SEQ}} |

## 当前状态与计算依据

{{CURRENT_STATUS_AND_CALCULATION}}

## P/E 口径

{{PE_METHODOLOGY，写明 P/E 只作注释，不参与牛熊判定}}

## 数据来源

{{SOURCES}}

## 免责声明

本表为公开数据的客观整理与周期统计，不构成投资建议。
