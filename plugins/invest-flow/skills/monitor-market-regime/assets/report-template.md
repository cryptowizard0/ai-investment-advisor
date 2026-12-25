# {INDEX_NAME}（{CODE}）周期判断：{CYCLE_STATE}（{ANALYSIS_DATE}）

> **分析日期：{ANALYSIS_DATE}；行情数据截至：{CYCLE_DATA_DATE}。**

<!-- regime-inputs: {"analysis_date": …, "as_of": …, "latest_trading_day": …, "nhnl_as_of": …, "week_in_progress": …} -->
<!-- 上一行由 build_regime.py 自动写入，HTML 速览页据此复现截止日；不要手改或删除。 -->
<!-- regime-draft-conclusion: {脚本初稿结论的指纹} -->
<!-- 上一行由 build_regime.py 自动写入，用来判断「核心结论」是否已由 agent 改写；不要手改或删除。 -->

## 适用范围

- 标的：{INDEX_NAME}（标准代码 `{CODE}`），类型：{INDEX_TYPE}，名义成分数：{NOMINAL_CONSTITUENTS} 只。
- {SCOPE_BANNER_OR_BROAD_BASE_NOTE}
- {SMALL_SAMPLE_NOTE_IF_20_TO_99}
- 作废线、转牛线、牛市确认线和熊市确认线（转熊裁决线）是固定规则算出的状态分界，不是买卖点。

## 核心结论

**一句话总结：** {AI 基于周期定性、裁决线、估值分位、宽度状态与历史同类情形（若有）撰写的一句话状态陈述：直答当前是牛市、熊市还是反弹（牛市待确认）；待确认阶段照抄「历史同类情形共 N 次，其中 X 次后来升级为牛市……」或「样本不足」，不换算成比例或概率，不打分、不给操作建议、不出现 `.md` 文件名。}

- **{核心锚点 1，如升级条件 / 转熊条件}**：{结合具体点位与宽度/时间条件说明。}
- **{核心锚点 2，如作废条件 / 确认线}**：{结合具体作废线/确认线点位与距现价幅度说明。}
- **{核心锚点 3，如仍在变化的事实}**：{只写估值分位、盈利或宽度的已有读数。}

## 一分钟白话速读

1. **{现在是牛市、反弹（牛市待确认）还是熊市。}** {直接引用 cycle 定性，不被宽度或估值改写。}
2. **{宽度有没有提示拐点。}** {若无数据或跨周过期，明写不判冲突；若脚本与复核不同，两者都列并按复核判断。}
3. **{当前状态：周期状态；宽度提示。}** {写明会改变状态的收盘点位；牛市无提示时写明「没有预警不等于安全」。}
4. **{估值处于历史什么分位（仅展示）。}** {10 年分位及盈利周期失真提示；注明估值不改变牛熊状态。}

## 阶段卡

| 字段 | 结论 |
|---|---|
| cycle 状态（定牛熊） | {CYCLE_STATE} |
| 拐点提示 | {PROMPT_TEXT_OR_NONE} |
| 当前状态 | {STATE_LINE} |
| 裁决线 | {DECISION_LINE_TEXT} |
| 历史同类情形（仅待确认） | {RALLY_HISTORY_COUNTS_OR_INSUFFICIENT} |

{SAFETY_NOTICE_IF_BULL_WITHOUT_PROMPT}

## 历史同类情形

{仅待确认阶段，由脚本生成：次数或「样本不足」、同类情形的定义、样本范围、局限和逐次样本清单。不要手改数字。}

## 三维读数卡

| 维度 | 结论 / 读数 | 来源文件 | 数据日期 | 新鲜度 |
|---|---|---|---|---|
| 周期（`monitor-index-cycle`） | {CYCLE_SUMMARY} | `{CYCLE_SOURCE}` | {CYCLE_DATA_DATE} | {CYCLE_FRESHNESS} |
| 宽度（`monitor-nhnl-bottom`） | 脚本：{SCRIPT_STATE}；复核：{REVIEWED_STATE} | `{NHNL_SOURCE}` | {NHNL_DATA_DATE} | {NHNL_FRESHNESS} |
| 估值（`monitor-index-valuation` 共用缓存） | {VALUATION_SUMMARY} | `{VALUATION_SOURCE}` | {VALUATION_DATA_DATE} | {VALUATION_FRESHNESS} |

- 估值仅展示：单看 P/E 水平没有区分力，不调整上方牛熊状态。{CYCLICAL_NOTE_IF_APPLICABLE}

## 冲突解读

{CONFLICT_EXPLANATION_WHEN_PROMPT_OR_WATCH_OR_FILTER_APPLIES}

## 关键价位梯子

| 点位 | 较最新收盘 | 维度 | 含义 / 触发后果 |
|--:|--:|---|---|
| {LEVEL} | {DIST_PCT} | {KIND} | {MEANING} |

- 转牛观察日（仅反弹（牛市待确认））：{SETTLE_DATE_OR_NA}
- 估值分位点位按 `P/E 观测日收盘 × 目标分位 P/E ÷ 观测 P/E` 计算，假设盈利不变。
- NH-NL 非点位触发条件：
  - {NHNL_TRIGGER_ITEMS}

## 下次复查条件

- {NEXT_REVIEW_ITEMS}

## 多指数对照

{OPTIONAL_MULTI_INDEX_TABLE}

## 免责声明

本报告为公开数据的客观汇总与规则提示，不构成投资建议。不输出置信度打分；估值与宽度均不改写 `monitor-index-cycle` 的价格牛熊判定。
