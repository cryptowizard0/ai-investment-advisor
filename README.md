# InvestFlow

[中文文档](README.zh-CN.md)

InvestFlow is an agent plugin for investment research distributed via GitHub remote Marketplace (`cryptowizard0/ai-investment-advisor`), compatible with Claude Code, Codex, Cursor, GitHub Copilot (VS Code / CLI), Antigravity (Orca), OpenCode, Gemini CLI, and 70+ other agents via `skills.sh`. It bundles reusable skills for market scans, industry-chain research, single-stock analysis, earnings review, reflexivity analysis, and routed market data.

Its flagship workflow is **chain-alpha** — a theme → industry-chain → investable-company funnel with ongoing revenue/profit-delivery tracking. See [Featured Workflow: chain-alpha](#featured-workflow-chain-alpha).

At a glance, the skills fall into three user-facing categories, grouped by purpose (plus a supporting infrastructure layer):

| Category | Input | Start with | For |
|---|---|---|---|
| **1. Find opportunities** | a theme | `chain-alpha` | Turn a big theme into investable companies |
| **2. Research a single stock** | a ticker | `research-stock` | Judge one company from several independent angles |
| **3. Monitor recurring state** | a calendar or index | choose the matching `monitor-*` skill | Run scheduled checks and event-triggered updates |

See [Skills By Category](#skills-by-category) for the full list, including the infrastructure layer.

The canonical plugin package lives in `plugins/invest-flow/`. All 24 packaged skills live in `plugins/invest-flow/skills/` as a single source of truth shared across every agent platform.

## Quick Start

> **Choose one installation channel per agent**: install either via the **native marketplace / workspace auto-discovery** **or** via **`skills.sh`**. Do not install both into the same agent, otherwise every skill will appear twice.

### Multi-Agent Support Matrix

| Agent | Recommended channel | Config / Mechanism |
|---|---|---|
| **Claude Code** | Native Marketplace (`claude plugin`) | `.claude-plugin/marketplace.json` + `.claude-plugin/plugin.json` |
| **Codex** | Native Marketplace (`codex plugin`) | `.agents/plugins/marketplace.json` + `.codex-plugin/plugin.json` |
| **Cursor** | Native Marketplace or `skills.sh` | `.cursor-plugin/marketplace.json` + `.cursor-plugin/plugin.json` |
| **GitHub Copilot (VS Code / CLI)** | Native Marketplace or `skills.sh` | `.github/plugin/marketplace.json` + `plugins/invest-flow/plugin.json` (Agent Plugins 1.0) |
| **Antigravity (Orca)** | Zero-config in cloned repo, or `skills.sh` | `.agents/skills.json` (auto-discovers all 24 skills on open) |
| **OpenCode** | Zero-config in cloned repo, or `skills.sh` | `opencode.json` (`skills.paths`, auto-discovers all 24 skills on open) |
| **Gemini CLI** | Native `gemini skills install --path` or `skills.sh` | Subpath install from `plugins/invest-flow/skills` |
| **Windsurf / Cline / Roo Code / Goose / Amp / Zed / Devin / Pi** | `skills.sh` (`npx -y skills@latest`) | Auto-discovers all 24 skills under `plugins/invest-flow/skills/` |

### Option 1: Native CLI Commands (Recommended — Managed Marketplace)

Native marketplace installs track GitHub (`cryptowizard0/ai-investment-advisor`) directly and update whenever `plugin.json` / `marketplace.json` increments (note: in Claude Code, auto-update is off by default for third-party marketplaces until enabled — see below).

> **Windows users**: Use these native CLI commands directly in PowerShell / Command Prompt (or run `./install.sh` inside WSL / Git Bash).

<details open>
<summary><strong>Claude Code</strong></summary>

```bash
# Register GitHub remote marketplace and install (default local scope keeps git clean)
claude plugin marketplace add cryptowizard0/ai-investment-advisor
claude plugin install invest-flow@investflow --scope local

# Optional: install globally across all directories
# claude plugin install invest-flow@investflow --scope user

# Refresh immediately when a new version is published
claude plugin marketplace update investflow && claude plugin update invest-flow@investflow --scope local
```

Restart/reload Claude Code after installing or updating. Invoke any skill directly in prompts or with `/invest-flow:skill-name`.

> **Automatic updates in Claude Code**: Third-party marketplaces have auto-update **disabled by default**. To enable automatic updates at startup, open `/plugin` → **Marketplaces** → select `investflow` → **Enable auto-update** (or run the refresh command above / `./install.sh update` manually whenever a new version ships).

</details>

<details>
<summary><strong>Codex</strong></summary>

```bash
# Register GitHub remote marketplace and install
codex plugin marketplace add cryptowizard0/ai-investment-advisor
codex plugin add invest-flow@investflow

# Refresh immediately when a new version is published
codex plugin marketplace upgrade investflow && codex plugin add invest-flow@investflow
```

Reload Codex if already open. On older Codex CLI builds without `codex plugin marketplace`, run `/plugins` inside the Codex TUI to add `cryptowizard0/ai-investment-advisor` and install `invest-flow@investflow`.

</details>

<details>
<summary><strong>Cursor</strong></summary>

This repository ships native Cursor plugin manifests (`.cursor-plugin/marketplace.json` and `plugins/invest-flow/.cursor-plugin/plugin.json`). You can register `cryptowizard0/ai-investment-advisor` as a Cursor plugin marketplace source, or install all 24 skills directly via `skills.sh`:

```bash
npx -y skills@latest add cryptowizard0/ai-investment-advisor -a cursor
```

</details>

<details>
<summary><strong>GitHub Copilot (VS Code &amp; Copilot CLI)</strong></summary>

This repository ships `.github/plugin/marketplace.json` and the Agent Plugins 1.0 manifest (`plugins/invest-flow/plugin.json`):

- **VS Code**: Open the Command Palette → `Chat: Manage Plugin Marketplaces` → **Add Marketplace...** → enter `cryptowizard0/ai-investment-advisor`, then install `invest-flow` from the Customize / Browse panel.
- **Copilot CLI**:
  ```bash
  copilot plugin marketplace add cryptowizard0/ai-investment-advisor
  copilot plugin install invest-flow@investflow
  ```
- **Or via `skills.sh`**:
  ```bash
  npx -y skills@latest add cryptowizard0/ai-investment-advisor -a github-copilot
  ```

</details>

<details>
<summary><strong>Antigravity (Orca) &amp; OpenCode (Zero-Config in Cloned Repo)</strong></summary>

Clone and open this repository directly — both clients auto-discover all 24 skills under `plugins/invest-flow/skills/` with zero extra setup, and `git pull` updates them automatically:

- **Antigravity (Orca)**: configured via `.agents/skills.json`.
- **OpenCode**: configured via `opencode.json` (`skills.paths`). Restart OpenCode if already running, or verify with `opencode --pure debug skill`.

If you want to use pure-prompt skills outside the cloned repository, install globally via `skills.sh`:

```bash
npx -y skills@latest add cryptowizard0/ai-investment-advisor -a opencode
# or: npx -y skills@latest add cryptowizard0/ai-investment-advisor -a antigravity
```

</details>

<details>
<summary><strong>Gemini CLI</strong></summary>

Install directly from the `plugins/invest-flow/skills` subpath:

```bash
gemini skills install https://github.com/cryptowizard0/ai-investment-advisor.git --path plugins/invest-flow/skills
```

Or via `skills.sh`:

```bash
npx -y skills@latest add cryptowizard0/ai-investment-advisor -a gemini-cli
```

</details>

<details>
<summary><strong>Other Agents via <code>skills.sh</code> (Windsurf, Cline, Roo Code, Goose, Amp, Zed, Devin, Pi, etc.)</strong></summary>

`npx skills@latest` automatically discovers all 24 skills under `plugins/invest-flow/skills/`:

```bash
# Interactive agent selection
npx -y skills@latest add cryptowizard0/ai-investment-advisor

# Or target a specific agent directly
npx -y skills@latest add cryptowizard0/ai-investment-advisor -a windsurf

# Update installed skills (re-run `add` if upstream added new skills)
npx -y skills@latest update
```

</details>

### Option 2: One-Command Script (`./install.sh`, macOS / Linux / WSL / Git Bash)

`./install.sh` is a minimal, Bash 3.2+ wrapper for native plugins (`claude` / `codex`) and `skills.sh` (`--target other`). It works both inside a cloned repository and standalone outside it, and never modifies Python `.venv` or `.env`.

```bash
# Auto-detect Claude Code / Codex, add GitHub marketplace, and install
./install.sh

# Preview commands with zero side effects
./install.sh --dry-run

# Install for a specific target / scope
./install.sh --target claude --scope user
./install.sh --target codex
./install.sh --target other --agent cursor

# Check installed vs remote latest version (offline-safe)
./install.sh check

# Refresh marketplace and update to the latest version
./install.sh update

# Migrate from legacy repo-local `investflow-local` to GitHub remote `investflow`
./install.sh install --migrate

# Uninstall
./install.sh uninstall --target claude --scope local
```

### Option 3: Let Your AI Agent Install or Update (Copy-Paste Prompts)

**Install Prompt (copy into your Agent):**

```text
Please install the InvestFlow plugin from `cryptowizard0/ai-investment-advisor` for my current agent environment:
- If we are already inside a cloned `ai-investment-advisor` repository (where `./install.sh` exists), run `./install.sh --dry-run` first to preview, then run `./install.sh --yes` and `./install.sh check`, and report the final Summary. If it reports `MANUAL_ACTION` due to a legacy local `investflow-local` source, ask me before running `./install.sh install --migrate --yes`.
- If this repo is NOT cloned locally, do NOT run `curl | bash`; instead run the native CLI commands directly:
  - Claude Code: `claude plugin marketplace add cryptowizard0/ai-investment-advisor` then `claude plugin install invest-flow@investflow --scope local` (or `--scope user` if I want it globally)
  - Codex: `codex plugin marketplace add cryptowizard0/ai-investment-advisor` then `codex plugin add invest-flow@investflow`
  - Other agents: `npx -y skills@latest add cryptowizard0/ai-investment-advisor`
Do not create `.venv`, run `pip install`, or modify `.env`. Tell me if I need to restart/reload the client.
```

**Update Prompt (copy into your Agent):**

```text
Please update my installed InvestFlow plugin (`invest-flow@investflow` from `cryptowizard0/ai-investment-advisor`) to the latest version:
- If `./install.sh` exists in the current workspace, run `./install.sh update --dry-run`, then `./install.sh update --yes` and `./install.sh check`, and report the before/after version and Summary. If it reports `MANUAL_ACTION` for a legacy `investflow-local` source, ask me before running with `--migrate`.
- Otherwise, do NOT run `curl | bash`; run the native update commands directly:
  - Claude Code: `claude plugin marketplace update investflow && claude plugin update invest-flow@investflow`
  - Codex: `codex plugin marketplace upgrade investflow && codex plugin add invest-flow@investflow`
  - Other agents (`skills.sh`): `npx -y skills@latest update` (and mention re-running `npx -y skills@latest add cryptowizard0/ai-investment-advisor` if upstream added new skills)
Tell me if I need to restart/reload the client.
```

### Migrating from Legacy Local `investflow-local`

If you previously installed InvestFlow from a local clone via `/plugin marketplace add .` (`invest-flow@investflow-local`), remove the old local source before switching to the GitHub remote marketplace `investflow` (so skills are not duplicated):

- **Via script**: `./install.sh install --migrate` (preview first with `./install.sh install --migrate --dry-run`).
- **Manual (Claude Code)**:
  ```bash
  claude plugin uninstall invest-flow@investflow-local --scope user   # or --scope local
  claude plugin marketplace remove investflow-local
  claude plugin marketplace add cryptowizard0/ai-investment-advisor
  claude plugin install invest-flow@investflow --scope local
  ```
- **Manual (Codex)**:
  ```bash
  codex plugin remove invest-flow@investflow-local
  codex plugin marketplace remove investflow-local
  codex plugin marketplace add cryptowizard0/ai-investment-advisor
  codex plugin add invest-flow@investflow
  ```

### Workspace, Script Path Boundary & Python Note

- **Remote plugin vs local repository boundary**: Pure-prompt analysis skills work in any directory once installed from the remote GitHub Marketplace. Skills that execute bundled Python helper scripts (`plugins/invest-flow/skills/.../scripts/`), read/write shared `output/cache/market-data/` caches, or use the `./web/run.sh` local report reader (such as `monitor-index-cycle`, `monitor-index-valuation`, `monitor-nhnl-bottom`, `monitor-market-regime`, `chain-alpha-position-plan`, `market-data-router`, `research-reportify`, and `output-report-index`) should still be run inside a cloned copy of this repository.
- **Python environment**: Neither native plugin installation nor `./install.sh` creates `.venv` or installs Python packages. If you use script-backed skills, prepare `.venv` and install `yfinance pandas requests pyyaml` on demand.

Examples (after installation):

```text
Use InvestFlow to run a multi-agent analysis for TSLA.
Use InvestFlow to scan the US market close today.
Use InvestFlow to map the HBM supply chain with chain-alpha.
```

## Featured Workflow: chain-alpha

chain-alpha is InvestFlow's flagship workflow: it turns a big theme into investable companies, defines the entry plan, then keeps tracking whether revenue and profit growth actually deliver. Six skills form a closed loop, orchestrated end-to-end by `chain-alpha`:

```text
theme ─▶ chain-alpha-industry-analysis ─▶ chain-alpha-company-discovery ─▶ chain-alpha-company-verification ─▶ chain-alpha-position-plan ⇄ monitor-chain-alpha-delivery
        industry + growth        sub-links +           4-tier grade               entry decision +         quarterly revenue/
        screen + mismatch        ≤10 candidates        (grading only)             staged buying plan       profit tracking
        └──────────────────── orchestrated by chain-alpha ────────────────────┘
```

Run the whole funnel in one command:

```text
Use invest-flow:chain-alpha to find investable companies in humanoid robots.
```

Funnel discipline: industry definition and growth gate → 2-4 mismatch links → ≤10 candidates per link → top-6 into verification → pass-and-above into step-4 position sizing → 2-3 deep dives. Industry/key-link revenue growth must be >20%, have a clear driver, and last at least 6 months before the workflow enters later steps; industry and company screens must still map back to sustainable profit growth: ≥30% is preferred, 20% is the minimum gate, and <20% is screened out. Step 3 `chain-alpha-company-verification` only grades; positions come exclusively from step 4 `chain-alpha-position-plan` (position cap = drawdown budget / potential risk, with grade/elastic discounts). Names left at `pending-verification` are then tracked quarterly with `monitor-chain-alpha-delivery`, whose grade changes feed back into `chain-alpha-company-verification` and re-trigger step-4 sizing on upgrades. Each step can also run standalone — start with `chain-alpha-industry-analysis` to define the industry, screen growth, and confirm mismatch links cheaply before committing to the full run.

## Skills By Category

InvestFlow's skills group into three user-facing categories by purpose: Chain Alpha, Research, and Monitor, plus a supporting infrastructure layer.

### 1. Find opportunities (you bring a theme)

Turn a big theme into investable companies. `chain-alpha` is the flagship — see [Featured Workflow: chain-alpha](#featured-workflow-chain-alpha).

| Skill | Purpose | Use when |
|---|---|---|
| `chain-alpha` | Orchestrates the four canonical chain-alpha steps (`chain-alpha-industry-analysis` → `chain-alpha-company-discovery` → `chain-alpha-company-verification` → `chain-alpha-position-plan`) with in-step subagent fan-out (parallel by default on Claude Code and on Codex when subagent dispatch tools are available; otherwise serial fallback) and funnel discipline. | You want the full theme-to-company-to-entry-plan workflow in one run. |
| `chain-alpha-industry-analysis` | Plain-language industry definition, growth hard gate with industry-cycle staging (four-stage timeline + current-stage marker), full industry-chain panorama, and supply-demand mismatch link discovery with a profit-growth gate. | You have a big theme and need to understand what the industry actually is, which cycle stage it is in, why growth can stay high, the whole chain, and the links where demand outruns supply and can translate into profit growth. |
| `chain-alpha-company-discovery` | Sub-link breakdown and monopoly screening with CR3, margin, revenue-share, and profit-growth gates. | You confirmed a mismatch link and need the <=10 strongest companies in it. |
| `chain-alpha-company-verification` | 100-point four-tier company verification with profit-growth gating (grading only, no position sizing). | You have candidates and need a gold-pool/pass/pending/reject grade; pass-and-above names hand off to step 4 for sizing. |
| `chain-alpha-position-plan` | chain-alpha step 4: type gate → PE/PS ruler (with alert lines) → 5-year TTM percentile band → potential risk → growth-digestion check → entry decision, position cap, entry range, staged buying plan, and blocking/reopen conditions. | Verification produced a grade and you need an executable entry plan. (Can also run standalone outside chain-alpha for single-stock relative valuation and hypothetical entry planning.) |

### 2. Research a single stock (you bring a ticker)

Judge one company from several independent angles. `research-stock` orchestrates the rest in one session.

| Skill | Purpose | Use when |
|---|---|---|
| `research-stock` | In-session orchestration across the five default single-stock stages (profile → fundamentals → institutional → reflexivity → Reportify). | You want one stock analyzed from several independent angles. |
| `research-profile` | Builds a company primer before investment analysis. | A user is hearing about a company for the first time and needs business, technology, value-chain, AI relevance, competitors, and industry-position context. |
| `research-fundamentals` | Single-stock fundamental, valuation, and technical analysis. | You need a fast but structured view of a company. |
| `research-institutional` | Institutional accumulation and distribution analysis. | You want to judge whether major players are buying, distributing, or hedging. |
| `research-reflexivity` | Soros-style reflexivity analysis with quick (5-minute stage check) and deep (full-cycle) modes. | You need to read where a narrative sits — a fast stage check, or a full narrative/price/reality/reversal map. |
| `research-reportify` | Standardized 8-part stock report with a buy-side-grade decision layer (3-scenario valuation, falsifiable thesis, catalysts, tracking dashboard). | You need a repeatable, formal, trackable report covering facts, interpretation, decision, and risk. |
| `research-earnings` | Institutional earnings, guidance, call, and expectation-gap analysis; it is not one of the five default `research-stock` stages. | The user specifies a reporting period or a relevant new earnings event occurs. |

### 3. Monitor recurring state (you bring a calendar or index)

Recurring reads and index checks that work well as scheduled tasks or event-triggered updates.

| Skill | Fixed cadence | Supplemental triggers | Purpose |
|---|---|---|---|
| `monitor-us-market` | After every completed US trading session | Major after-hours events | Conclusion-first Chinese US market close report with a hard length budget, dynamic sector/theme ranking, and a new-dynamics radar. |
| `monitor-ai-infrastructure` | Weekly | Material hyperscaler capex, architecture, order, or capacity changes | AI infrastructure sector scan whose handoff queue feeds `chain-alpha-industry-analysis` or `chain-alpha`. |
| `monitor-index-cycle` | Lightweight check after each trading day | State change or scheduled review triggers a full report | Primary price-level bull/bear cycle tracker using close-to-close 20% reversal thresholds with failed-rally voiding (pending rally vs confirmed bull, void/confirm lines) and P/E-vs-earnings decomposition; each dated run ships bull/bear Markdown plus one combined HTML page (with full-history bull/bear and rolling 10-year P/E percentile charts). |
| `monitor-index-valuation` | Monthly | Index move of at least ±5%, constituent changes, or material earnings-caliber changes | Index valuation price-sensitivity table (10-year default percentile unified with `monitor-index-cycle`, optional `--index-close` benchmark levels) with single-caliber guardrails and asset-appropriate second ruler (P/B for heavy-asset cyclicals; Forward P/E or P/S preferred for tech/semiconductors). Nasdaq is always NDX. |
| `monitor-nhnl-bottom` | Weekly light check | Sharp drawdowns, capitulation-like sessions, or "is this the bottom?" questions | Elder-style 252-day NH-NL breadth state machine (auxiliary breadth read alongside `monitor-index-cycle`: breadth capitulation, bullish divergence, breadth confirmation) with universe-rescaled thresholds, presets for all ten registered indices, and two-sided trigger playbooks; ships a chart-backed HTML dashboard linking to the full report. |
| `monitor-market-regime` | After cycle or weekly breadth updates | State change, conflict review, or multi-index comparison | Read-only index-only synthesis across `monitor-index-cycle` (bull/bear state), `monitor-nhnl-bottom` (turning-point prompts), and the shared 10-year index valuation cache (display only); ships registry scope validation, 27-cell conflict rules, price-level ladder, weekly replay script, and an offline chart-backed HTML dashboard linking back to the Markdown and sub-reports. |
| `monitor-gpu-rental` | Weekly | Sharp GPU rent moves, major neocloud or hyperscaler earnings | GPU rental price monitor for H100 / H200 / B200 / B300: cross-checks two public daily indices (Silicon Data, Ornn), refuses a one-sided call when they disagree, tracks leading signals, and ships a plain-language HTML page plus a snapshot `.json`. |
| `monitor-ai-capex` | Every three days | Hyperscaler earnings, large AI bond deals, sharp moves in Oracle credit | AI capital-expenditure risk monitor: eight indicators in three pillars (financing, compute demand, payback) scored 0-100 and averaged into one coefficient with 30/50/70 zones, change versus the previous run, and zone-crossing alerts; reuses the `monitor-gpu-rental` cache and ships a plain-language HTML page plus a snapshot `.json`. |
| `monitor-gold` | Weekly | FOMC, CPI, real-rate, geopolitical, or abnormal-price events | Gold trend, bubble-risk, and macro-driver analysis. |
| `monitor-chain-alpha-delivery` | After quarterly earnings | Material order, capacity, customer, guidance, or competitive-structure changes | Revenue/profit-delivery tracking that feeds grade changes back into Chain Alpha and can retrigger `chain-alpha-position-plan`. |

### Infrastructure (supporting layer, no investment view of its own)

| Skill | Purpose | Use when |
|---|---|---|
| `market-data-router` | Routed market-data fetching and fallback logic, a one-command data refresh for the index monitors (`refresh_index_data.py --all`), plus the shared index valuation cache and percentile definition used by the index skills. | Another workflow needs bars, quote data, options context, or cached market data. |
| `output-report-index` | Markdown and static HTML index pages for generated reports. | You explicitly ask to generate or update the report index under `output/`. |

## Use Skills In Agent

Use InvestFlow through natural-language prompts in Codex or Claude Code. Prefer skill names when you want a specific workflow:

```text
Use invest-flow:research-stock to analyze TSLA.
Use invest-flow:monitor-us-market to scan today's US market close.
Use invest-flow:chain-alpha to find investable companies in AI data center power.
Use invest-flow:research-reflexivity in quick mode to check NVIDIA's current narrative stage.
Use invest-flow:monitor-index-valuation to build a valuation-sensitivity table for the STAR 50 index.
Use invest-flow:monitor-index-cycle to update the SOX bull and bear market cycle tables.
Use invest-flow:monitor-nhnl-bottom to read the SOX breadth state machine.
Use invest-flow:monitor-market-regime to run an index health check for SOX and NDX.
Use invest-flow:monitor-gpu-rental to update this week's GPU rental report.
Use invest-flow:monitor-ai-capex to update the AI capex risk report.
Use invest-flow:chain-alpha-position-plan to create NVDA's entry decision, position cap, entry range, and staged buying plan.
Use invest-flow:research-earnings to analyze NVIDIA's latest earnings.
Use invest-flow:output-report-index to update the output report index.
```

For provider-backed market data, create a local `.env` from `.env_example` and add the relevant API keys. When web research is needed, skills prefer installed Firecrawl skills first and fall back to the session's built-in web search or browser tools.

## Local Report Reader

The primary local reader lives under `web/`. It scans Markdown reports in `output/{chain-alpha,monitor,research}/`, exposes metadata, search, facets, live change events, and raw Markdown through FastAPI, and renders reports in a light React two-pane interface.

Key features:

- **Full-text search with snippets**: SQLite FTS5 trigram search (`3+` characters with BM25 ranking and highlighted snippets; `<3` characters matches extracted tickers directly), combinable with sidebar filters.
- **Multi-facet filtering**: Narrow the report list by one or more **categories**, **skills**, **tickers**, and **industry-chain themes** (normalized via `web/backend/aliases.json`), plus an inclusive **date range**; active filters combine and clear together.
- **Live file watching & SSE sync**: Watches `output/` via `watchdog` and streams incremental `added` / `updated` / `removed` events over `/api/events`. New or edited reports update automatically, recently changed items highlight briefly, and an open report shows a reload prompt (`刷新正文`) when modified on disk.
- **Numbered revision grouping**: For numbered revisions such as `(1)` and `(2)`, the reader shows the highest suffix by default and keeps earlier copies in an expandable “旧版本” list.
- **In-app report links**: Relative links between Markdown reports resolve to hash routes inside the reader with back-button navigation (`← 返回`).

Start the complete reader with one command:

```bash
./web/run.sh
```

Then open `http://127.0.0.1:8000/`. The launcher ensures the `.venv` backend dependencies are present, installs locked frontend packages when needed, rebuilds a missing or stale Vite bundle, and binds uvicorn only to `127.0.0.1`.

## Output Paths

Generated reports and cache files are written under `output/`:

| Workflow | Output path |
|---|---|
| Chain Alpha series | `output/chain-alpha/` |
| Research series | `output/research/` |
| Monitor series | `output/monitor/` |
| Report index | `output/index.md`, `output/index.html` |
| Market data cache | `output/cache/market-data/` (including `daily-bars/`, `index-cycle/`, `nhnl/`, `index-valuation/`, `gpu-rental/`, `ai-capex/`); set `INVESTFLOW_CACHE_DIR` to share the index caches between worktrees |

The output root is limited to these three topic directories, `cache/`, and the two root index files.

Within each series folder, report files are distinguished by skill prefixes (e.g. `chain-alpha-industry-analysis-...`, `research-fundamentals-...`, `monitor-us-market-...`, etc.). Normal duplicate handling still applies using `(1)`, `(2)` suffixes.

Report generators avoid overwriting and append numbered suffixes such as `(1)` and `(2)` when a dated report filename already exists; all four index monitor skills (`monitor-index-cycle`, `monitor-nhnl-bottom`, `monitor-index-valuation`, `monitor-market-regime`) follow the unified `{CODE}-{YYYY-MM-DD}` naming convention. `monitor-index-cycle`, `monitor-nhnl-bottom`, and `monitor-market-regime` also output companion offline chart-backed HTML dashboards under `output/monitor/` that link back to their Markdown reports; each `monitor-market-regime` page also gets a same-stem snapshot `.json` for downstream publishing. `monitor-gpu-rental` writes the same Markdown / HTML / `.json` trio without a code in the name (`monitor-gpu-rental-{YYYY-MM-DD}`), and so does `monitor-ai-capex`.

The generated HTML reader remains available as a legacy fallback through the UTF-8 report server:

```bash
python plugins/invest-flow/skills/output-report-index/scripts/serve_reports.py --port 8000
# then open http://127.0.0.1:8000/output/index.html
```

## Legacy Report Index Reader

`output-report-index` builds two local index files from the Markdown reports already under `output/`:

- `output/index.md` - a Markdown index grouped by first-level output category.
- `output/index.html` - a static single-page report reader with metrics, search, collapsible categories, and on-demand Markdown rendering.

The skill is intentionally passive. It should only run when the user explicitly asks to generate or update the index, for example:

```text
Generate the report index.
Update the report index.
Use invest-flow:output-report-index to update the output report index.
```

To regenerate the files manually:

```bash
python plugins/invest-flow/skills/output-report-index/scripts/generate_index.py
```

The generated HTML page does not convert each report into a separate HTML file. Report links use hash routes inside `output/index.html`; when a report is selected, the page calls `fetch()` for the original `.md` file and renders it in the reader pane. The direct-source links still point to the original Markdown files.

For local preview, use the bundled UTF-8 server:

```bash
python plugins/invest-flow/skills/output-report-index/scripts/serve_reports.py --port 8000
```

Then open:

```text
http://127.0.0.1:8000/output/index.html
```

Avoid using bare `python -m http.server` for this reader. Python's default static server can serve `.md` files without `charset=utf-8`, and Chrome may display Chinese report text as mojibake when opening direct Markdown links. The bundled `serve_reports.py` sets UTF-8 headers for `.md` and `.html` files.

## Maintenance Notes

- InvestFlow is distributed as a GitHub remote marketplace plugin (`cryptowizard0/ai-investment-advisor`, marketplace name `investflow`), ships workspace auto-discovery configs for Antigravity (`.agents/skills.json`) and OpenCode (`opencode.json`), and is auto-discovered by `skills.sh`.
- Keep investment skills only under `plugins/invest-flow/skills/`; all platforms load the same skill files (do not add duplicate copies or `.agents/skills` symlinks).
- Platform marketplace & manifest wrappers:
  - Claude Code: `.claude-plugin/marketplace.json` + `plugins/invest-flow/.claude-plugin/plugin.json`
  - Codex: `.agents/plugins/marketplace.json` + `plugins/invest-flow/.codex-plugin/plugin.json`
  - Cursor: `.cursor-plugin/marketplace.json` + `plugins/invest-flow/.cursor-plugin/plugin.json`
  - GitHub Copilot / Agent Plugins 1.0: `.github/plugin/marketplace.json` + `plugins/invest-flow/plugin.json`
- When releasing plugin changes, increment every `version` field across all manifests and marketplaces in sync (enforced by `plugins/invest-flow/tests/test_package_contracts.py` and `./install.sh`).
- Keep README skill names aligned with the directories under `plugins/invest-flow/skills/`.
