# Agent Guidelines

## Project Overview

This repository is an AI-driven investment analysis system packaged as a plugin distributed via GitHub remote Marketplace (`cryptowizard0/ai-investment-advisor`, marketplace name `investflow`), compatible with Claude Code, Codex, Cursor, GitHub Copilot (VS Code / CLI), Antigravity (Orca), OpenCode, Gemini CLI, and other agents via `skills.sh`. The canonical runtime surface is `plugins/invest-flow/`, which contains the plugin manifests, assets, and all investment skills. The skills directory is shared by all platforms; only the manifest/marketplace/discovery wrappers differ.

**Project Language**: Documentation and investment reports are primarily in Chinese (中文). Code comments are in English. Financial terms remain in English (RSI, MACD, P/E, OBV, etc.).

## Technology Stack

- **Python**: 3.12.10 (virtual environment at `.venv/`)
- **Web reader**: FastAPI + uvicorn backend, React + Vite + TypeScript frontend
- **Agent runtimes**: Claude Code, Codex, Cursor, GitHub Copilot, Antigravity (Orca), OpenCode, and `skills.sh`-compatible agents
- **Key Python Libraries**:
  - `yfinance`
  - `pandas`
  - `requests`
  - `PyYAML`

## Current Repository Structure

```text
.
├── AGENTS.md
├── CLAUDE.md            # imports AGENTS.md for Claude Code
├── README.md
├── README.zh-CN.md
├── install.sh           # lightweight Bash 3.2+ plugin installer/updater (Claude/Codex/skills.sh)
├── opencode.json        # OpenCode workspace skill path config (points to plugins/invest-flow/skills)
├── .agents/
│   ├── skills.json                 # Antigravity / Orca workspace skill path config
│   └── plugins/
│       └── marketplace.json        # Codex marketplace (investflow)
├── .claude-plugin/
│   └── marketplace.json            # Claude Code marketplace (investflow)
├── .cursor-plugin/
│   └── marketplace.json            # Cursor marketplace (investflow)
├── .github/
│   └── plugin/
│       └── marketplace.json        # GitHub Copilot / VS Code marketplace (investflow)
├── plugins/
│   └── invest-flow/
│       ├── plugin.json                  # Agent Plugins 1.0 / GitHub Copilot manifest
│       ├── .codex-plugin/plugin.json    # Codex manifest
│       ├── .claude-plugin/plugin.json   # Claude Code manifest
│       ├── .cursor-plugin/plugin.json   # Cursor manifest
│       ├── assets/
│       └── skills/
│           ├── monitor-ai-capex/
│           ├── monitor-ai-infrastructure/
│           ├── chain-alpha-industry-analysis/
│           ├── chain-alpha-company-discovery/
│           ├── chain-alpha-company-verification/
│           ├── chain-alpha/
│           ├── monitor-chain-alpha-delivery/
│           ├── research-profile/
│           ├── chain-alpha-position-plan/
│           ├── research-fundamentals/
│           ├── research-earnings/
│           ├── research-institutional/
│           ├── monitor-index-valuation/
│           ├── monitor-index-cycle/
│           ├── monitor-market-regime/
│           ├── monitor-nhnl-bottom/
│           ├── monitor-gold/
│           ├── monitor-gpu-rental/
│           ├── research-reflexivity/
│           ├── research-reportify/
│           ├── monitor-us-market/
│           ├── research-stock/
│           ├── output-report-index/
│           └── market-data-router/
├── web/
│   ├── backend/                    # FastAPI report metadata/raw API
│   ├── frontend/                   # React/Vite report reader
│   └── run.sh                      # local one-command launcher
├── output/
│   ├── chain-alpha/
│   ├── research/
│   ├── monitor/
│   ├── index.md
│   ├── index.html
│   └── cache/market-data/
└── .venv/
```

## Source Of Truth

- Investment skills live only in `plugins/invest-flow/skills/`. All supported agents load the same skill files.
- Codex plugin discovery metadata lives in `.agents/plugins/marketplace.json`.
- Claude Code plugin discovery metadata lives in `.claude-plugin/marketplace.json`.
- Cursor plugin discovery metadata lives in `.cursor-plugin/marketplace.json` and `plugins/invest-flow/.cursor-plugin/plugin.json`.
- GitHub Copilot / Agent Plugins 1.0 discovery metadata lives in `.github/plugin/marketplace.json` and `plugins/invest-flow/plugin.json`.
- Antigravity (Orca) workspace discovery points to `plugins/invest-flow/skills` via `.agents/skills.json`.
- OpenCode workspace discovery points to `./plugins/invest-flow/skills` via `opencode.json`.
- Do not reintroduce duplicate investment skills or symlinks under `.agents/skills/`, `.claude/skills/`, or legacy agent-definition folders.

## Key Files

- `install.sh` - lightweight Bash 3.2+ plugin installer/updater (`install|update|check|uninstall` for Claude Code, Codex, and `skills.sh`; supports `--migrate`, `--dry-run`, `--yes`, and in-repo/standalone dual mode without touching `.venv` or `.env`)
- `plugins/invest-flow/plugin.json` - Agent Plugins 1.0 / GitHub Copilot plugin manifest
- `plugins/invest-flow/.codex-plugin/plugin.json` - Codex plugin manifest
- `plugins/invest-flow/.claude-plugin/plugin.json` - Claude Code plugin manifest
- `plugins/invest-flow/.cursor-plugin/plugin.json` - Cursor plugin manifest
- `.agents/plugins/marketplace.json` - Codex marketplace entry (`investflow`)
- `.claude-plugin/marketplace.json` - Claude Code marketplace entry (`investflow`)
- `.cursor-plugin/marketplace.json` - Cursor marketplace entry (`investflow`)
- `.github/plugin/marketplace.json` - GitHub Copilot / VS Code marketplace entry (`investflow`)
- `.agents/skills.json` - Antigravity / Orca workspace skill path config
- `opencode.json` - OpenCode workspace skill path config
- `CLAUDE.md` - Claude Code memory entry that imports this file via `@AGENTS.md`
- `plugins/invest-flow/skills/research-stock/scripts/orchestrator.py` - multi-agent orchestration entrypoint
- `plugins/invest-flow/skills/market-data-router/scripts/fetch_market_data.py` - market data router entrypoint
- `plugins/invest-flow/skills/market-data-router/scripts/cache_paths.py` - single rule for the index cache location (`INVESTFLOW_CACHE_DIR`, default `output/cache/market-data`)
- `plugins/invest-flow/skills/market-data-router/scripts/refresh_index_data.py` - one command (`--all` / `--code`) that refreshes index closes, constituent daily bars and valuations (skipped within 7 days of the last fetch unless `--force`); short terminal summary, details in `refresh-index-data.log`, non-zero exit on failed or stale data; does not rebuild cycles, breadth or reports
- `plugins/invest-flow/skills/market-data-router/scripts/daily_bars.py` - shared pool of constituent daily bars (`fetch`, `show`): each security once per refresh, whole-file replacement, stale marking on failed fetches, refresh lock, and the coverage-based breadth cutoff
- `plugins/invest-flow/skills/market-data-router/scripts/index_closes.py` - shared daily closes of the registered indices (`fetch`, `show`): one source per index from `close_source` in the registry, full-history replacement only after an overlap check against the old file, stale/lagging report through the exit code
- `plugins/invest-flow/skills/market-data-router/scripts/index_valuation.py` - shared index valuation series cache (StockCheck weekly P/E + P/B fetch, self-built series import, show) and the single percentile definition (strictly-below share, trailing calendar-year window, >=20 observations) used by monitor-index-cycle and monitor-index-valuation
- `plugins/invest-flow/skills/market-data-router/scripts/report_wording.py` - single wording gate for the public index and GPU reports: bans operating advice, market views and probability estimates, lets disclaimers such as 不是买卖点 through; the cycle, NH-NL, regime and GPU renderers call it before writing, and the CLI checks finished files
- `plugins/invest-flow/skills/research-earnings/scripts/generate_report.py` - earnings report analysis skeleton generator
- `plugins/invest-flow/skills/monitor-index-valuation/scripts/generate_report.py` - index valuation price-sensitivity table generator (10y default percentile column from the shared cache, optional `--index-close` index-level column and second-ruler table)
- `plugins/invest-flow/skills/monitor-index-cycle/scripts/calculate_cycles.py` - close-to-close threshold cycle detector for index bull/bear tables, with failed-rally voiding (180-day guard) and rally-pending-bull (`反弹（牛市待确认）`) / confirmed bull state lines; `rally_history()` counts how every earlier 20% rally of the same index ended (upgraded / voided / reversed) with the case list, and says 样本不足 below 10 cases
- `plugins/invest-flow/skills/monitor-index-cycle/scripts/pe_decompose.py` - splits each cycle into P/E change and implied TTM earnings change (估值杀/盈利杀) and places a pending rally (`反弹（牛市待确认）`) in its valuation cell
- `plugins/invest-flow/skills/monitor-index-cycle/scripts/render_cycle_html.py` - one chart-backed HTML page per index run combining the bull and bear reports: status, position gauge, full-history log-scale bull/bear chart (optional `--prices-file` draws the real weekly line and voided-rally marks), rolling 10-year P/E percentile chart over the bull/bear bands with finished peaks/troughs marked (optional `--pe-file`; shared `index_valuation` percentile definition, turning points ranked like `pe_decompose`'s valuation cell), one-minute summary with recomputed 天数-vs-median and PE-TTM-vs-median lines (optional `--pe-file`), bull-then-bear stacked per-cycle charts, links back to both dated Markdown files
- `plugins/invest-flow/skills/monitor-nhnl-bottom/scripts/build_nhnl.py` - Elder NH-NL breadth state machine (capitulation/divergence/bull-confirm) calculator; `--preset` covers the ten registered indices and reads the shared pool, with offline files and `--online` as alternatives
- `plugins/invest-flow/skills/monitor-nhnl-bottom/scripts/render_nhnl_html.py` - concise chart-backed HTML dashboard from finished NH-NL reports + breadth CSVs (one page per report, links back to the Markdown)
- `plugins/invest-flow/skills/monitor-market-regime/scripts/build_regime.py` - read-only index market-regime synthesis across `monitor-index-cycle`, `monitor-nhnl-bottom`, and the shared 10-year index valuation cache (registry scope gate, 27-cell conflict matrix, price ladder, Markdown/JSON output)
- `plugins/invest-flow/skills/monitor-market-regime/scripts/render_regime_html.py` - self-contained, offline HTML dashboard for `monitor-market-regime` (status banner, scope badges, 3D reading cards, bull/bear shaded price chart with active decision lines, NH-NL breadth sub-chart, 10y valuation sub-chart, 27-cell conflict matrix highlighting the active cell, price ladder, takeaways, and links back to Markdown + sub-reports; `--report` replays the report's own data cutoffs from its `regime-inputs` marker; also writes a same-stem snapshot JSON with `conclusion.authored` and a `history` block of past cycles, median moves, and price/P/E/breadth series)
- `plugins/invest-flow/skills/monitor-market-regime/scripts/replay_regime.py` - weekly point-in-time historical replay script reproducing regime rule stats and independent event counts
- `plugins/invest-flow/skills/monitor-gpu-rental/scripts/gpu_rental.py` - GPU rental index fetch/cache (`fetch`, `add`, `show`) for Silicon Data and Ornn, plus every trend, ratio, and market-state rule
- `plugins/invest-flow/skills/monitor-gpu-rental/scripts/render_gpu_rental.py` - validates the agent-written notes JSON (40-character limit, sources, dates) and writes the Markdown report, plain-language HTML page, and snapshot JSON as one matched set
- `plugins/invest-flow/skills/monitor-ai-capex/assets/indicators.json` - the only place for the eight indicators' weights, risk rulers, freshness limits and sourcing rules
- `plugins/invest-flow/skills/monitor-ai-capex/scripts/ai_capex.py` - three-day gate (`due`), readings draft with automatic GPU rental and ANT share-price values (`draft`), validated append-only history (`record`), and all scoring, zone and change rules (`show`)
- `plugins/invest-flow/skills/monitor-ai-capex/scripts/render_ai_capex.py` - validates the agent-written notes JSON and writes the Markdown report, plain-language HTML page and snapshot JSON as one matched set; shares page style and note checks with `render_gpu_rental.py`
- `plugins/invest-flow/skills/monitor-gold/assets/indicators.json` - the only place for the seven gold indicators' weights, risk rulers, freshness limits, plausible ranges and sourcing parameters
- `plugins/invest-flow/skills/monitor-gold/scripts/gold.py` - weekly gate (`due`), scripted fetch of all seven indicators with per-source carry-over and an append-only history (`record`, `--trigger` for event runs, `--replace` for same-day corrections), and the scored summary (`show`); scoring and row checks come from `ai_capex.py`, percentiles from `index_valuation.py`
- `plugins/invest-flow/skills/monitor-gold/scripts/check_rulers.py` - weekly replay of the gold readers since 2011-07 that prints how the rulers spread the scores (distribution check, not a backtest; `--indicators` tries other rulers)
- `plugins/invest-flow/skills/monitor-gold/scripts/render_gold.py` - validates the agent-written notes JSON and writes the Markdown report, plain-language HTML page and snapshot JSON as one matched set; stop-loss, position and options advice is written to the Markdown only and refused elsewhere; shares page parts with `render_ai_capex.py` and `render_gpu_rental.py`
- `plugins/invest-flow/skills/chain-alpha-position-plan/scripts/generate_report.py` - Chain Alpha entry-plan report generator
- `plugins/invest-flow/skills/output-report-index/scripts/generate_index.py` - output report index generator
- `plugins/invest-flow/skills/output-report-index/scripts/serve_reports.py` - UTF-8 local report static server
- `web/backend/app.py` - local report-list/raw Markdown API and built frontend host
- `web/run.sh` - dependency check, stale frontend build, and localhost uvicorn launcher

## Build/Test Commands

This project uses lightweight `unittest` coverage for packaged helper scripts. Broader validation is still done through direct script execution and real analysis tasks.

```bash
# Activate virtual environment
source .venv/bin/activate

# Check orchestrator CLI
python plugins/invest-flow/skills/research-stock/scripts/orchestrator.py --help

# Check market data router CLI
python plugins/invest-flow/skills/market-data-router/scripts/fetch_market_data.py --help

# Run helper script tests
python -m unittest \
  plugins/invest-flow/tests/test_package_contracts.py \
  plugins/invest-flow/tests/test_install_script.py \
  plugins/invest-flow/skills/research-stock/scripts/tests/test_investflow_pipeline.py \
  plugins/invest-flow/skills/monitor-us-market/scripts/tests/test_create_report.py \
  plugins/invest-flow/skills/market-data-router/scripts/tests/test_daily_bars.py \
  plugins/invest-flow/skills/market-data-router/scripts/tests/test_index_closes.py \
  plugins/invest-flow/skills/market-data-router/scripts/tests/test_index_valuation.py \
  plugins/invest-flow/skills/market-data-router/scripts/tests/test_refresh_index_data.py \
  plugins/invest-flow/skills/market-data-router/scripts/tests/test_report_wording.py \
  plugins/invest-flow/skills/monitor-index-valuation/scripts/tests/test_generate_report.py \
  plugins/invest-flow/skills/monitor-index-cycle/scripts/tests/test_calculate_cycles.py \
  plugins/invest-flow/skills/monitor-index-cycle/scripts/tests/test_valuation_alignment.py \
  plugins/invest-flow/skills/monitor-index-cycle/scripts/tests/test_pe_decompose.py \
  plugins/invest-flow/skills/monitor-index-cycle/scripts/tests/test_render_cycle_html.py \
  plugins/invest-flow/skills/monitor-nhnl-bottom/scripts/tests/test_build_nhnl.py \
  plugins/invest-flow/skills/monitor-nhnl-bottom/scripts/tests/test_render_nhnl_html.py \
  plugins/invest-flow/skills/monitor-market-regime/scripts/tests/test_build_regime.py \
  plugins/invest-flow/skills/monitor-market-regime/scripts/tests/test_render_regime_html.py \
  plugins/invest-flow/skills/monitor-market-regime/scripts/tests/test_replay_regime.py \
  plugins/invest-flow/skills/monitor-gpu-rental/scripts/tests/test_gpu_rental.py \
  plugins/invest-flow/skills/monitor-ai-capex/scripts/tests/test_ai_capex.py \
  plugins/invest-flow/skills/monitor-gold/scripts/tests/test_gold.py \
  plugins/invest-flow/skills/chain-alpha-position-plan/scripts/tests/test_generate_report.py \
  plugins/invest-flow/skills/output-report-index/scripts/tests/test_generate_index.py \
  plugins/invest-flow/skills/output-report-index/scripts/tests/test_serve_reports.py

# Generate a multi-agent prompt plan
python plugins/invest-flow/skills/research-stock/scripts/orchestrator.py TSLA --company "Tesla"

# Generate an earnings report analysis skeleton
python plugins/invest-flow/skills/research-earnings/scripts/generate_report.py --ticker NVDA --company "NVIDIA" --period "FY2026 Q1"

# Refresh all data of the registered indices: closes, constituent daily bars, valuations
python plugins/invest-flow/skills/market-data-router/scripts/refresh_index_data.py --all
python plugins/invest-flow/skills/market-data-router/scripts/refresh_index_data.py --code SOX --code NDX

# Refresh the shared index valuation cache (StockCheck weekly P/E + P/B) and check percentiles
python plugins/invest-flow/skills/market-data-router/scripts/index_valuation.py fetch --code SOX --code NDX --code SPX
python plugins/invest-flow/skills/market-data-router/scripts/index_valuation.py show --code SOX --metric pe,pb

# Generate an index valuation price-sensitivity report from the shared cache (10y default window; optional --index-close adds point-level column)
python plugins/invest-flow/skills/monitor-index-valuation/scripts/generate_report.py --index 费城半导体 --code SOX --series-file output/cache/market-data/index-valuation/SOX-pe.csv --index-close 10194.41

# Anchor-mode fallback when no series is available
python plugins/invest-flow/skills/monitor-index-valuation/scripts/generate_report.py --index 科创50 --code 000688 --base 232.5 --anchors "36.31:0,83.91:50,159.29:80,232.51:98.07,263.72:100" --current-percentile 98.07

# Detect bull/bear cycles from an index EOD close CSV
python plugins/invest-flow/skills/monitor-index-cycle/scripts/calculate_cycles.py --prices-file prices.csv --seed-kind auto --format markdown

# Split cycles into valuation vs implied-earnings change from a same-source P/E series
python plugins/invest-flow/skills/monitor-index-cycle/scripts/pe_decompose.py --prices-file prices.csv --pe-file pe.csv

# Render the combined bull/bear HTML page for one index (either dated report; the sibling is found automatically)
python plugins/invest-flow/skills/monitor-index-cycle/scripts/render_cycle_html.py --report output/monitor/monitor-index-cycle-bull-SOX-2026-12-22.md --prices-file prices.csv --pe-file pe.csv

# Refresh the shared constituent daily-bar pool (each security once), or check its coverage offline
python plugins/invest-flow/skills/market-data-router/scripts/daily_bars.py fetch --all
python plugins/invest-flow/skills/market-data-router/scripts/daily_bars.py show --code SOX

# Refresh the shared index closes, or check their coverage and source offline
python plugins/invest-flow/skills/market-data-router/scripts/index_closes.py fetch --all
python plugins/invest-flow/skills/market-data-router/scripts/index_closes.py show --all

# Read the NH-NL breadth state machine for the SOX universe from the pool and the index close cache
python plugins/invest-flow/skills/monitor-nhnl-bottom/scripts/build_nhnl.py --preset sox --format markdown

# Check finished reports for advice, market views or probability estimates (renderers already run this)
python plugins/invest-flow/skills/market-data-router/scripts/report_wording.py output/monitor/*-2026-12-25.md

# Render the NH-NL HTML dashboard from finished reports and cached breadth CSVs
python plugins/invest-flow/skills/monitor-nhnl-bottom/scripts/render_nhnl_html.py --report output/monitor/monitor-nhnl-bottom-SOX-2026-12-21.md --breadth output/cache/market-data/nhnl/nhnl_daily_SOX.csv

# Synthesize a read-only index market-regime report (Markdown/JSON) and render its offline HTML dashboard
python plugins/invest-flow/skills/monitor-market-regime/scripts/build_regime.py --code SOX --compare NDX --format markdown --write
python plugins/invest-flow/skills/monitor-market-regime/scripts/render_regime_html.py --report output/monitor/monitor-market-regime-SOX-2026-12-22.md

# Run the weekly point-in-time historical replay for SOX and NDX
python plugins/invest-flow/skills/monitor-market-regime/scripts/replay_regime.py --code SOX --code NDX --start 2012-01-01 --as-of 2026-12-18

# Refresh the GPU rental indices, then build the weekly report from agent-written notes
python plugins/invest-flow/skills/monitor-gpu-rental/scripts/gpu_rental.py fetch
python plugins/invest-flow/skills/monitor-gpu-rental/scripts/render_gpu_rental.py --notes output/cache/market-data/gpu-rental/notes-2026-12-23.json

# Update the AI capex risk monitor: gate, draft, record, then build the report from agent-written notes
python plugins/invest-flow/skills/monitor-ai-capex/scripts/ai_capex.py due
python plugins/invest-flow/skills/monitor-ai-capex/scripts/ai_capex.py draft
python plugins/invest-flow/skills/monitor-ai-capex/scripts/ai_capex.py record
python plugins/invest-flow/skills/monitor-ai-capex/scripts/render_ai_capex.py --notes output/cache/market-data/ai-capex/notes-2026-12-24.json

# Update the gold risk monitor: gate, refresh S&P 500 closes, fetch and record, then build the report from agent-written notes
python plugins/invest-flow/skills/monitor-gold/scripts/gold.py due
python plugins/invest-flow/skills/market-data-router/scripts/index_closes.py fetch --code SPX
python plugins/invest-flow/skills/monitor-gold/scripts/gold.py record
python plugins/invest-flow/skills/monitor-gold/scripts/render_gold.py --notes output/cache/market-data/gold/notes-2026-12-25.json

# Check how the gold rulers spread historical scores (network, about 20 seconds)
python plugins/invest-flow/skills/monitor-gold/scripts/check_rulers.py

# Generate a Chain Alpha entry-plan report
python plugins/invest-flow/skills/chain-alpha-position-plan/scripts/generate_report.py NVDA --company "NVIDIA" --company-type 成长 --pe-file pe_5y.csv --current-price 181.40 --max-loss-streak 0 --ref-pe 35.4 --grade 通过 --drawdown-budget 2

# Generate or update the Markdown and HTML output report indexes
python plugins/invest-flow/skills/output-report-index/scripts/generate_index.py

# Serve output reports with UTF-8 Markdown/HTML headers
python plugins/invest-flow/skills/output-report-index/scripts/serve_reports.py --port 8000

# Preview or run the lightweight plugin installer/updater (Bash 3.2+, no .venv changes)
./install.sh --dry-run
./install.sh check
./install.sh update --yes

# Run the local FastAPI + React report reader
./web/run.sh

# Run the report reader API contract tests
python -m unittest web/backend/tests/test_app.py
```

## Skill Layout

Each packaged skill follows this structure:

```text
skill-name/
├── SKILL.md
├── scripts/
├── references/
└── assets/
```

Active packaged skills:

- `monitor-ai-infrastructure` - weekly AI infrastructure sector discovery and scoring, designed to run as a scheduled weekly tracking task; sectors scoring >=70 hand off to chain-alpha (`chain-alpha-industry-analysis` or `chain-alpha`)
- `research-profile` - company primer covering overview, core business, technology barriers, industry-chain position, AI relevance, competitors, and industry position
- `chain-alpha-position-plan` - chain-alpha step 4 (after verification) and standalone entry-planning tool: company-type gate (growth/cash-cow/toll-station analyzable; cyclical/pulse/distressed excluded), PE-vs-PS ruler selection via four PE-distortion conditions plus an alert-line prominent warning (current TTM PE >100x or TTM PS >40x -> prominent warning, flow continues with all readouts at reduced confidence) and an insufficient-history prominent warning (<5y span), 5-year TTM PE/PS percentile band vs the company's own history (current percentile + 10/20/25/50/60/75/80/90/95 key percentiles), potential risk taken as the worse of two drawdowns (reversion to the 50th percentile vs reversion to the bear-low reference-point multiple, default 2026-03-31; current below reference is prominently flagged) under a static TTM denominator, a growth-digestion signal check against a growth-model fair TTM PE (exit multiple x (1+g)^(N+1) / (1+r)^N, default r=10% and 15x exit; digestion time = ln(current/fair)/ln(1+r) capped by the growth duration; verdicts fair-or-cheap / digestible <=1y / partial 1-2y / overpriced, fed by verification's numeric growth handoff of g with evidence tier, duration N, and revenue growth), a mandatory industry-and-company context note in the conclusion (high percentile in a booming industry/company is not a sell signal, low percentile under industry-level fear is not a buy signal; qualitative only, never alters computed results), and chain-alpha's single entry outlet: entry decision, position cap, entry range, staged buying plan, and blocking/reopen conditions. Position cap = drawdown budget (max account-level drawdown one name may inflict) / potential risk, tabulated across a fixed budget ladder (2/5/10/20/30/50/70%; --drawdown-budget picks the highlighted primary rung, default 2%), with stacking structural discounts (gold-pool full / pass x0.5 / pending & reject no position, elastic x0.5, short-history x0.5) plus two signal-layer factors (always <=1, only tighten or unlock, never amplify): a triggered alert line zeroes new entries unless released to x0.5 (--alert-release, validated and rejected unless --alert-release-evidence names tier-1 forward evidence — guidance + orders/capacity lock or delivery-tracking L4 lit — and a forward multiple --forward-pe/--forward-ps is proven back inside the line), and a 透支 digestion verdict (--digestion) adds x0.5; delivery-tracking's engine C reuses its percentile band
- `chain-alpha-industry-analysis` - chain-alpha step 1: industry definition with a plain-language explainer (what it is, what it replaces, why now), growth hard gate (industry/key-link revenue growth >20%, clear driver, >=6 month duration) plus per-driver analysis of why growth stays high, a four-stage industry-cycle timeline (tech validation -> early commercialization -> volume ramp -> mass adoption) with a current-stage marker, full industry-chain panorama list, plus supply-demand mismatch link discovery with hard evidence gates, a profit-growth gate (preferred >=30%, minimum 20%), 30-point mismatch scoring including a reverse-scored pricing-in dimension, and a supply-response clock that reads expansion evidence both ways
- `chain-alpha-company-discovery` - chain-alpha step 2: sub-link breakdown, global landscape including mainland China and JP/KR/TW/EU, CR3/margin/revenue-share/profit-growth hard gates, 30-point candidate scoring
- `chain-alpha-company-verification` - chain-alpha step 3: dual-track revenue-share gate plus profit-growth hard gate and 100-point four-tier grading (gold pool/pass/pending/reject) for global main-board candidates; grading only — no position sizing, pass-and-above names hand off (grade + elastic flag) to `chain-alpha-position-plan` step 4
- `chain-alpha` - chain-alpha orchestration: main agent runs the four canonical steps serially (`chain-alpha-industry-analysis` -> `chain-alpha-company-discovery` -> `chain-alpha-company-verification` -> `chain-alpha-position-plan`) with in-step subagent fan-out (parallel on Claude Code; parallel on Codex when explicitly requested and available; otherwise serial fallback), enforces funnel discipline (2-4 links, <=10 candidates per link, pass-and-above into step 4, 2-3 deep dives), and writes a Chinese summary report
- `monitor-chain-alpha-delivery` - chain-alpha follow-on: forward-looking revenue/profit-delivery tracking for 待验证 candidates via a 5-gate validation ladder (order->capacity->ramp->revenue->profit) with per-gate delivery windows and timeout downgrades, growth/attribution/dynamic-valuation (PE&PS dual-track) engines, structure sentinels (competitor capacity, second-sourcing, customer in-housing, demand-side capex), and symmetric grade up/down that feeds grades back into chain-alpha and re-triggers step-4 (chain-alpha-position-plan) position sizing on upgrades
- `research-fundamentals` - stock fundamental and technical analysis
- `research-earnings` - institutional earnings report, guidance, call, and expectation-gap analysis
- `research-institutional` - whale accumulation/distribution analysis
- `monitor-index-valuation` - index valuation price-sensitivity table: ±price move -> TTM P/E (整体法 aggregate caliber preferred) -> 10-year percentile column (unified with monitor-index-cycle) read from the shared index valuation cache, optional `--index-close` benchmark price/point-level column, single-caliber consistency guardrails, and asset-appropriate second ruler (P/B for heavy-asset cyclicals; Forward P/E or P/S preferred for tech/semiconductors with P/B caveat); Nasdaq is always NDX
- `monitor-index-cycle` - primary price-level bull/bear cycle tracker from EOD closes using close-to-close 20% reversal thresholds plus a failed-rally voiding rule (a 20% rebound that undercuts its starting trough within 180 days without beating the prior bear's starting peak is folded back into that bear; bears are never voided; validated 26/26 against a Wind SOX.GI reference table), rally-pending-bull (`反弹（牛市待确认）`) status with void line / bull-confirm line / observe date and raw counts of how earlier 20% rallies ended (no odds; never prematurely labeled as a bull market before confirmation), P/E-vs-implied-earnings decomposition (估值杀/盈利杀) with a descriptive valuation-reset cell, turning-point P/E, evidence-backed causes, explicit data cutoffs, and current-cycle handling; each dated run outputs bull/bear Markdown plus one combined chart-backed HTML page linking back to both Markdown reports
- `monitor-nhnl-bottom` - Elder-style NH-NL breadth state machine (Sell & Sell Short ch.10; auxiliary breadth read alongside `monitor-index-cycle`) over an index/sector universe: 252-day new-high/new-low counts, universe-size-rescaled capitulation (-0.571) / floor (-0.857) / breadth bull-confirmation (+0.357) ratio thresholds, S1-S4 major-bottom checklist (capitulation spike -> zero recross -> valid bullish divergence -> low-volume retest), breadth-qualified P0-P6+PX state classification with two-sided triggers, plus index-level Impulse/value-zone/false-breakout reads; ships presets with dated constituent lists for all ten registered indices (SOX, NDX, SPX, DJI, 000688, 399006, 000300, HSTECH, HSI, N225) plus offline price-file mode; every run also renders a concise chart-backed HTML dashboard (state badge, KPI tiles, price + breadth-ratio charts with thresholds, trigger cards) that links back to the full Markdown report
- `monitor-market-regime` - read-only index market-regime synthesis (indices only; rejects ETFs, stocks, unregistered codes, and <20-constituent baskets via `assets/index-registry.json`) layering over `monitor-index-cycle` (primary bull/bear state), `monitor-nhnl-bottom` (auxiliary turning-point prompts parsed via `render_nhnl_html.parse_report`), and the shared 10-year index valuation cache (display only); defines the 27-cell conflict matrix with two-week confirmation, P1 immediate exception, P5 freshness filter, pending P1 reappearance check, in-progress week handling, price-level ladder, no scoring, no operating advice (state, dividing lines and historical counts only), weekly point-in-time replay script (`scripts/replay_regime.py`), and an offline self-contained HTML dashboard (`scripts/render_regime_html.py`) linking back to the Markdown report and existing sub-reports
- `monitor-gpu-rental` - weekly GPU rental price (算力) monitor for H100 / H200 / B200 / B300: Silicon Data as the main index cross-checked against Ornn OCPI (7-day means), a `信号打架` state that blocks one-sided calls when the two indices move in opposite directions on 2+ GPUs, leading signals, script-computed readings with four-week changes and the rule that would relabel them (no market view or target range), sourced third-party forecasts, and a concise HTML page for non-expert readers
- `monitor-ai-capex` - AI capital-expenditure risk monitor every three days: eight indicators in three pillars (融资端 / 算力需求 / 回报端) scored 0-100 on fixed rulers and averaged by weight into one coefficient (zones at 30 / 50 / 70), compared with the previous run, with a zone-crossing alert, a hint when the score sits on a zone line, and a concise HTML page; the two GPU indicators come from the `monitor-gpu-rental` cache
- `monitor-gold` - weekly gold risk monitor: seven script-fetched indicators in five dimensions (利率侵蚀 / 多头拥挤 / 白银投机 / 期货溢价 / 相对估值) scored 0-100 on fixed rulers and averaged by weight into one risk score (zones at 30 / 60 / 80), compared with the previous run; event runs (FOMC, CPI, geopolitics) record their trigger without shifting the weekly schedule; three sourced but unscored pricing anchors; a concise HTML page and snapshot, with stop-loss, position and options advice in the Markdown only
- `research-reflexivity` - Soros-style reflexivity analysis with quick (5-minute stage check) and deep (full-cycle) modes
- `research-reportify` - fixed-template structured stock research report with a buy-side-grade decision layer (3-scenario valuation, falsifiable thesis, catalysts, tracking dashboard)
- `monitor-us-market` - Chinese daily US market close scan with a conclusion-first summary card, hard length budget (<=300 lines), dynamic sector/theme ranking from same-day moves, threshold-based watchlist reporting, and a required new-dynamics radar for emerging themes outside the fixed pool
- `research-stock` - orchestration across multiple analysis skills
- `output-report-index` - explicit Markdown and HTML report index generator for `output/index.md` and `output/index.html`
- `market-data-router` - routed market data fetch and fallback logic, one-command refresh of all index monitor data (`refresh_index_data.py`), plus the shared index valuation series cache (`output/cache/market-data/index-valuation/`) and percentile definition used by the index skills

## Orchestrator Notes

`research-stock` is implemented by the packaged orchestrator script, not by separate legacy agent-definition files. The current orchestrator:

- resolves the repo root dynamically
- generates five skill prompts for the basic stock-analysis workflow: profile, fundamentals, institutional, reflexivity (deep mode), and Reportify
- writes a prompt plan Markdown file and orchestration JSON
- does not execute child skills or launch another agent process
- supports summary composition from already completed handoff data

Recommended live usage is to say `使用 invest-flow:research-stock 分析 MRVL` in Codex or Claude Code. The agent then executes the child skill prompts in the current session and writes the final Chinese report.

## Output Conventions

- Chain Alpha 系列（`chain-alpha-*` 与 `chain-alpha`）：
  - `output/chain-alpha/chain-alpha-{主题}-{YYYY-MM-DD}.md`
  - `output/chain-alpha/chain-alpha-industry-analysis-{主题}-{YYYY-MM-DD}.md`
  - `output/chain-alpha/chain-alpha-company-discovery-{环节}-{YYYY-MM-DD}.md`
  - `output/chain-alpha/chain-alpha-company-verification-{TICKER或环节}-{YYYY-MM-DD}.md`
  - `output/chain-alpha/chain-alpha-position-plan-{TICKER}-{YYYY-MM-DD}.md`
- Research 类（单股研究流程与其子任务）：
  - `output/research/research-stock-{TICKER}-{date}.md`
  - `output/research/research-profile-{TICKER}-{YYYY-MM-DD}.md`
  - `output/research/research-fundamentals-{ticker}-{company-name}-{date}.md`
  - `output/research/research-earnings-{TICKER}-{period}-{YYYY-MM-DD}.md`
  - `output/research/research-institutional-机构操作分析-{YYYYMMDD}-{TICKER}.md`
  - `output/research/research-reflexivity-quick-{ticker}-{date}.md`
  - `output/research/research-reflexivity-deep-{ticker}-{date}.md`
  - `output/research/research-reportify-{TICKER}-{YYYY-MM-DD}.md`
- Monitor 类：
  - `output/monitor/monitor-chain-alpha-delivery-{TICKER}-{YYYY-MM-DD}.md`
  - `output/monitor/monitor-ai-infrastructure-{YYYY-MM-DD}.md`
  - `output/monitor/monitor-index-valuation-{CODE}-{YYYY-MM-DD}.md`
  - `output/monitor/monitor-index-cycle-bull-{CODE}-{YYYY-MM-DD}.md`
  - `output/monitor/monitor-index-cycle-bear-{CODE}-{YYYY-MM-DD}.md`
  - `output/monitor/monitor-index-cycle-{CODE}-{YYYY-MM-DD}.html`（HTML 速览页，牛熊合一、与当日 md 配对，含全历史牛熊总图与滚动 10 年 P/E 分位图）
  - `output/monitor/monitor-nhnl-bottom-{CODE}-{YYYY-MM-DD}.md`
  - `output/monitor/monitor-nhnl-bottom-{CODE}-{YYYY-MM-DD}.html`（HTML 速览页，一份报告一页，链接回 md）
  - `output/monitor/monitor-market-regime-{CODE}-{YYYY-MM-DD}.md`（只读周期判断汇总；仅适用于已登记指数）
  - `output/monitor/monitor-market-regime-{CODE}-{YYYY-MM-DD}.html`（HTML 速览页，单文件自包含、离线可开，链接回 md 与子报告）
  - `output/monitor/monitor-market-regime-{CODE}-{YYYY-MM-DD}.json`（快照 JSON，与 HTML 同名成对，供网站发布脚本读取）
  - `output/monitor/monitor-gpu-rental-{YYYY-MM-DD}.md`、`.html`、`.json`（算力监控三件套，同名成组）
  - `output/monitor/monitor-ai-capex-{YYYY-MM-DD}.md`、`.html`、`.json`（资本开支监控三件套，同名成组）
  - `output/monitor/monitor-gold-{YYYY-MM-DD}.md`、`.html`、`.json`（黄金监控三件套，同名成组；操作建议只在 `.md`）。旧的 `monitor-gold-{analysis-type}-{date}.md` 不改名，索引继续识别
  - `output/monitor/monitor-us-market-{YYYY-MM-DD}.md`
- Report index: `output/index.md` and `output/index.html`
- Market data cache: `output/cache/market-data/`

Open the primary local report reader with `./web/run.sh`, then visit `http://127.0.0.1:8000/`. The generated `output/index.html` remains available as a legacy fallback through `python plugins/invest-flow/skills/output-report-index/scripts/serve_reports.py --port 8000`.

If an output file already exists, scripts should append numbered suffixes like `(1)` and `(2)` instead of overwriting.

## Code Style

### Python

- Standard library imports first, then third-party imports
- `snake_case` for functions and variables
- `PascalCase` for classes
- `UPPER_SNAKE_CASE` for constants
- Prefer explicit `try/except` with meaningful error messages
- Prefer f-strings for formatting
- Use 4-space indentation

### Skill Authoring

- `SKILL.md` must include YAML frontmatter with `name` and `description`
- Keep detailed methodology in `references/` instead of bloating `SKILL.md`
- Keep helper code in `scripts/`
- Keep templates and assets in `assets/`

## Data Sources

Primary sources used by the packaged skills:

- Yahoo Finance (`yfinance`)
- CFTC COT data (public reporting API) and US Treasury daily real and nominal yield curves, via `monitor-gold/scripts/gold.py`
- Web search for current market/news context
- Silicon Data and Ornn public GPU rental indices, via `monitor-gpu-rental/scripts/gpu_rental.py`
- China Securities Index Co. (000688, 000300), CNINDEX (399006) and Eastmoney (HSTECH) index closes, via `market-data-router/scripts/index_closes.py`
- StockCheck index pages (weekly index-level TTM P/E and P/B for SOX, NDX, SPX, DJI, 000688, 399006, 000300, HSTECH, HSI) and Nikkei Indexes official archives (daily market-cap-weighted PER and PBR for N225), via `market-data-router/scripts/index_valuation.py`

Index caliber conventions:

- Nasdaq is always the Nasdaq-100 (NDX) across monitor-index-cycle, monitor-nhnl-bottom and monitor-index-valuation; the Nasdaq Composite has no usable index-level valuation series.
- Public index and GPU reports state facts only: current state, rule-based dividing lines (with the note 不是买卖点) and historical counts. No operating advice, market view, target range or probability estimate; `report_wording.py` enforces this.
- Index valuation percentiles come only from the shared cache and `index_valuation.windowed_percentile`; do not compute a separate percentile inside a report.

Reference cache:

- `output/cache/market-data/` (index caches move to `INVESTFLOW_CACHE_DIR` when it is set)
- `output/cache/market-data/refresh-index-data.log` - details of each `refresh_index_data.py` run
- `output/cache/market-data/daily-bars/` - constituent daily bars (`{SYMBOL}.csv`, `_status.json`)
- `output/cache/market-data/index-cycle/` - fixed cycle cache (`{CODE}-close.csv`, `{CODE}-cycles.json`, `_status.json` with the source of each close file)
- `output/cache/market-data/nhnl/` - fixed NH-NL breadth cache (`nhnl_daily_{CODE}.csv`)
- `output/cache/market-data/gpu-rental/` - GPU rental index readings (`series.csv`, grows with each fetch) and weekly notes
- `output/cache/market-data/ai-capex/` - AI capex indicator history (`readings.json`, append-only) plus the drafts and notes of each run
- `output/cache/market-data/gold/` - gold indicator history (`readings.json`, append-only) and the notes of each run; moves with `INVESTFLOW_CACHE_DIR`
- `output/cache/market-data/index-valuation/` - shared index valuation series (`{CODE}-pe.csv`, `{CODE}-pb.csv`, `{CODE}.meta.json`)

## Dependencies

Install Python dependencies with:

```bash
source .venv/bin/activate
pip install yfinance pandas requests pyyaml
```

The local report reader installs its backend requirements from `web/backend/requirements.txt` and its locked frontend packages from `web/frontend/package-lock.json` when `./web/run.sh` runs.

## Maintenance Guidance

- When updating investment workflows, edit the packaged plugin content directly under `plugins/invest-flow/`.
- Keep `README.md` and this file aligned with the actual on-disk structure.
- If plugin packaging changes, update all four metadata files together and keep versions in sync: `plugins/invest-flow/.codex-plugin/plugin.json`, `plugins/invest-flow/.claude-plugin/plugin.json`, `.agents/plugins/marketplace.json`, and `.claude-plugin/marketplace.json`.
- Keep skill wording platform-neutral (say "agent 会话" or mention both Codex and Claude Code) so the same SKILL.md works on both platforms.
