---
name: market-data-router
description: "稳定金融数据源路由与降级策略。美股优先，分钟级(5m)行情，L1订单簿，期权/暗池用Polygon，Yahoo用于部分回填/兜底，港股/A股/期货降级处理。"
---

# Market Data Router (稳定数据源路由)

本 skill 用于**稳定获取分钟级/小时级/日级金融数据**并做**多数据源路由与降级**，满足：
- 美股优先（5m/1h/1d K 线 + L1 订单簿 + 期权 + 暗池）
- 港股/A股/期货降级（只保证 5m/1h/1d K 线）
- Yahoo 作为“部分数据补齐/兜底”

> 数据源选择与降级规则见 `references/provider-matrix.md`

## 输入

- `market`: `US` / `HK` / `CN` / `FUT`
- `symbol`: 交易标的（如 `TSLA` / `0700.HK` / `000001.SZ` / `ES`）
- `interval`: `5m` / `1h` / `1d` / `auto` (根据时间跨度自动选择)
- `data_types`: `bars` / `l1` / `options` / `darkpool`
- `time_range`: 起止时间（UTC 或市场本地时区）

## 核心策略（摘要）

- **美股期权 + 暗池**：只用 `Polygon`（主源）
- **美股 5m bars + L1**：优先 `AllTick`，失败则用 `Yahoo`（部分数据兜底）
- **港股 / A股 5m bars**：优先 `AllTick`，缺失则标记不可用（不伪造）
- **期货 5m bars**：优先 `AllTick`，如不可用再用 `Yahoo`（仅限其可覆盖品种）

## 执行流程

1. **加载配置**
   - 读取 `references/source-config.md` 中说明的环境变量或配置文件
   - 若关键 key 缺失：进入降级路径（不报错但标记 `quality_flags`)

2. **根据市场/数据类型选源**
   - 使用 `references/provider-matrix.md` 的路由表

3. **获取数据并标准化**
   - 统一输出字段格式（见 `references/field-schema.md`）
   - 支持 `5m` / `1h` / `1d`：若数据源仅提供 5m，则按请求粒度聚合

## 自动间隔选择 (auto)

- 规则：
  - 时间跨度 ≤ 10 天 → `5m`
  - 时间跨度 ≤ 60 天 → `1h`
  - 时间跨度 > 60 天 → `1d`
- 使用方式：`--interval auto`
- 可选参数：`--explain` 输出自动选择理由到 stderr

## 输出补充字段

`metadata` 中新增：
- `interval_mode`: `auto` / `manual`
- `auto_interval`: `{"selected": "...", "span_days": ...}`（仅 auto 模式）

4. **质量检查**
   - 缺失 bar 比例 > 5%：触发降级
   - 关键字段缺失：标记 `quality_flags`

5. **降级与回退**
   - 按 `references/fallback-policy.md` 执行
   - Yahoo 仅用于**部分数据补齐/兜底**

6. **缓存**
   - 建议缓存到 `./output/cache/market-data/`（如不存在可创建）
   - 缓存命中优先级 > 远端请求

## 输出

输出为统一结构（JSON/CSV/DF 皆可），包含：
- `source`（实际使用的数据源）
- `quality_flags`（缺失/降级/回退记录）
- 标准字段（见 `references/field-schema.md`）

## 共享缓存目录

指数监控的缓存（`daily-bars/`、`index-cycle/`、`nhnl/`、`index-valuation/`）默认在 `output/cache/market-data/`。设置环境变量 `INVESTFLOW_CACHE_DIR` 后，脚本改用该目录，多个 worktree 可共用一份。规则只写在 `scripts/cache_paths.py`。各 skill 文档里写死的 `output/cache/market-data/...` 路径参数此时也要换成该目录。

## 一键刷新指数数据

```bash
python plugins/invest-flow/skills/market-data-router/scripts/refresh_index_data.py --all
python plugins/invest-flow/skills/market-data-router/scripts/refresh_index_data.py --code SOX --code NDX
```

- 依次刷新指数收盘、成分股日线、估值，只负责数据，不重算 `{CODE}-cycles.json` 和宽度，也不生成报告。某一项抓取失败时保留旧数据，其余照常刷新。
- 估值距上次抓取不足 7 天时跳过，`--force` 强制重抓。判断依据是 meta 里的 `updated_at`，不是最新观测日期。
- 终端只输出汇总：成功和失败数、各指数的数据截止日、需要处理的问题（每类最多 5 条）。全部明细和提示追加到缓存目录下的 `refresh-index-data.log`。
- 估值后标“超过 14 天”只表示缓存里 P/E 的最新日期较旧，标注本身不影响退出码。多数情况是供应商没有更新；如果是抓取失败、保留了旧数据，“需要处理”里会另列原因，并返回 `1`。
- 退出码：`0` 全部正常；`1` 有失败、过期、落后或覆盖率不足；`2` 另一个刷新任务正在写同一目录，本次没有抓取任何数据。整个刷新过程都占着锁，期间上述三类数据的单独抓取和 `index_valuation.py import` 也会返回 `2`。

下面三个脚本可单独运行，用于只刷新某一类数据、离线查看（`show`）或换源。

## 成分股日线池（共用数据层）

10 个已登记指数的成分股日线由 `scripts/daily_bars.py` 维护，`monitor-nhnl-bottom` 只读。

- 刷新：`python plugins/invest-flow/skills/market-data-router/scripts/daily_bars.py fetch --all`（或 `--code SOX --code NDX`），重叠的股票只抓一次；`show --all` 只看覆盖情况、不联网。
- 文件：`daily-bars/{SYMBOL}.csv`（`date,close,volume`，`close` 为复权收盘价，`{SYMBOL}` 用 Yahoo 格式）；`_status.json` 记录每只股票上次抓取的结果。
- 每次抓完整区间并整份替换，不与旧数据拼接。返回为空、历史明显变短或最新日期倒退时，保留旧文件并标记过期。未收盘的当日数据和空收盘价不写入。
- “无成交”提示：文件末尾连续 6 个以上交易日零成交且价格不变，可能是停牌，也可能是 Yahoo 停更（如 `302132.SZ`），需用其他行情源核对。数据仍保留，不影响退出码。
- 退出码：`0` 全部正常；`1` 有缺失、过期，或最新日期的成分股覆盖率不足 95%；`2` 另一个刷新任务正在写同一目录。`index_valuation.py` 的 `fetch` / `import` 遇到并发写入同样返回 `2`。

## 指数收盘价（共用数据层）

10 个已登记指数的日频收盘价由 `scripts/index_closes.py` 维护，`monitor-index-cycle`、`monitor-nhnl-bottom`、`monitor-market-regime` 读同一份 `index-cycle/{CODE}-close.csv`（`date,close`）。

- 刷新：`python plugins/invest-flow/skills/market-data-router/scripts/index_closes.py fetch --all`（或 `--code SOX --code 000688`）；`show --all` 只看截止日、来源和过期情况、不联网。
- 数据源写在 `index-registry.json` 的 `close_source`：SOX / NDX / SPX / DJI / HSI / N225 用 Yahoo，000688 / 000300 用中证指数官网，399006 用国证指数官网，HSTECH 用东方财富（恒生指数公司没有可用的全历史接口）。`start` 固定历史起点：SOX 从 1999-01-04 开始，改动会改变历史周期和均值。
- 每次抓全历史并整份替换。替换前与旧文件逐日比对：返回为空、最新日期倒退、历史交易日多了或少了任何一天，或任一重叠日（旧文件最后一天除外）相差超过 0.02%，都保留旧文件、列出日期并标记过期。周末日期直接剔除，未收盘的当日数据不写入，收盘价保留 4 位小数。
- 数据源补上以前漏掉的交易日也会被拒绝：核对列出的日期后，用 `fetch --code {CODE} --replace` 覆盖。
- 换源：改 `close_source` 后正常 `fetch`，比对通过即完成。确认差异合理、需要强制覆盖时，用 `fetch --code {CODE} --replace`。
- `_status.json` 记录来源、起止日、行数、更新时间和失败原因。
- “落后”提示：抓取成功，但半数以上成分股的日线已到更新的日期，或超过 12 天没有新收盘。
- 退出码：`0` 全部正常；`1` 有缺失、过期或落后；`2` 另一个刷新任务正在写同一目录。
- 东方财富会成段断开连接，脚本最多重试 3 次（间隔 5、10、20 秒）；仍失败时稍后重跑即可。

## 指数估值序列（共用数据层）

`monitor-index-cycle` 与 `monitor-index-valuation` 的指数级估值序列（TTM P/E、P/B）统一由 `scripts/index_valuation.py` 维护，两个 skill 只读缓存、不各自找源，分位也只用这里的同一个定义。

- 缓存：`output/cache/market-data/index-valuation/{CODE}-pe.csv`、`{CODE}-pb.csv`（`date,value`）+ `{CODE}.meta.json`（数据源、口径、频率、起止日、更新时间）。
- 取数：`python plugins/invest-flow/skills/market-data-router/scripts/index_valuation.py fetch --code SOX --code 000688`（StockCheck 指数页周度 P/E 与 P/B 覆盖 SOX / NDX / SPX / DJI / 000688 / 399006 / 000300 / HSTECH / HSI；日经官方归档日度市值加权 PER 与 PBR 覆盖 N225；增量合并，新值覆盖供应商修订）。`fetch` 每次都抓；7 天内跳过只在一键刷新里生效。返回为空、最新日期倒退或口径不同时不写入，退出码 `1`。纳指统一用 NDX；Nasdaq Composite 没有可用的指数级估值序列。
- 登记自建序列：`... index_valuation.py import --code SOX --metric pe --file <csv> --value-column pe --source "自建整体法" --caliber "整体法（Σ市值 ÷ Σ净利润）"`；同一缓存文件不允许混入不同口径，脚本会拒绝，需先把旧文件移开。
- 速查：`... index_valuation.py show --code SOX --code NDX --metric pe,pb --years 5,10`。
- 分位定义（`windowed_percentile`）：窗口内**严格低于**该值的观测占比 × 100；窗口按日历年从截止日回溯（`0` = 全样本）；窗口内少于 20 个观测不给分位；序列短于窗口时标签写"YYYY 年以来"。

## 资源

- `scripts/refresh_index_data.py`：一键刷新指数收盘、成分股日线和估值
- `scripts/fetch_market_data.py`：主脚本，输出统一 JSON 格式
- `scripts/daily_bars.py`：成分股日线池（fetch / show）、清单读取、宽度截止日判断
- `scripts/index_closes.py`：指数收盘价缓存（fetch / show）与各数据源接口
- `scripts/cache_paths.py`：共享缓存目录规则（`INVESTFLOW_CACHE_DIR`）
- `scripts/index_valuation.py`：指数估值序列缓存（fetch / import / show）与共用分位定义
- `references/provider-matrix.md`：路由矩阵与降级策略
- `references/field-schema.md`：统一字段规范
- `references/fallback-policy.md`：缓存、重试、降级细则
- `references/source-config.md`：API key 与配置说明
- `references/yahoo-usage.md`：Yahoo 作为部分数据源的使用边界
