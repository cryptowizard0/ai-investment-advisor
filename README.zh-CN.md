<div align="center">

<img src="plugins/invest-flow/assets/logo.png" alt="InvestFlow" width="84" />

# InvestFlow

**面向 AI Agent 的投资研究工作流插件。**

内置 24 个可复用投研技能，覆盖产业链选股、多视角个股深研与周期性市场监控；单源码分发，原生兼容 Claude Code、Codex、Cursor、GitHub Copilot、Antigravity、OpenCode、Gemini CLI，并通过 `skills.sh` 覆盖 70+ 主流 Agent。

<p>
  <img src="https://img.shields.io/badge/Skills-24-111827?style=flat-square" alt="24 Skills" />
  <img src="https://img.shields.io/badge/Workflows-Chain%20Alpha%20%C2%B7%20Research%20%C2%B7%20Monitor-2563EB?style=flat-square" alt="Workflows" />
  <img src="https://img.shields.io/badge/Distribution-Marketplace%20%26%20skills.sh-111827?style=flat-square" alt="Multi-Agent" />
</p>

<p>
  <a href="README.md">English</a> · <strong>简体中文</strong>
  &nbsp;&nbsp;|&nbsp;&nbsp;
  <a href="#快速上手">快速上手</a> ·
  <a href="#旗舰工作流chain-alpha">Chain Alpha</a> ·
  <a href="#技能一览">技能一览</a> ·
  <a href="#本地报告阅读器">报告阅读器</a>
</p>

</div>

---

## 核心概览

全部 24 个技能统一维护在 `plugins/invest-flow/skills/`，按用途分为三大核心工作流与一层基础设施：

| 工作流 | 你的输入 | 入口技能 | 核心产出 |
|---|---|---|---|
| **Chain Alpha** | 一个大主题 | `chain-alpha` | 从主题到供需错位环节、可投公司、买入区间与仓位上限 |
| **Research** | 一个股票代码 | `research-stock` | 从公司画像、基本面、机构资金、反身性到正式买方报告的多维交叉验证 |
| **Monitor** | 日历或指数 | `monitor-*` | 美股收盘复盘、指数牛熊与宽度、GPU 租金、AI 资本开支风险、黄金与业绩兑现追踪 |

<sub>另含 2 个基础设施技能：<code>market-data-router</code>（行情路由与共享指数缓存）与 <code>output-report-index</code>（报告索引生成）。</sub>

---

## 快速上手

**Claude Code** / **Codex** 推荐直接使用原生插件市场安装，其他 70+ Agent 使用 **`skills.sh`** 一键接入：

```bash
# Claude Code（原生插件市场）
claude plugin marketplace add cryptowizard0/ai-investment-advisor
claude plugin install invest-flow@investflow --scope local

# Codex（原生插件市场）
codex plugin marketplace add cryptowizard0/ai-investment-advisor
codex plugin add invest-flow@investflow

# Cursor / Windsurf / Cline 等 70+ Agent（skills.sh）
npx -y skills@latest add cryptowizard0/ai-investment-advisor
```

> [!IMPORTANT]
> **同一 Agent 请只选一种接入方式。** 不要在同一客户端同时启用「原生插件市场 / 仓库自动发现」与 `skills.sh`，否则每个技能会出现两份重复入口。

<details>
<summary><strong>全部支持的 Agent 与平台配置</strong>（Cursor、Copilot、Antigravity、OpenCode、Gemini CLI、更新方式）</summary>

| Agent | 推荐接入方式 | 仓库配置 / 机制 |
|---|---|---|
| **Claude Code** | 原生插件市场（`claude plugin`） | `.claude-plugin/marketplace.json` |
| **Codex** | 原生插件市场（`codex plugin`） | `.agents/plugins/marketplace.json` |
| **Cursor** | 原生插件市场 或 `skills.sh` | `.cursor-plugin/marketplace.json` |
| **GitHub Copilot** | 原生插件市场 或 `skills.sh` | `.github/plugin/marketplace.json` + `plugin.json`（Agent Plugins 1.0） |
| **Antigravity（Orca）** | Clone 仓库即自动发现，或 `skills.sh` | `.agents/skills.json` |
| **OpenCode** | Clone 仓库即自动发现，或 `skills.sh` | `opencode.json`（`skills.paths`） |
| **Gemini CLI** | 原生子路径安装 或 `skills.sh` | `plugins/invest-flow/skills` |
| **Windsurf、Cline、Roo Code、Goose、Amp、Zed、Devin、Pi** | `skills.sh` | 自动发现 `plugins/invest-flow/skills/` |

- **Claude Code 更新**：执行 `claude plugin marketplace update investflow && claude plugin update invest-flow@investflow --scope local`；如需自动更新，运行 `/plugin` → **Marketplaces** → `investflow` → **Enable auto-update**。全局安装可用 `--scope user`。
- **Codex 更新**：执行 `codex plugin marketplace upgrade investflow && codex plugin add invest-flow@investflow`。旧版 CLI 无 `marketplace` 子命令时，请在 TUI 内运行 `/plugins`。
- **Cursor**：将 `cryptowizard0/ai-investment-advisor` 添加为插件市场源，或运行 `npx -y skills@latest add cryptowizard0/ai-investment-advisor -a cursor`。
- **GitHub Copilot**：
  - **VS Code**：命令面板 → `Chat: Manage Plugin Marketplaces` → **Add Marketplace...** → 输入 `cryptowizard0/ai-investment-advisor`。
  - **Copilot CLI**：`copilot plugin marketplace add cryptowizard0/ai-investment-advisor && copilot plugin install invest-flow@investflow`。
- **Antigravity（Orca）与 OpenCode**：直接 `git clone` 并在客户端打开仓库即可自动发现全部 24 个技能，`git pull` 即自动更新（OpenCode 可用 `opencode --pure debug skill` 验证）。如需在仓库外全局使用，执行 `npx -y skills@latest add cryptowizard0/ai-investment-advisor -a antigravity`（或 `-a opencode`）。
- **Gemini CLI**：
  ```bash
  gemini skills install https://github.com/cryptowizard0/ai-investment-advisor.git --path plugins/invest-flow/skills
  ```
- **`skills.sh` 更新**：执行 `npx -y skills@latest update`（上游新增技能时需再执行一次 `add`）。

</details>

<details>
<summary><strong>一键脚本（<code>./install.sh</code>）与旧版迁移</strong></summary>

根目录 `./install.sh` 为轻量 Bash 3.2+ 脚本（支持 macOS / Linux / WSL / Git Bash），统一封装 `claude`、`codex` 与 `skills.sh` 的安装、检查、更新与卸载，且不触碰 `.venv` 和 `.env`。Windows 原生环境建议直接在 PowerShell 中运行上方原生 CLI 命令。

```bash
./install.sh                           # 自动探测 Claude Code / Codex 并安装
./install.sh --dry-run                 # 预览执行命令（零副作用）
./install.sh check                     # 对比本地与远端最新版本（断网优雅降级）
./install.sh update                    # 刷新远程市场并更新
./install.sh --target claude --scope user
./install.sh --target other --agent cursor
./install.sh uninstall --target claude --scope local
```

**从旧版 repo-local（`investflow-local`）迁移：**

```bash
# 使用脚本一键迁移（建议先加 --dry-run 预览）
./install.sh install --migrate

# 或手动移除旧本地源（Claude Code / Codex）
claude plugin uninstall invest-flow@investflow-local --scope user && claude plugin marketplace remove investflow-local
codex plugin remove invest-flow@investflow-local && codex plugin marketplace remove investflow-local
```

</details>

<details>
<summary><strong>交给 Agent 自动安装 / 更新（复制提示词）</strong></summary>

**一键安装：**

```text
请帮我为当前 Agent 安装 `cryptowizard0/ai-investment-advisor` 的 InvestFlow 插件：
- 如果工作区存在 `./install.sh`，先执行 `./install.sh --dry-run` 预览，再运行 `./install.sh --yes` 与 `./install.sh check` 并汇报 Summary；若因旧版 `investflow-local` 返回 `MANUAL_ACTION`，请先向我确认后再执行 `./install.sh install --migrate --yes`。
- 若未 clone 仓库，请不要执行 `curl | bash`，直接按当前客户端运行原生安装命令（`claude plugin`、`codex plugin` 或 `npx -y skills@latest add cryptowizard0/ai-investment-advisor`）。
不要创建 `.venv`、运行 `pip install` 或修改 `.env`，完成后告知我是否需要重载客户端。
```

**一键更新：**

```text
请帮我将已安装的 InvestFlow 插件（`invest-flow@investflow`）更新到最新版本：
- 如果当前目录存在 `./install.sh`，先运行 `./install.sh update --dry-run`，再执行 `./install.sh update --yes` 与 `./install.sh check`，汇报更新前后版本号；若提示 `MANUAL_ACTION`，请先确认后再加 `--migrate`。
- 否则直接执行当前客户端的原生更新命令（`claude plugin marketplace update investflow && claude plugin update invest-flow@investflow`、`codex plugin marketplace upgrade investflow && codex plugin add invest-flow@investflow` 或 `npx -y skills@latest update`）。
完成后告知我是否需要重载客户端。
```

</details>

<details>
<summary><strong>工作区边界与 Python 环境</strong></summary>

- **远程插件与本地仓库边界**：纯 Prompt 研判类技能安装后可在任意目录直接运行；涉及配套 Python 脚本、共享缓存 `output/cache/market-data/` 或本地阅读器的技能（如 `monitor-index-*`、`monitor-nhnl-bottom`、`monitor-market-regime`、`monitor-gpu-rental`、`monitor-ai-capex`、`monitor-gold`、`chain-alpha-position-plan`、`market-data-router`、`research-reportify`、`output-report-index`），推荐在 clone 后的本仓库目录内运行。
- **Python 依赖**：原生安装与 `./install.sh` 均不创建 `.venv`。如需运行带脚本的技能，请按需准备 `.venv` 并安装 `yfinance pandas requests pyyaml`。
- **行情密钥与联网检索**：从 `.env_example` 复制生成 `.env` 以配置外部行情 API 密钥；需要联网调研时，技能默认优先调用当前会话已安装的 Firecrawl 技能，不可用时回退至内置网页搜索或浏览器工具。

</details>

---

## 旗舰工作流：`chain-alpha`

把一个大主题转化为可投公司、明确入场计划，并按季追踪业绩兑现——六个技能构成端到端研究闭环：

```mermaid
flowchart LR
    T(["主题"]) --> A["1. 行业与错位"] --> B["2. 垄断筛选"] --> C["3. 四档验证"] --> D["4. 入场计划"]
    C -. "待验证标的" .-> E["季度兑现追踪"]
    E -. "升档重算仓位" .-> D
```

- **严格漏斗纪律**：行业收入增速 >20%（持续窗口 ≥6 个月）→ 2–4 个供需错位环节 → 每环节 ≤10 家候选 → Top-6 验证（利润增速最低 20%，优选 ≥30%）。
- **验证与定仓解耦**：第三步 `chain-alpha-company-verification` 只做四档分级（`金池子 / 通过 / 待验证 / 剔除`）；第四步 `chain-alpha-position-plan` 统一给出买入区间与仓位上限（`回撤预算 ÷ 潜在风险`）。
- **业绩兑现闭环**：`待验证` 标的转入 `monitor-chain-alpha-delivery` 按季追踪，升档结果回灌验证并触发重算仓位。

一条指令跑完全流程（每一步也支持独立运行）：

```text
使用 invest-flow:chain-alpha 分析具身智能（人形机器人）
```

---

## 技能一览

### 1. Chain Alpha — 产业链选股与入场计划

| 技能 | 定位 |
|---|---|
| `chain-alpha` | 端到端编排 1–4 步，支持步内 subagent 并行 fan-out 与严格漏斗纪律。 |
| `chain-alpha-industry-analysis` | 行业白话定义、增长门槛与产业周期四阶段定位、产业链全景拆解与供需错位环节识别。 |
| `chain-alpha-company-discovery` | 错位环节拆分子环节，用 CR3、毛利率、收入占比与利润增速筛出全球 ≤10 家垄断候选。 |
| `chain-alpha-company-verification` | 100 分四档验证（金池子 / 通过 / 待验证 / 剔除），覆盖双轨收入占比与利润增速硬门槛。 |
| `chain-alpha-position-plan` | 公司类型闸门、5 年 TTM PE/PS 分位带、潜在回撤、增速消化核对、买入区间、仓位上限与分批买入计划。 |

### 2. Research — 单股多维研究

| 技能 | 定位 |
|---|---|
| `research-stock` | 单次会话内串联五个默认阶段（公司画像 → 基本面 → 机构资金 → 反身性 → Reportify）。 |
| `research-profile` | 投资前置公司画像：核心业务、收入结构、技术壁垒、产业链位置、AI 相关性与竞争格局。 |
| `research-fundamentals` | 结构化单股基本面、估值、催化剂与技术面综合判断。 |
| `research-institutional` | 通过量价结构、盘口微观结构与期权异动识别机构吸筹或派发意图。 |
| `research-reflexivity` | 索罗斯反身性分析，支持快扫（5 分钟阶段判断）与深度（完整叙事/价格/现实周期）两档。 |
| `research-reportify` | 标准化八段式买方投研报告，含三情景估值、可证伪假设、催化剂日历与跟踪 Dashboard。 |
| `research-earnings` | 机构视角财报、指引、电话会与预期差解读（按需触发，不含在 `research-stock` 默认五阶段内）。 |

### 3. Monitor — 周期性市场与风险监控

| 技能 | 建议频率 | 核心能力 |
|---|---|---|
| `monitor-us-market` | 每个美股交易日 | 结论先行的中文美股收盘复盘、板块/主题动态排序、新动态雷达与次日计划。 |
| `monitor-ai-infrastructure` | 每周 | 量化扫描 AI 基础设施板块，达标队列直接移交 `chain-alpha` 深入研究。 |
| `monitor-index-cycle` | 每日轻量检查 | 收盘价 ±20% 牛熊周期状态机（含 180 天失败反弹作废、估值/盈利拆解与合体 HTML 图表页）。 |
| `monitor-index-valuation` | 每月 / 涨跌 ±5% | 指数 10 年 TTM P/E 分位价格敏感性表（与 `monitor-index-cycle` 同口径）及适配第二估值尺。 |
| `monitor-nhnl-bottom` | 每周 / 急跌时 | 252 日 NH-NL 市场宽度状态机，内置 10 个指数预设，捕捉投降、底背离与顶部掉队，附 HTML 看板。 |
| `monitor-market-regime` | 周期或宽度更新后 | 指数只读周期综合判断：融合牛熊周期、市场宽度与 10 年估值，内置 27 格冲突矩阵、价位梯子与离线 HTML 看板。 |
| `monitor-gpu-rental` | 每周 | H100/H200/B200/B300 算力租金监控，交叉核对 Silicon Data 与 Ornn 双指数，输出 HTML 网页与 `.json` 快照。 |
| `monitor-ai-capex` | 每三天 | 融资、算力需求、回报三大支柱共 8 项指标的 AI 资本开支风险系数（30/50/70 分区、跨区预警、HTML 网页与 `.json` 快照）。 |
| `monitor-gold` | 每周 / 宏观事件 | 实际利率、持仓、白银、期货溢价、黄金/标普共 7 项指标的黄金风险分（30/60/80 分区、HTML 网页与 `.json` 快照）；操作建议只在 `.md`。 |
| `monitor-chain-alpha-delivery` | 季度财报后 | 五级兑现闸门（订单 → 产能 → 放量 → 入表 → 盈利），动态回灌 `chain-alpha` 档位并触发重算仓位。 |

### 4. 基础设施

| 技能 | 定位 |
|---|---|
| `market-data-router` | 市场数据路由与降级兜底、指数监控一键刷新（`refresh_index_data.py --all`）及共享估值缓存。 |
| `output-report-index` | 被动构建 `output/index.md` 与旧版静态 `output/index.html` 报告索引（仅显式要求时运行）。 |

---

## 使用示例

在支持的 Agent 中直接用自然语言调用；写出具体技能名可精准路由：

```text
# 产业链选股与入场计划
使用 invest-flow:chain-alpha 研究 AI 数据中心电力产业链
使用 invest-flow:chain-alpha-position-plan 为 NVDA 制定买入区间、仓位上限与分批计划

# 单股深度研究
使用 invest-flow:research-stock 分析 TSLA
使用 invest-flow:research-earnings 解读 NVIDIA 最新财报
使用 invest-flow:research-reflexivity 快扫 NVDA 当前叙事阶段

# 周期性市场监控
使用 invest-flow:monitor-us-market 扫描今天的美股收盘
使用 invest-flow:monitor-market-regime 给 SOX 和 NDX 做周期判断
使用 invest-flow:monitor-ai-capex 更新 AI 资本开支风险监控
使用 invest-flow:monitor-gold 更新黄金风险监控
```

---

## 本地报告阅读器

通过内置双栏 Web 阅读器（FastAPI + React + Vite）浏览、检索与筛选所有生成的 Markdown 报告：

```bash
./web/run.sh
# 打开 http://127.0.0.1:8000/
```

- **全文检索**：基于 SQLite FTS5 trigram 的 BM25 排序与高亮摘要（`<3` 字符直接匹配标的 ticker）。
- **多维筛选**：支持按主题类、Skill、标的 ticker、归并后的产业链主题（`web/backend/aliases.json`）及日期范围组合过滤。
- **实时同步**：通过 `watchdog` 监听 `output/` 变更并经 SSE（`/api/events`）增量推送，磁盘修改时提示刷新正文。
- **版本归并与站内跳转**：重名编号 `(1)`、`(2)` 默认展示最新版并折叠旧版；正文相对链接支持站内哈希跳转与返回。

### 输出目录

```text
output/
├── chain-alpha/            # Chain Alpha 产业链选股报告
├── research/               # 单股研究报告
├── monitor/                # 市场、指数、算力租金、资本开支与黄金报告 + 配套 HTML 速览页与 JSON 快照
├── cache/market-data/      # 共享日线、指数收盘、估值、宽度、租金、资本开支与黄金缓存（可用 INVESTFLOW_CACHE_DIR 覆盖）
├── index.md                # 被动生成的 Markdown 报告索引
└── index.html              # 被动生成的旧版静态报告索引页
```

<sub>所有报告默认不覆盖原文件，同名时自动追加 <code>(1)</code>、<code>(2)</code> 后缀；指数监控报告统一采用 <code>{CODE}-{YYYY-MM-DD}</code> 命名。</sub>

<details>
<summary><strong>旧版静态 HTML 索引阅读器（<code>output-report-index</code>）</strong></summary>

显式指令（`使用 invest-flow:output-report-index 更新 output 报告索引`）或手动命令可生成 `output/index.md` 与静态单页 `output/index.html`：

```bash
python plugins/invest-flow/skills/output-report-index/scripts/generate_index.py
python plugins/invest-flow/skills/output-report-index/scripts/serve_reports.py --port 8000
# 打开 http://127.0.0.1:8000/output/index.html
```

请使用自带的 `serve_reports.py` 而非裸 `python -m http.server`，确保 `.md` 与 `.html` 携带正确的 `charset=utf-8` 响应头，避免中文乱码。

</details>

---

## 维护说明

- **单一源码**：所有投资技能仅维护在 `plugins/invest-flow/skills/`，禁止在 `.agents/skills/` 或 `.claude/skills/` 放置副本或软链接。
- **多平台清单**：市场与插件包装分别位于 `.claude-plugin/`、`.agents/plugins/`、`.cursor-plugin/`、`.github/plugin/`、`plugins/invest-flow/`、`.agents/skills.json` 与 `opencode.json`。
- **版本同步**：发布更新时须同步递增所有 manifest 与 marketplace 的 `version`（由 `plugins/invest-flow/tests/test_package_contracts.py` 与 `./install.sh` 强制校验）。
- **命名一致**：保持 README 中的技能 ID 与 `plugins/invest-flow/skills/` 目录名严格一致。
