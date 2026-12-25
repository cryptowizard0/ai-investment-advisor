<div align="center">

<img src="plugins/invest-flow/assets/logo.png" alt="InvestFlow" width="84" />

# InvestFlow

**AI-native investment research workflows for coding agents.**

24 reusable skills for industry-chain stock picking, multi-angle equity research, and recurring market monitoring — packaged as a single-source plugin for Claude Code, Codex, Cursor, GitHub Copilot, Antigravity, OpenCode, Gemini CLI, and 70+ agents via `skills.sh`.

<p>
  <img src="https://img.shields.io/badge/Skills-24-111827?style=flat-square" alt="24 Skills" />
  <img src="https://img.shields.io/badge/Workflows-Chain%20Alpha%20%C2%B7%20Research%20%C2%B7%20Monitor-2563EB?style=flat-square" alt="Workflows" />
  <img src="https://img.shields.io/badge/Distribution-Marketplace%20%26%20skills.sh-111827?style=flat-square" alt="Multi-Agent" />
</p>

<p>
  <strong>English</strong> · <a href="README.zh-CN.md">简体中文</a>
  &nbsp;&nbsp;|&nbsp;&nbsp;
  <a href="#quick-start">Quick Start</a> ·
  <a href="#featured-workflow-chain-alpha">Chain Alpha</a> ·
  <a href="#skills">Skills</a> ·
  <a href="#local-report-reader">Report Reader</a>
</p>

</div>

---

## Overview

InvestFlow organizes 24 skills under `plugins/invest-flow/skills/` into three core workflows plus a shared infrastructure layer:

| Workflow | You Bring | Start With | Outcome |
|---|---|---|---|
| **Chain Alpha** | A theme | `chain-alpha` | Turn a macro or tech theme into verified companies, entry ranges, and position caps |
| **Research** | A ticker | `research-stock` | Evaluate one company across profile, fundamentals, institutional flow, reflexivity, and a formal report |
| **Monitor** | A cadence or index | `monitor-*` | Track US market closes, index cycles & breadth, GPU rental, AI capex risk, gold, and earnings delivery |

<sub>Plus 2 supporting infrastructure skills: <code>market-data-router</code> (data routing & shared index caches) and <code>output-report-index</code> (static index generation).</sub>

---

## Quick Start

Install via the native marketplace for **Claude Code** / **Codex**, or use **`skills.sh`** for 70+ compatible agents:

```bash
# Claude Code (Native Marketplace)
claude plugin marketplace add cryptowizard0/ai-investment-advisor
claude plugin install invest-flow@investflow --scope local

# Codex (Native Marketplace)
codex plugin marketplace add cryptowizard0/ai-investment-advisor
codex plugin add invest-flow@investflow

# Cursor / Windsurf / Cline / 70+ Agents (skills.sh)
npx -y skills@latest add cryptowizard0/ai-investment-advisor
```

> [!IMPORTANT]
> **Choose one channel per agent.** Do not install via both a native marketplace (or workspace auto-discovery) and `skills.sh` in the same client, or every skill will appear twice.

<details>
<summary><strong>All Supported Agents & Platform Setup</strong> (Cursor, Copilot, Antigravity, OpenCode, Gemini CLI, Updates)</summary>

| Agent | Recommended Channel | Mechanism |
|---|---|---|
| **Claude Code** | Native Marketplace (`claude plugin`) | `.claude-plugin/marketplace.json` |
| **Codex** | Native Marketplace (`codex plugin`) | `.agents/plugins/marketplace.json` |
| **Cursor** | Native Marketplace or `skills.sh` | `.cursor-plugin/marketplace.json` |
| **GitHub Copilot** | Native Marketplace or `skills.sh` | `.github/plugin/marketplace.json` + `plugin.json` (Agent Plugins 1.0) |
| **Antigravity (Orca)** | Zero-config in cloned repo, or `skills.sh` | `.agents/skills.json` |
| **OpenCode** | Zero-config in cloned repo, or `skills.sh` | `opencode.json` (`skills.paths`) |
| **Gemini CLI** | Native subpath install or `skills.sh` | `plugins/invest-flow/skills` |
| **Windsurf, Cline, Roo Code, Goose, Amp, Zed, Devin, Pi** | `skills.sh` | Auto-discovers `plugins/invest-flow/skills/` |

- **Claude Code updates**: Run `claude plugin marketplace update investflow && claude plugin update invest-flow@investflow --scope local`, or enable auto-update via `/plugin` → **Marketplaces** → `investflow` → **Enable auto-update**. Use `--scope user` to install globally.
- **Codex updates**: Run `codex plugin marketplace upgrade investflow && codex plugin add invest-flow@investflow`. On older builds without `marketplace`, use `/plugins` inside the TUI.
- **Cursor**: Register `cryptowizard0/ai-investment-advisor` as a marketplace source, or run `npx -y skills@latest add cryptowizard0/ai-investment-advisor -a cursor`.
- **GitHub Copilot**:
  - **VS Code**: Command Palette → `Chat: Manage Plugin Marketplaces` → **Add Marketplace...** → `cryptowizard0/ai-investment-advisor`.
  - **Copilot CLI**: `copilot plugin marketplace add cryptowizard0/ai-investment-advisor && copilot plugin install invest-flow@investflow`.
- **Antigravity (Orca) & OpenCode**: Clone and open the repo for zero-config discovery (`git pull` updates automatically; verify OpenCode with `opencode --pure debug skill`). For global use outside the repo, install via `npx -y skills@latest add cryptowizard0/ai-investment-advisor -a antigravity` (or `-a opencode`).
- **Gemini CLI**:
  ```bash
  gemini skills install https://github.com/cryptowizard0/ai-investment-advisor.git --path plugins/invest-flow/skills
  ```
- **`skills.sh` updates**: Run `npx -y skills@latest update` (re-run `add` if upstream added new skills).

</details>

<details>
<summary><strong>One-Command Installer (<code>./install.sh</code>) & Legacy Migration</strong></summary>

`./install.sh` is a minimal Bash 3.2+ wrapper (macOS / Linux / WSL / Git Bash) that manages `claude`, `codex`, and `skills.sh` without touching `.venv` or `.env`. Windows users outside WSL/Git Bash can run the native CLI commands above directly in PowerShell.

```bash
./install.sh                           # Auto-detect Claude Code / Codex and install
./install.sh --dry-run                 # Preview commands with zero side effects
./install.sh check                     # Compare installed vs remote version (offline-safe)
./install.sh update                    # Refresh marketplace and update
./install.sh --target claude --scope user
./install.sh --target other --agent cursor
./install.sh uninstall --target claude --scope local
```

**Migrating from legacy repo-local `investflow-local`:**

```bash
# Via script (preview with --dry-run first)
./install.sh install --migrate

# Or manually (Claude Code / Codex)
claude plugin uninstall invest-flow@investflow-local --scope user && claude plugin marketplace remove investflow-local
codex plugin remove invest-flow@investflow-local && codex plugin marketplace remove investflow-local
```

</details>

<details>
<summary><strong>Copy-Paste Prompts to Let Your Agent Install or Update</strong></summary>

**Install:**

```text
Install the InvestFlow plugin from `cryptowizard0/ai-investment-advisor` for my current agent:
- If `./install.sh` exists in the workspace, preview with `./install.sh --dry-run`, then run `./install.sh --yes` and `./install.sh check`, and report the Summary. If it reports `MANUAL_ACTION` for a legacy `investflow-local` source, ask me before running `./install.sh install --migrate --yes`.
- Otherwise, do NOT run `curl | bash`; run the native CLI command directly (`claude plugin`, `codex plugin`, or `npx -y skills@latest add cryptowizard0/ai-investment-advisor`).
Do not create `.venv`, run `pip install`, or edit `.env`. Tell me if a client reload is required.
```

**Update:**

```text
Update my installed InvestFlow plugin (`invest-flow@investflow`) to the latest version:
- If `./install.sh` exists, run `./install.sh update --dry-run`, then `./install.sh update --yes` and `./install.sh check`, reporting before/after versions. Ask before using `--migrate` if `MANUAL_ACTION` is reported.
- Otherwise, run the native update command for my client (`claude plugin marketplace update investflow && claude plugin update invest-flow@investflow`, `codex plugin marketplace upgrade investflow && codex plugin add invest-flow@investflow`, or `npx -y skills@latest update`).
Tell me if a client reload is required.
```

</details>

<details>
<summary><strong>Workspace Boundary & Python Environment</strong></summary>

- **Remote plugin vs local clone**: Pure-prompt analysis skills work in any directory once installed from the remote marketplace. Script-backed skills (`monitor-index-*`, `monitor-nhnl-bottom`, `monitor-market-regime`, `monitor-gpu-rental`, `monitor-ai-capex`, `monitor-gold`, `chain-alpha-position-plan`, `market-data-router`, `research-reportify`, `output-report-index`) and the `./web/run.sh` reader should run inside a cloned repository.
- **Python dependencies**: Neither marketplace installation nor `./install.sh` creates `.venv`. For script-backed skills, prepare `.venv` and install `yfinance pandas requests pyyaml`.
- **Market data & web search**: Copy `.env_example` to `.env` to add provider API keys. When web research is needed, skills prefer installed Firecrawl skills and fall back to built-in web search or browser tools.

</details>

---

## Featured Workflow: `chain-alpha`

InvestFlow's flagship workflow converts a broad theme into investable companies with disciplined funnel gates, explicit position sizing, and quarterly delivery tracking.

```mermaid
flowchart LR
    T(["Theme"]) --> A["1. Industry & Mismatch"] --> B["2. Monopoly Screen"] --> C["3. 4-Tier Verification"] --> D["4. Position Plan"]
    C -. "Pending names" .-> E["Quarterly Delivery"]
    E -. "Upgrade & re-size" .-> D
```

- **Disciplined funnel**: Industry revenue growth >20% (≥6-month runway) → 2–4 supply-demand mismatch links → ≤10 candidates per link → Top-6 verified (profit growth ≥20%, preferred ≥30%).
- **Strict separation of judgment & sizing**: Step 3 (`chain-alpha-company-verification`) only grades (`Gold Pool` / `Pass` / `Pending` / `Reject`); Step 4 (`chain-alpha-position-plan`) owns entry ranges and sizing (`Position Cap = Drawdown Budget ÷ Potential Risk`).
- **Closed delivery loop**: `Pending` names are tracked quarterly via `monitor-chain-alpha-delivery`; grade upgrades feed back into verification and re-trigger Step 4 sizing.

Run the entire workflow in one prompt (or invoke any step standalone):

```text
Use invest-flow:chain-alpha to find investable companies in humanoid robots.
```

---

## Skills

### 1. Chain Alpha — Theme to Position Plan

| Skill | Role |
|---|---|
| `chain-alpha` | End-to-end orchestrator across steps 1–4 with in-step subagent parallel fan-out and strict funnel discipline. |
| `chain-alpha-industry-analysis` | Plain-language industry definition, growth & cycle-stage gate, full value-chain map, and supply-demand mismatch discovery. |
| `chain-alpha-company-discovery` | Sub-link breakdown and global monopoly screening (CR3, margins, revenue share, profit growth) outputting ≤10 candidates/link. |
| `chain-alpha-company-verification` | 100-point four-tier grading (`Gold Pool` / `Pass` / `Pending` / `Reject`) with dual-track revenue-share and profit-growth gates. |
| `chain-alpha-position-plan` | Type gate, 5-year TTM PE/PS percentile band, potential drawdown, growth-digestion check, entry range, position cap, and staged buying plan. |

### 2. Research — Single-Stock Deep Dive

| Skill | Role |
|---|---|
| `research-stock` | Orchestrates the 5 default single-stock stages (profile → fundamentals → institutional → reflexivity → Reportify) in one session. |
| `research-profile` | Pre-research company primer: business model, revenue mix, tech moat, value-chain position, AI relevance, and competitors. |
| `research-fundamentals` | Structured fundamental, valuation, catalyst, and technical assessment. |
| `research-institutional` | Volume-price, microstructure, and options-flow analysis to detect institutional accumulation or distribution. |
| `research-reflexivity` | Soros reflexivity framework in quick (5-minute stage check) or deep (full narrative/price/reality cycle) mode. |
| `research-reportify` | Standardized 8-part buy-side report with 3-scenario valuation, falsifiable thesis, catalyst calendar, and tracking dashboard. |
| `research-earnings` | Institutional earnings, guidance, call, and expectation-gap review (run on-demand; outside the 5 default stages). |

### 3. Monitor — Recurring Market & Risk Tracking

| Skill | Cadence | Focus |
|---|---|---|
| `monitor-us-market` | Daily (US close) | Conclusion-first Chinese US market close review with dynamic sector/theme ranking and next-day plan. |
| `monitor-ai-infrastructure` | Weekly | Quantified AI infrastructure sector scan that feeds qualifying themes into `chain-alpha`. |
| `monitor-index-cycle` | Daily light check | Close-to-close ±20% bull/bear cycle state machine with 180-day failed-rally voiding, P/E vs earnings decomposition, and combined HTML chart page. |
| `monitor-index-valuation` | Monthly / ±5% move | 10-year index TTM P/E percentile sensitivity table (shared cache with `monitor-index-cycle`) and asset-appropriate second ruler. |
| `monitor-nhnl-bottom` | Weekly / sharp drop | Elder 252-day NH-NL breadth state machine across 10 registered indices for capitulation, divergence, and top exhaustion, with HTML dashboard. |
| `monitor-market-regime` | Post-cycle / breadth | Read-only index regime synthesis combining cycle state, breadth, and 10-year valuation with a 27-cell conflict matrix, price ladder, and offline HTML dashboard. |
| `monitor-gpu-rental` | Weekly | H100/H200/B200/B300 rental price monitor cross-checking Silicon Data and Ornn indices, leading signals, HTML page, and `.json` snapshot. |
| `monitor-ai-capex` | Every 3 days | 8-indicator AI capex risk index across financing, compute demand, and payback (30/50/70 risk zones, delta alerts, HTML page, and `.json` snapshot). |
| `monitor-gold` | Weekly / macro event | 7-indicator gold risk score across real rates, positioning, silver, futures premium, and gold vs S&P 500 (30/60/80 risk zones, HTML page, and `.json` snapshot); trading advice stays in the `.md` report. |
| `monitor-chain-alpha-delivery` | Quarterly earnings | 5-stage delivery tracking (`orders → capacity → ramp → revenue → profit`) that updates `chain-alpha` grades and triggers re-sizing. |

### 4. Infrastructure

| Skill | Role |
|---|---|
| `market-data-router` | Market-data routing with fallback logic, one-command index data refresh (`refresh_index_data.py --all`), and shared valuation caches. |
| `output-report-index` | Passive builder for `output/index.md` and the legacy static `output/index.html` index page (runs only when explicitly requested). |

---

## Usage Examples

Invoke any workflow in natural language — naming the skill explicitly guarantees exact routing:

```text
# Theme → Companies → Position Plan
Use invest-flow:chain-alpha to map the AI data center power supply chain.
Use invest-flow:chain-alpha-position-plan to build NVDA's entry range and staged buying plan.

# Single-Stock Research
Use invest-flow:research-stock to analyze TSLA.
Use invest-flow:research-earnings to review NVIDIA's latest earnings.
Use invest-flow:research-reflexivity in quick mode to check NVDA's narrative stage.

# Recurring Monitors
Use invest-flow:monitor-us-market to scan today's US market close.
Use invest-flow:monitor-market-regime to run an index regime check for SOX and NDX.
Use invest-flow:monitor-ai-capex to update the AI capex risk monitor.
Use invest-flow:monitor-gold to update the gold risk monitor.
```

---

## Local Report Reader

Browse, search, and filter all generated reports in a local two-pane web UI (FastAPI + React + Vite):

```bash
./web/run.sh
# Open http://127.0.0.1:8000/
```

- **Full-text search**: SQLite FTS5 trigram search with BM25 ranking and highlighted snippets (`<3` chars matches tickers directly).
- **Multi-facet filters**: Combine categories, skills, tickers, normalized industry themes (`web/backend/aliases.json`), and date ranges.
- **Live sync**: Watches `output/` via `watchdog` and streams incremental SSE updates (`/api/events`) with in-app reload prompts.
- **Revision grouping & navigation**: Surfaces the latest numbered revision `(1)`, `(2)` by default, tucks older copies away, and resolves cross-report links in-app.

### Output Layout

```text
output/
├── chain-alpha/            # Chain Alpha reports
├── research/               # Single-stock research reports
├── monitor/                # Market, index, GPU rental, AI capex & gold reports + companion HTML dashboards & JSON snapshots
├── cache/market-data/      # Shared bars, closes, valuations, NH-NL, GPU, capex & gold caches (override via INVESTFLOW_CACHE_DIR)
├── index.md                # Passive report index (Markdown)
└── index.html              # Passive report index (legacy static reader)
```

<sub>Reports never overwrite existing files — duplicate filenames auto-increment with <code>(1)</code>, <code>(2)</code> suffixes. Index monitors follow unified <code>{CODE}-{YYYY-MM-DD}</code> naming.</sub>

<details>
<summary><strong>Legacy Static HTML Index (<code>output-report-index</code>)</strong></summary>

When explicitly asked (`Use invest-flow:output-report-index to update the output report index`), or manually via CLI, InvestFlow generates `output/index.md` and a static hash-routed `output/index.html`:

```bash
python plugins/invest-flow/skills/output-report-index/scripts/generate_index.py
python plugins/invest-flow/skills/output-report-index/scripts/serve_reports.py --port 8000
# Open http://127.0.0.1:8000/output/index.html
```

Use the bundled `serve_reports.py` instead of bare `python -m http.server` so `.md` and `.html` files are served with explicit `charset=utf-8` headers.

</details>

---

## Maintenance

- **Single source of truth**: Maintain skills exclusively under `plugins/invest-flow/skills/` (never duplicate or symlink into `.agents/skills/` or `.claude/skills/`).
- **Platform wrappers**: Marketplace & manifest files live in `.claude-plugin/`, `.agents/plugins/`, `.cursor-plugin/`, `.github/plugin/`, `plugins/invest-flow/`, `.agents/skills.json`, and `opencode.json`.
- **Version sync**: Bump every manifest and marketplace `version` in lockstep when releasing — enforced by `plugins/invest-flow/tests/test_package_contracts.py` and `./install.sh`.
- **Naming alignment**: Keep skill IDs across README and `plugins/invest-flow/skills/` strictly aligned.
