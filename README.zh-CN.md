# InvestFlow

[英文版本](README.md)

InvestFlow 是一个通过 GitHub 远程 Marketplace（`cryptowizard0/ai-investment-advisor`）分发的投资研究插件，原生兼容 Claude Code、Codex、Cursor、GitHub Copilot（VS Code / CLI），为 Antigravity（Orca）与 OpenCode 提供仓库内零配置自动发现，并通过 Gemini CLI 原生安装与 `skills.sh` 覆盖 70+ 主流 Agent。它把市场扫描、产业链研究、个股分析、财报解读、反身性分析和市场数据路由封装成可复用的技能。

它的旗舰工作流是 **chain-alpha 产业链选股**——从一个大主题出发，经"产业链 → 可投公司"漏斗筛选，并持续跟踪营收兑现。详见下方「首推工作流：chain-alpha 产业链选股」。

概览：技能按用途分成三大用户类（外加一个基础设施支撑层）：

| 分类 | 输入 | 入口 Skill | 用来 |
|---|---|---|---|
| **Chain Alpha** | 一个主题 | `chain-alpha` | 把一个大主题变成可投公司 |
| **Research** | 一个股票代码 | `research-stock` | 从多个独立视角判断一家公司 |
| **Monitor** | 一个日历或指数 | 选择对应的 `monitor-*` skill | 执行定期检查和事件触发更新 |

完整清单（含基础设施层）见 [技能分类](#技能分类)。

标准插件包位于 `plugins/invest-flow/`。全部 24 个打包技能统一维护在 `plugins/invest-flow/skills/`，所有平台共享同一份技能源码。

## 快速上手

> **互斥提示（二选一）**：在同一个 Agent 中，**原生插件市场 / 仓库自动发现**与 **`skills.sh` 安装**请只选一种，不要同时安装，否则每个技能会出现两份重复入口。

### 多 Agent 兼容矩阵

| Agent | 推荐接入方式 | 仓库内配置 / 机制 |
|---|---|---|
| **Claude Code** | 原生插件市场（`claude plugin`） | `.claude-plugin/marketplace.json` + `.claude-plugin/plugin.json` |
| **Codex** | 原生插件市场（`codex plugin`） | `.agents/plugins/marketplace.json` + `.codex-plugin/plugin.json` |
| **Cursor** | 原生插件市场 或 `skills.sh` | `.cursor-plugin/marketplace.json` + `.cursor-plugin/plugin.json` |
| **GitHub Copilot（VS Code / CLI）** | 原生插件市场 或 `skills.sh` | `.github/plugin/marketplace.json` + `plugins/invest-flow/plugin.json`（Agent Plugins 1.0） |
| **Antigravity（Orca）** | Clone 仓库打开即自动发现，或 `skills.sh` | `.agents/skills.json`（自动发现全部 24 个技能） |
| **OpenCode** | Clone 仓库打开即自动发现，或 `skills.sh` | `opencode.json`（`skills.paths`，自动发现全部 24 个技能） |
| **Gemini CLI** | 原生 `gemini skills install --path` 或 `skills.sh` | 按子路径安装 `plugins/invest-flow/skills` |
| **Windsurf / Cline / Roo Code / Goose / Amp / Zed / Devin / Pi 等** | `skills.sh`（`npx -y skills@latest`） | 自动发现 `plugins/invest-flow/skills/` 全部 24 个技能 |

### 方式一：直接运行原生命令（推荐，托管插件市场）

通过 GitHub 远程 Marketplace（`cryptowizard0/ai-investment-advisor`）安装后，上游递增 `plugin.json` / `marketplace.json` 的 `version` 即可通过原生插件市场升级（注：Claude Code 对第三方市场默认关闭自动更新，需手动开启一次，见下方说明）。

> **Windows 用户说明**：Windows 原生环境建议直接使用本方式的原生 CLI 命令（PowerShell / 终端均可）；如需使用 `./install.sh`，请在 WSL 或 Git Bash 中运行。

<details open>
<summary><strong>Claude Code</strong></summary>

```bash
# 添加 GitHub 远程插件市场并安装（默认 --scope local 不污染 git 跟踪文件）
claude plugin marketplace add cryptowizard0/ai-investment-advisor
claude plugin install invest-flow@investflow --scope local

# 可选：全局安装（跨所有目录可用）
# claude plugin install invest-flow@investflow --scope user

# 手动立即刷新到最新版本
claude plugin marketplace update investflow && claude plugin update invest-flow@investflow --scope local
```

安装或更新后请重启/重载 Claude Code。对话中可直接自然语言调用，或用 `/invest-flow:技能名` 显式触发。

> **Claude Code 自动更新说明**：第三方插件市场在 Claude Code 中**默认关闭自动更新**。如需启动时自动更新，请在 Claude Code 中运行 `/plugin` → **Marketplaces** → 选中 `investflow` → **Enable auto-update** 开启；否则可通过上方刷新命令或 `./install.sh update` 按需手动更新。

</details>

<details>
<summary><strong>Codex</strong></summary>

```bash
# 添加 GitHub 远程插件市场并安装
codex plugin marketplace add cryptowizard0/ai-investment-advisor
codex plugin add invest-flow@investflow

# 手动立即刷新到最新版本
codex plugin marketplace upgrade investflow && codex plugin add invest-flow@investflow
```

如 Codex 已打开请重载生效。若使用较旧版本 Codex CLI（尚不支持 `codex plugin marketplace` 子命令），请在 Codex TUI 中输入 `/plugins` 添加 `cryptowizard0/ai-investment-advisor` 并安装 `invest-flow@investflow`。

</details>

<details>
<summary><strong>Cursor</strong></summary>

本仓库已提供原生 Cursor 插件与市场清单（`.cursor-plugin/marketplace.json` 与 `plugins/invest-flow/.cursor-plugin/plugin.json`），可直接添加 `cryptowizard0/ai-investment-advisor` 为 Cursor 插件市场源，或通过 `skills.sh` 一键安装：

```bash
npx -y skills@latest add cryptowizard0/ai-investment-advisor -a cursor
```

</details>

<details>
<summary><strong>GitHub Copilot（VS Code 与 Copilot CLI）</strong></summary>

本仓库已提供 `.github/plugin/marketplace.json` 与 Agent Plugins 1.0 标准清单（`plugins/invest-flow/plugin.json`）：

- **VS Code**：命令面板运行 `Chat: Manage Plugin Marketplaces` → **Add Marketplace...** → 输入 `cryptowizard0/ai-investment-advisor`，在 Customize / Browse 面板中安装 `invest-flow`。
- **Copilot CLI**：
  ```bash
  copilot plugin marketplace add cryptowizard0/ai-investment-advisor
  copilot plugin install invest-flow@investflow
  ```
- **或通过 `skills.sh`**：
  ```bash
  npx -y skills@latest add cryptowizard0/ai-investment-advisor -a github-copilot
  ```

</details>

<details>
<summary><strong>Antigravity（Orca）与 OpenCode（Clone 仓库零配置自动发现）</strong></summary>

直接 `git clone` 并在客户端中打开本仓库，即可自动发现 `plugins/invest-flow/skills/` 下的全部 24 个技能，后续 `git pull` 即自动更新：

- **Antigravity（Orca）**：通过 `.agents/skills.json` 自动声明技能目录。
- **OpenCode**：通过根目录 `opencode.json`（`skills.paths`）自动声明技能目录（若 OpenCode 已打开需重启生效，可用 `opencode --pure debug skill` 验证）。

如需在仓库目录之外使用纯 Prompt 类技能，可通过 `skills.sh` 全局安装：

```bash
npx -y skills@latest add cryptowizard0/ai-investment-advisor -a opencode
# 或：npx -y skills@latest add cryptowizard0/ai-investment-advisor -a antigravity
```

</details>

<details>
<summary><strong>Gemini CLI</strong></summary>

支持按子路径直接安装 `plugins/invest-flow/skills`：

```bash
gemini skills install https://github.com/cryptowizard0/ai-investment-advisor.git --path plugins/invest-flow/skills
```

或通过 `skills.sh` 安装：

```bash
npx -y skills@latest add cryptowizard0/ai-investment-advisor -a gemini-cli
```

</details>

<details>
<summary><strong>其他通用 Agent（via <code>skills.sh</code>：Windsurf、Cline、Roo Code、Goose、Amp、Zed、Devin、Pi 等）</strong></summary>

`npx skills@latest` 会自动发现 `plugins/invest-flow/skills/` 下的全部 24 个技能，无需额外路径参数：

```bash
# 交互选择目标 Agent
npx -y skills@latest add cryptowizard0/ai-investment-advisor

# 或指定具体 Agent
npx -y skills@latest add cryptowizard0/ai-investment-advisor -a windsurf

# 更新已安装技能（若上游新增了 skill，需再执行一次 add）
npx -y skills@latest update
```

</details>

### 方式二：一键脚本安装与更新（macOS / Linux / WSL / Git Bash）

仓库根目录提供极简纯 Bash 脚本 `./install.sh`（兼容 macOS 默认 Bash 3.2+），封装原生插件（`claude` / `codex`）与 `skills.sh`（`--target other`）的安装/更新/检查/卸载，支持在仓库内或脱离仓库独立运行，且**不触碰 Python `.venv` 和 `.env`**。

```bash
# 自动探测本机 Claude Code / Codex，注册远程市场并安装
./install.sh

# 预览将执行的命令（零副作用）
./install.sh --dry-run

# 指定目标客户端与作用域
./install.sh --target claude --scope user
./install.sh --target codex
./install.sh --target other --agent cursor

# 检查本机已安装版本与远端最新版本（断网优雅降级）
./install.sh check

# 刷新远程市场并立即更新插件
./install.sh update

# 从旧版 repo-local（investflow-local）迁移到 GitHub 远程源（investflow）
./install.sh install --migrate

# 卸载插件
./install.sh uninstall --target claude --scope local
```

### 方式三：交给 Agent 自动安装 / 更新（复制提示词）

**一键安装 Prompt（直接发给你的 Agent）：**

```text
请帮我安装 `cryptowizard0/ai-investment-advisor` 的 InvestFlow 插件：
- 如果当前目录已经 clone 了本仓库（存在 `./install.sh`），请先运行 `./install.sh --dry-run` 预览，再运行 `./install.sh --yes` 和 `./install.sh check`，最后向我汇报 Summary 结果。如果检测到旧版 `investflow-local` 本地源并输出 `MANUAL_ACTION`，请先向我确认后再执行 `./install.sh install --migrate --yes`。
- 如果当前尚未 clone 仓库，请不要执行 `curl | bash`，直接按我当前客户端执行原生安装命令：
  - Claude Code：`claude plugin marketplace add cryptowizard0/ai-investment-advisor` 后执行 `claude plugin install invest-flow@investflow --scope local`（若我希望全局生效则改为 `--scope user`）
  - Codex：`codex plugin marketplace add cryptowizard0/ai-investment-advisor` 后执行 `codex plugin add invest-flow@investflow`
  - 其他 Agent：`npx -y skills@latest add cryptowizard0/ai-investment-advisor`
不要创建 `.venv`、不要运行 `pip install`、不要修改 `.env`。完成后告知我是否需要重启/重载客户端。
```

**一键更新 Prompt（直接发给你的 Agent）：**

```text
请帮我将已安装的 InvestFlow 插件（`invest-flow@investflow`，来源 `cryptowizard0/ai-investment-advisor`）更新到最新版本：
- 如果当前目录存在 `./install.sh`，请先执行 `./install.sh update --dry-run`，再执行 `./install.sh update --yes` 与 `./install.sh check`，并向我汇报更新前后版本号及 Summary。若提示旧版 `investflow-local` 需迁移（`MANUAL_ACTION`），请先向我确认后再加 `--migrate`。
- 如果当前不在仓库目录，请不要执行 `curl | bash`，直接运行对应客户端的原生更新命令：
  - Claude Code：`claude plugin marketplace update investflow && claude plugin update invest-flow@investflow`
  - Codex：`codex plugin marketplace upgrade investflow && codex plugin add invest-flow@investflow`
  - 其他 Agent（`skills.sh`）：`npx -y skills@latest update`（如上游新增了 skill，请提醒我再跑一次 `npx -y skills@latest add cryptowizard0/ai-investment-advisor`）
完成后告知我是否需要重启/重载客户端。
```

### 老用户从旧版 repo-local（`investflow-local`）迁移到远程自动更新

此前按旧文档执行过 `/plugin marketplace add .`（安装的是 `invest-flow@investflow-local`）的用户，建议先移除旧本地源再切换到 GitHub 远程源 `investflow`，避免同技能出现两份：

- **脚本一键迁移**：先用 `./install.sh install --migrate --dry-run` 预览，确认无误后执行 `./install.sh install --migrate`。
- **手动迁移（Claude Code）**：
  ```bash
  claude plugin uninstall invest-flow@investflow-local --scope user   # 或 --scope local
  claude plugin marketplace remove investflow-local
  claude plugin marketplace add cryptowizard0/ai-investment-advisor
  claude plugin install invest-flow@investflow --scope local
  ```
- **手动迁移（Codex）**：
  ```bash
  codex plugin remove invest-flow@investflow-local
  codex plugin marketplace remove investflow-local
  codex plugin marketplace add cryptowizard0/ai-investment-advisor
  codex plugin add invest-flow@investflow
  ```

### 工作区边界与 Python 环境说明

- **远程插件与本地仓库边界**：纯 Prompt / 研判类技能在通过远程 GitHub Marketplace 安装后，可在任意目录直接运行；涉及配套 Python 脚本（`plugins/invest-flow/skills/.../scripts/`）、读写共享缓存 `output/cache/market-data/` 或使用 `./web/run.sh` 本地报告阅读器的技能（如 `monitor-index-cycle`、`monitor-index-valuation`、`monitor-nhnl-bottom`、`monitor-market-regime`、`chain-alpha-position-plan`、`market-data-router`、`research-reportify`、`output-report-index`），仍推荐在 clone 后的本仓库工作目录内运行。
- **Python 依赖**：原生插件安装与 `./install.sh` 均不准备 Python 环境；如使用带脚本的技能，请按需自行创建 `.venv` 并安装 `yfinance pandas requests pyyaml`。

示例（安装完成后通用）：

```text
使用 InvestFlow 分析 TSLA
使用 InvestFlow 生成今天的美股收盘复盘
使用 InvestFlow 用 chain-alpha 研究 AI 数据中心电力产业链
使用 InvestFlow 分析 HBM 产业链
```

## 首推工作流：chain-alpha 产业链选股

chain-alpha 是 InvestFlow 的旗舰工作流：把一个大主题转化为可投资的公司，定出买点与仓位，并持续跟踪营收是否真兑现。六个技能构成闭环，由 `chain-alpha` 端到端编排：

```text
主题 ─▶ chain-alpha-industry-analysis ─▶ chain-alpha-company-discovery ─▶ chain-alpha-company-verification ─▶ chain-alpha-position-plan ⇄ monitor-chain-alpha-delivery
       行业定义+增长初筛             错位拆解+≤10候选           四档分级             入场决策+仓位上限       按季营收/利润
       +产业链全景+错位环节                         （只验证）       +分批买入计划          兑现追踪
       └────────────────────── 由 chain-alpha 编排 ────────────────────────────────┘
```

一条命令跑完整漏斗：

```text
使用 invest-flow:chain-alpha 分析具身智能（人形机器人）
```

漏斗纪律：行业定义与增长门槛 → 2-4 个错位环节 → 每环节 ≤10 候选 → top-6 进入验证 → 通过及以上进入第四步定仓 → 深挖 2-3 家。行业/关键环节收入增速必须 >20%、增长原因清楚、持续窗口至少 6 个月，才进入后续环节；最终仍必须落到可持续利润增速：≥30% 优先，20% 是最低放行线，<20% 筛掉。第三步 `chain-alpha-company-verification` 只做验证分级；仓位统一由第四步 `chain-alpha-position-plan` 给出（仓位上限 = 回撤预算 ÷ 潜在风险，档位/弹性折扣叠乘）。落在 `待验证` 的标的，用 `monitor-chain-alpha-delivery` 按季跟踪营收兑现，其升降档结论回灌 `chain-alpha-company-verification`，升档触发建仓时重跑第四步定仓。每一步也可单独运行——先用 `chain-alpha-industry-analysis` 低成本完成行业定义、增长门槛并确认错位环节，再决定是否跑完整流程。

## 技能分类

InvestFlow 的技能按用途分成三大用户类：Chain Alpha、Research 和 Monitor，外加一个支撑性的基础设施层。

### Chain Alpha（你带一个主题进来）

把一个大主题变成可投公司。`chain-alpha` 是旗舰——见 [首推工作流：chain-alpha](#首推工作流chain-alpha-产业链选股)。

| 技能 | 用途 | 适用场景 |
|---|---|---|
| `chain-alpha` | 编排 chain-alpha 四步（`chain-alpha-industry-analysis` → `chain-alpha-company-discovery` → `chain-alpha-company-verification` → `chain-alpha-position-plan`），步内默认 fan-out 到 subagent 并行（Claude Code 原生并行；Codex 会话提供 subagent 派发工具时默认并行；否则串行降级）并强制漏斗纪律。 | 想一次跑完"主题 → 公司 → 入场计划"的完整流程。 |
| `chain-alpha-industry-analysis` | 行业白话定义 + 增长门槛与产业周期定位（四阶段时间表 + 当前节点）+ 产业链全景 + 供需错位环节发现。 | 有一个大主题，需要用白话搞懂行业到底是什么、处于哪个产业周期阶段、增速为何能维持高位、拆出整条产业链，并找到需求超过供给且能落到利润增速的错位环节。 |
| `chain-alpha-company-discovery` | 错位环节拆子环节 + 用 CR3/毛利/收入占比/利润增速硬门槛做垄断筛选。 | 已确认某个错位环节，需要找出其中最强的 ≤10 家公司。 |
| `chain-alpha-company-verification` | 100 分四档公司验证 + 利润增速硬门槛（只验证分级，不定仓位）。 | 有候选公司，需要金池子/通过/待验证/剔除分级；通过及以上交给第四步定仓。 |
| `chain-alpha-position-plan` | chain-alpha 第四步：类型闸门 → PE/PS 选尺（含警戒线）→ 5 年 TTM 分位带 → 潜在风险两腿取大 → 增速消化核对（成长模型合理 PE，防机械读分位）→ 入场决策、仓位上限（回撤预算 ÷ 潜在风险，叠乘档位/弹性/数据不足/警戒线/透支折扣）、买入区间、分批计划与暂停/重开条件。 | verification 给出档位后，需要可执行的入场计划与仓位上限。（也可脱离 chain-alpha 独立用于单股相对历史估值与假设性入场计划。） |

### Research（你带一个股票代码进来）

从多个独立视角判断一家公司。`research-stock` 在一次会话里编排下面这些技能。

| 技能 | 用途 | 适用场景 |
|---|---|---|
| `research-stock` | 在当前 agent 会话中编排五个默认阶段（公司画像 → 基本面 → 机构资金 → 反身性 → Reportify）。 | 想从多个独立视角交叉验证一只股票。 |
| `research-profile` | 生成投资分析前置公司画像。 | 用户第一次听说某家公司时，用于快速理解公司简介、核心业务、技术壁垒、产业链位置、AI 相关性、竞争对手和行业地位。 |
| `research-fundamentals` | 做单股基本面、估值和技术面分析。 | 需要快速形成一家公司是否值得继续研究的结构化判断。 |
| `research-institutional` | 分析机构吸筹、派发和资金行为。 | 想判断主力资金是在买入、出货还是对冲。 |
| `research-reflexivity` | 索罗斯反身性分析，含快扫（5 分钟阶段判断）和深度（完整周期）两档。 | 想快速判断叙事处于启动/强化/透支/反转，或做完整的叙事、价格、现实、反转风险拆解。 |
| `research-reportify` | 生成标准化八段式个股报告，决策层含买方级三情景估值、可证伪假设、催化剂和跟踪 Dashboard。 | 需要可比较、可复盘、有证据链的正式投研报告。 |
| `research-earnings` | 从机构视角分析财报、指引、电话会和预期差；不属于 `research-stock` 默认五阶段。 | 用户指定报告期，或公司刚发布相关新财报时。 |

### Monitor（你带一个日历或指数进来）

适合设为定时任务或事件触发更新的周期性复盘与指数状态跟踪。

| 技能 | 固定频率 | 补充触发 | 用途 |
|---|---|---|---|
| `monitor-us-market` | 每个完整美股交易日收盘后 | 重大盘后事件 | 生成中文美股收盘复盘和次日计划，结论先行、有长度预算、板块/主题动态排序 + 新动态雷达。 |
| `monitor-ai-infrastructure` | 每周 | hyperscaler capex、架构、订单或产能发生重大变化 | 扫描 AI 基建板块，达标队列交给 `chain-alpha-industry-analysis` 或 `chain-alpha`。 |
| `monitor-index-cycle` | 每个交易日做轻量检查 | 状态变化或定期复核时生成完整报告 | 价格层牛熊周期主判断：用收盘价 ±20% 反转与 180 天失败反弹作废规则维护指数牛熊周期表，按 `{CODE}-{YYYY-MM-DD}` 输出牛熊报告与合体 HTML 速览页（含全历史牛熊总图与滚动 10 年 P/E 分位图）。 |
| `monitor-index-valuation` | 每月 | 指数涨跌至少 ±5%、成分调整或盈利口径重大变化 | 生成指数估值价格敏感性表（默认 10 年分位，与 `monitor-index-cycle` 统一），支持基准点位对照、单口径一致性与按资产属性选用第二把尺。 |
| `monitor-nhnl-bottom` | 每周轻量检查 | 急跌、放量恐慌或判断顶底拐点时 | 252 日 NH-NL 宽度状态机（辅助 `monitor-index-cycle` 观察顶部掉队预警与底部拐点），内置 10 个已登记指数预设，每次同步输出 HTML 速览页。 |
| `monitor-market-regime` | 周期或周宽度更新后 | 状态变化、冲突复核或多指数对照 | 仅适用于指数的只读周期判断汇总：串联 `monitor-index-cycle`（定牛熊）、`monitor-nhnl-bottom`（提示拐点）与 10 年估值缓存（仅展示），内置指数登记表、27 种冲突规则、关键价位梯子、历史回放脚本，并同步输出离线单文件 HTML 速览页（链接回 md 与子报告）。 |
| `monitor-gpu-rental` | 每周 | 租金大幅波动、重要新云或云厂商财报后 | 算力监控：跟踪 H100 / H200 / B200 / B300 租金，用两家公开指数（Silicon Data、Ornn）互相核对，方向相反时不下单边结论；附领先指标与改判条件，同步输出简洁易懂的 HTML 网页与快照 `.json`。 |
| `monitor-ai-capex` | 每三天 | 云厂商财报、大额 AI 债券发行、甲骨文信用大幅波动 | 资本开支监控：融资端、算力需求、回报端三个支柱共八个指标，各打 0–100 风险分后加权成一个综合系数，以 30/50/70 分区，对比上一次并提示跨区间；复用 `monitor-gpu-rental` 的租金缓存，同步输出简洁易懂的 HTML 网页与快照 `.json`。 |
| `monitor-gold` | 每周 | FOMC、CPI、实际利率、地缘政治或异常价格事件 | 分析黄金趋势、泡沫风险和宏观驱动。 |
| `monitor-chain-alpha-delivery` | 每次季度财报后 | 重大订单、产能、客户、指引或竞争结构变化 | 跟踪营收/利润兑现，回灌 Chain Alpha 档位，并可重新触发 `chain-alpha-position-plan`。 |

### 基础设施（支撑层，本身不产投资观点）

| 技能 | 用途 | 适用场景 |
|---|---|---|
| `market-data-router` | 路由行情数据并提供降级兜底，提供指数监控数据的一键刷新（`refresh_index_data.py --all`），并维护指数类技能共用的指数估值序列缓存与分位定义。 | 其他研究流程需要 K 线、报价、期权背景、指数估值序列或缓存市场数据。 |
| `output-report-index` | 为已生成报告构建 Markdown 和静态 HTML 索引页。 | 明确要求生成或更新 `output/` 下的报告索引。 |

## 在智能体内使用技能

在 Codex 或 Claude Code 智能体中用自然语言调用 InvestFlow。需要指定流程时，建议直接写出技能名称：

```text
使用 invest-flow:research-stock 分析 TSLA
使用 invest-flow:monitor-us-market 扫描今天的美股收盘
使用 invest-flow:chain-alpha 分析具身智能（人形机器人）产业链
使用 invest-flow:research-reflexivity 快扫 NVIDIA 当前叙事阶段
使用 invest-flow:monitor-index-valuation 生成科创 50 估值敏感性表
使用 invest-flow:monitor-index-cycle 更新 SOX 牛熊周期表
使用 invest-flow:monitor-nhnl-bottom 查看 SOX 宽度状态机
使用 invest-flow:monitor-market-regime 给 SOX 和 NDX 做周期判断
使用 invest-flow:monitor-gpu-rental 更新本周算力监控
使用 invest-flow:monitor-ai-capex 更新 AI 资本开支风险监控
使用 invest-flow:chain-alpha-position-plan 为 NVDA 制定入场决策、仓位上限、买入区间与分批计划
使用 invest-flow:research-earnings 解读 NVIDIA 最新财报
使用 invest-flow:output-report-index 更新 output 报告索引
```

如果需要接入外部市场数据源，可从 `.env_example` 创建本地 `.env`，再填写相关密钥。需要联网检索时，技能默认优先调用当前会话已安装的 Firecrawl 技能，不可用或失败时再回退到内置网页搜索或浏览器工具。

## 本地报告阅读器

首选的本地报告阅读器位于 `web/`。它扫描 `output/{chain-alpha,monitor,research}/` 下的 Markdown 报告，通过 FastAPI 提供元数据、全文搜索、分面筛选、实时文件变更推送与原文接口，并在浅色双栏 React 界面中渲染正文。

核心能力：

- **全文搜索与命中片段高亮**：基于 SQLite FTS5 trigram 全文检索（输入 ≥3 字符按 BM25 排序并返回高亮片段；<3 字符直接匹配提取出的 ticker），可与侧边栏筛选条件叠加使用。
- **多维分面筛选**：支持按**主题类**、**Skill**、**标的 ticker**、**产业链主题**（通过 `web/backend/aliases.json` 归并别名）和闭区间**日期范围**组合筛选，并可一键清除。
- **实时文件监听与 SSE 同步**：通过 `watchdog` 监听 `output/` 目录变更，增量更新内存目录与搜索索引并通过 `/api/events` 推送 `added` / `updated` / `removed` 事件；新报告会自动出现并短暂高亮，当前打开的报告在磁盘上被修改时会提示点击“刷新正文”。
- **重名版本归并**：对 `(1)`、`(2)` 等编号修订版本，默认展示最高编号，较早版本收进可展开的“旧版本”列表。
- **站内报告跳转**：点击报告正文中指向其他报告的相对链接时，会在阅读器内通过哈希路由直接打开，并支持“← 返回”回到上一篇。

一条命令启动完整阅读器：

```bash
./web/run.sh
```

随后访问 `http://127.0.0.1:8000/`。启动脚本会自动确认 `.venv` 后端依赖、按需安装前端锁版本依赖、在构建产物缺失或过期时重新打包 Vite 前端，并仅在 `127.0.0.1` 上启动 uvicorn。

## 输出路径

报告和缓存文件会写入 `output/`：

| 流程 | 输出路径 |
|---|---|
| chain-alpha 系列 | `output/chain-alpha/` |
| Research 系列 | `output/research/` |
| Monitor 系列 | `output/monitor/` |
| 报告索引 | `output/index.md`、`output/index.html` |
| 市场数据缓存 | `output/cache/market-data/`（含 `daily-bars/`、`index-cycle/`、`nhnl/`、`index-valuation/`、`gpu-rental/`、`ai-capex/`）；设置 `INVESTFLOW_CACHE_DIR` 可让多个 worktree 共用指数缓存 |

输出根目录仅保留以上三个主题目录、`cache/` 和两个根级索引文件。

同一个系列目录下用 skill 前缀区分文件名，例如：`chain-alpha-industry-analysis-...`、`research-fundamentals-...`、`monitor-us-market-...` 等；若同名文件重复，仍使用 `(1)`、`(2)` 后缀分流。

报告生成类技能默认不覆盖已有文件，在同名文件已存在时追加 `(1)`、`(2)` 等后缀；四个大盘监控技能（`monitor-index-cycle`、`monitor-nhnl-bottom`、`monitor-index-valuation`、`monitor-market-regime`）统一采用 `{CODE}-{YYYY-MM-DD}` 命名。其中 `monitor-index-cycle`、`monitor-nhnl-bottom`、`monitor-market-regime` 还会在 `output/monitor/` 下同步输出配套的离线图表 HTML 速览页，并链接回对应 Markdown 报告；`monitor-market-regime` 的每个页面还会写出同名快照 `.json`，供下游发布使用。`monitor-gpu-rental` 同样输出 Markdown、HTML、`.json` 三件套，文件名不带代码（`monitor-gpu-rental-{YYYY-MM-DD}`），`monitor-ai-capex` 同理。

旧版静态 HTML 索引阅读器仍可作为兜底方式，通过自带的 UTF-8 服务器预览：

```bash
python plugins/invest-flow/skills/output-report-index/scripts/serve_reports.py --port 8000
# 随后打开 http://127.0.0.1:8000/output/index.html
```

## 旧版报告索引阅读器

`output-report-index` 会基于 `output/` 下已有的 Markdown 报告生成两个本地索引文件：

- `output/index.md`：按一级主题目录分组的 Markdown 报告索引。
- `output/index.html`：带指标概览、搜索、可折叠分类与按需 Markdown 渲染的静态单页阅读器。

该技能默认保持被动触发，仅在用户明确要求生成或更新索引时运行，例如：

```text
生成报告索引
更新报告索引
使用 invest-flow:output-report-index 更新 output 报告索引
```

如需手动重新生成：

```bash
python plugins/invest-flow/skills/output-report-index/scripts/generate_index.py
```

生成的 HTML 页面不会把每篇报告转换成独立 HTML 文件；报告链接使用 `output/index.html` 内的哈希路由，选中报告后页面通过 `fetch()` 拉取原始 `.md` 文件并在阅读区渲染，原文链接仍指向对应的 Markdown 文件。

本地预览请使用自带的 UTF-8 静态服务器：

```bash
python plugins/invest-flow/skills/output-report-index/scripts/serve_reports.py --port 8000
```

随后访问：

```text
http://127.0.0.1:8000/output/index.html
```

请避免使用裸 `python -m http.server` 预览：Python 默认静态服务器返回 `.md` 时可能不带 `charset=utf-8`，浏览器直接打开中文 Markdown 链接容易出现乱码。自带的 `serve_reports.py` 会为 `.md` 和 `.html` 正确设置 UTF-8 响应头。

## 维护说明

- InvestFlow 通过 GitHub 远程插件市场（`cryptowizard0/ai-investment-advisor`，市场名 `investflow`）分发，同时内置 Antigravity（`.agents/skills.json`）与 OpenCode（`opencode.json`）仓库级自动发现，并支持 `skills.sh` 自动发现。
- 投资技能只维护在 `plugins/invest-flow/skills/`，所有平台共享同一份（不要在 `.agents/skills/` 等目录放副本或软链接）。
- 各平台插件清单与市场包装文件：
  - Claude Code：`.claude-plugin/marketplace.json` + `plugins/invest-flow/.claude-plugin/plugin.json`
  - Codex：`.agents/plugins/marketplace.json` + `plugins/invest-flow/.codex-plugin/plugin.json`
  - Cursor：`.cursor-plugin/marketplace.json` + `plugins/invest-flow/.cursor-plugin/plugin.json`
  - GitHub Copilot / Agent Plugins 1.0：`.github/plugin/marketplace.json` + `plugins/invest-flow/plugin.json`
- 发布插件变更时，需同步递增上述全部 manifest 与 marketplace 中的 `version` 字段（由 `plugins/invest-flow/tests/test_package_contracts.py` 与 `./install.sh` 强制校验）。
- README 中的技能名称应与 `plugins/invest-flow/skills/` 下的目录保持一致。
