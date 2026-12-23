# 数据来源

## 自动抓取（`gpu_rental.py fetch`）

| 来源 | 内容 | 用途 | 注意 |
|---|---|---|---|
| [Silicon Data](https://www.silicondata.com/products/silicon-index) | H100 / H200 / B200 / B300 新云指数，各 30 天日线；H100 大云指数最新值 | 主指数 | 只读页面里的日线表。同页 FAQ 里的「当前价」是旧的；「7D」标签实际接近四周涨幅，都不能用 |
| [Ornn OCPI](https://data.ornn.com/preview) | 同四张卡的日结算价，约 3 个月 | 核对方向 | 按成交量加权的成交价，单日跳动大，脚本用 7 日均值算涨跌 |

两家口径不同：Silicon Data 把合同调整到统一标准，Ornn 用实际成交。同一张卡的价格可以差三成以上，不要拼成一条线，也不要取平均。

Silicon Data 少于 3 张卡可用时，脚本自动改用 Ornn 作主指数，页面会显示来源名称。

## 手工查证

**其他口径报价**（写进 `quotes`，只看量级，不参与判断）

- [Thunder Compute](https://www.thundercompute.com/blog/ai-gpu-rental-market-trends)：新云与大云报价中位数。它自己卖算力，同页 FAQ 与主表的数字可能不一致，以主表为准。
- [Akash](https://akash.network/the-bid/h100-rental-price-2026-cost-per-hour/)：各家 H100 标价，记录页面写的核验日期。
- [AIMultiple](https://aimultiple.com/gpu-index)：页面可能只有各型号最低标价，不要当作中位数。

**领先指标**（写进 `signals`，2–5 条，选本周有变化或最能说明问题的）

| 指标 | 看什么 | 偏紧 | 转松 |
|---|---|---|---|
| 长期合同价 | 一年期以上合同相对现货的折扣 | 折扣收窄 | 折扣扩大 |
| 远期曲线 | Silicon Data 博客公布的 12、36 个月价格 | 远期贴水收窄 | 远期贴水扩大 |
| 新云财报 | CoreWeave、Nebius 的续约价、可售算力 | 续约涨价、卖光 | 空置、降价、转租 |
| 高带宽内存（HBM） | TrendForce 合同价；预测和已成交要分开写 | 涨价 | 降价 |
| 云厂商资本开支 | 微软、谷歌、亚马逊、Meta 指引 | 需求继续扩张 | 下调；注意开支增长之后也会变成供给 |
| 新一代显卡交付 | Rubin 等的交付时间 | 推迟 | 提前 |

建议搜索词：`H100 rental price this week`、`B200 rental price index`、`GPU rental long-term contract price`、`HBM contract price`、`CoreWeave renewal pricing`。
