# 取数与查证

每个指标的口径以 `assets/indicators.json` 的 `how` 为准。这里写去哪里找、容易错在哪。

优先用当前会话的 Firecrawl 技能，不可用时用内置网页搜索。搜索摘要只是线索，填进 draft 前打开原页核对。

| 指标 | 去哪里找 | 容易错在哪 |
|---|---|---|
| `orcl_cds` | 路透社转述 Markit、彭博转述；[American Compute 汇总](https://www.amcompute.com/insights/coreweave-and-oracle-cds) 列出日期和原始出处 | 不同数据商同一天能差十几 bp。只有一个二手来源、日期含糊的新数字不要用，宁可用稍旧但有日期的 |
| `bond_cover` | 彭博、路透社关于定价的报道；[Yield Theory 发债清单](https://www.yieldtheory.app/research/hyperscaler-bond-issuance) 用来确认哪一笔是最近的 | 报道多用峰值认购额，定价收窄后会缩水。统一用峰值；欧元债和美元债分开 |
| `orcl_new_issue` | SEC EDGAR 的 FWP（甲骨文 CIK 1341439），看 “Spread to Benchmark Treasury” | 发行时的利差，不是二级市场现在的利差 |
| `gpu_rent_1m`、`gpu_breadth` | 自动 | 先更新 GPU 租金缓存，否则会偏旧 |
| `capex_stance` | 四家季报、电话会和 8-K；[Yield Theory 各公司页](https://www.yieldtheory.app/research/ai-capex/microsoft) 列出历次指引 | 微软按财年披露，看它给的自然年数字；亚马逊是现金口径，微软和 Meta 含融资租赁，只比各自前后，不跨公司比 |
| `search_yoy` | Alphabet 8-K 附件 99.1 的 “Google Search & other” | 不要误用 Google Services 或总收入增速 |
| `anth_ipo_disc` | 自动 | 拆股后基准价要改 |

两次财报之间，也要查有没有公司在电话会以外改口，例如 8-K、投资者会议、发债说明书。

`source` 写一句中文：谁说的、什么数字、转述自谁。例：「彭博数据，American Compute 转引，12 月 15 日 376bp」。
