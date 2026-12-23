#!/usr/bin/env bash
# InvestFlow lightweight plugin installer & updater (Bash 3.2+ compatible).
# Manages native marketplace plugins for Claude Code and Codex, and delegates
# other agents to `npx skills@latest` (skills.sh). Never touches Python .venv or .env.

set -euo pipefail

REPO_SLUG="${INVESTFLOW_REPO:-cryptowizard0/ai-investment-advisor}"
MARKETPLACE_NAME="investflow"
LEGACY_MARKETPLACE_NAME="investflow-local"
PLUGIN_NAME="invest-flow"
PLUGIN_ID="${PLUGIN_NAME}@${MARKETPLACE_NAME}"
LEGACY_PLUGIN_ID="${PLUGIN_NAME}@${LEGACY_MARKETPLACE_NAME}"
REMOTE_MANIFEST_URL="${INVESTFLOW_REMOTE_MANIFEST_URL:-https://raw.githubusercontent.com/${REPO_SLUG}/main/plugins/invest-flow/.claude-plugin/plugin.json}"

CLAUDE_CONFIG_DIR="${CLAUDE_CONFIG_DIR:-${HOME}/.claude}"
CODEX_HOME="${CODEX_HOME:-${HOME}/.codex}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

ACTION="install"
ACTION_EXPLICIT=0
TARGET="auto"
SCOPE="local"
SCOPE_EXPLICIT=0
AGENT_NAME=""
MIGRATE=0
DRY_RUN=0
ASSUME_YES=0

RUN_MODE="standalone"
LOCAL_REPO_VERSION=""

STATUS_CLAUDE=""
DETAIL_CLAUDE=""
STATUS_CODEX=""
DETAIL_CODEX=""
STATUS_OTHER=""
DETAIL_OTHER=""
RECORDED_TARGETS=""

usage() {
  cat <<EOF
Usage: ./install.sh [install|update|check|uninstall] [OPTIONS]

Lightweight InvestFlow plugin installer & updater (no Python .venv or .env changes).
Omitting the subcommand defaults to 'install'.

Subcommands:
  install                 Register GitHub marketplace (${REPO_SLUG}) and install ${PLUGIN_ID}
  update                  Refresh marketplace and update ${PLUGIN_ID}
  check                   Compare installed version with remote latest (offline-safe)
  uninstall               Uninstall ${PLUGIN_ID} from the selected target/scope

Options:
  --target <target>       Target client: auto|claude|codex|other|all (default: auto)
  --scope <scope>         Claude Code install scope: local|project|user (default: local)
  --agent <name>          Agent name forwarded to 'npx skills@latest add ... -a <name>' (--target other)
  --migrate               Migrate local marketplace or legacy '${LEGACY_MARKETPLACE_NAME}' to GitHub remote source
  --dry-run               Print commands without making any changes
  --yes, -y               Non-interactive mode (safe for AI agents; never blocks on stdin)
  --install               Alias for subcommand 'install'
  --update                Alias for subcommand 'update'
  --check                 Alias for subcommand 'check'
  --uninstall             Alias for subcommand 'uninstall'
  -h, --help              Show this help message

Exit codes:
  0  Completed (OVERALL is OK, UPDATED, SKIPPED, or MANUAL_ACTION)
  1  One or more targets failed or invalid arguments (OVERALL is FAILED)

Examples:
  ./install.sh
  ./install.sh --dry-run
  ./install.sh --target claude --scope user --migrate
  ./install.sh update --yes
  ./install.sh check
  ./install.sh --target other --agent cursor
  ./install.sh uninstall --target claude --scope local
EOF
}

log_info() {
  printf '[info] %s\n' "$*"
}

log_warn() {
  printf '[warn] %s\n' "$*" >&2
}

log_err() {
  printf '[error] %s\n' "$*" >&2
}

print_network_troubleshooting() {
  log_err "Remote GitHub operation failed. Troubleshooting tips:"
  log_err "  1. Check network access to https://github.com/${REPO_SLUG}"
  log_err "  2. If behind a proxy, verify HTTPS_PROXY / HTTP_PROXY / ALL_PROXY"
  log_err "  3. If SSH auth fails on git clone, prefer HTTPS or verify your GitHub SSH key / git url.*.insteadOf config"
}

quote_cmd() {
  local out=""
  local arg=""
  for arg in "$@"; do
    if [[ -n "$out" ]]; then
      out="${out} "
    fi
    case "$arg" in
      *[[:space:]\"\'\\\$]*)
        out="${out}'$(printf '%s' "$arg" | sed "s/'/'\\\\''/g")'"
        ;;
      *)
        out="${out}${arg}"
        ;;
    esac
  done
  printf '%s' "$out"
}

run_cmd() {
  if [[ "$DRY_RUN" -eq 1 ]]; then
    printf '[dry-run] %s\n' "$(quote_cmd "$@")"
    return 0
  fi
  "$@"
}

record_status() {
  local target="$1"
  local status="$2"
  local detail="$3"

  case " ${RECORDED_TARGETS} " in
    *" ${target} "*) ;;
    *)
      if [[ -z "$RECORDED_TARGETS" ]]; then
        RECORDED_TARGETS="$target"
      else
        RECORDED_TARGETS="${RECORDED_TARGETS} ${target}"
      fi
      ;;
  esac

  case "$target" in
    claude)
      STATUS_CLAUDE="$status"
      DETAIL_CLAUDE="$detail"
      ;;
    codex)
      STATUS_CODEX="$status"
      DETAIL_CODEX="$detail"
      ;;
    other)
      STATUS_OTHER="$status"
      DETAIL_OTHER="$detail"
      ;;
  esac
}

set_action() {
  local new_action="$1"
  if [[ "$ACTION_EXPLICIT" -eq 1 && "$ACTION" != "$new_action" ]]; then
    log_err "Conflicting subcommands specified: '${ACTION}' and '${new_action}'"
    exit 1
  fi
  ACTION="$new_action"
  ACTION_EXPLICIT=1
}

parse_args() {
  while [[ $# -gt 0 ]]; do
    case "$1" in
      install|update|check|uninstall)
        set_action "$1"
        shift
        ;;
      --install)
        set_action "install"
        shift
        ;;
      --update)
        set_action "update"
        shift
        ;;
      --check)
        set_action "check"
        shift
        ;;
      --uninstall)
        set_action "uninstall"
        shift
        ;;
      --target)
        if [[ $# -lt 2 ]]; then
          log_err "--target requires a value (auto|claude|codex|other|all)"
          exit 1
        fi
        TARGET="$2"
        shift 2
        ;;
      --target=*)
        TARGET="${1#*=}"
        shift
        ;;
      --scope)
        if [[ $# -lt 2 ]]; then
          log_err "--scope requires a value (local|project|user)"
          exit 1
        fi
        SCOPE="$2"
        SCOPE_EXPLICIT=1
        shift 2
        ;;
      --scope=*)
        SCOPE="${1#*=}"
        SCOPE_EXPLICIT=1
        shift
        ;;
      --agent)
        if [[ $# -lt 2 ]]; then
          log_err "--agent requires a value"
          exit 1
        fi
        AGENT_NAME="$2"
        shift 2
        ;;
      --agent=*)
        AGENT_NAME="${1#*=}"
        shift
        ;;
      --migrate)
        MIGRATE=1
        shift
        ;;
      --dry-run)
        DRY_RUN=1
        shift
        ;;
      --yes|-y)
        ASSUME_YES=1
        shift
        ;;
      -h|--help)
        usage
        exit 0
        ;;
      *)
        log_err "Unknown argument: $1"
        usage >&2
        exit 1
        ;;
    esac
  done

  case "$TARGET" in
    auto|claude|codex|other|all) ;;
    copilot)
      log_warn "Copilot CLI native plugin commands are not verified by this installer; use '--target other --agent github-copilot' (skills.sh) or VS Code 'Chat: Install Plugin From Source'."
      record_status "other" "MANUAL_ACTION" "use --target other --agent github-copilot or VS Code native plugin install"
      print_summary
      exit 0
      ;;
    *)
      log_err "Invalid --target '${TARGET}'. Expected: auto|claude|codex|other|all"
      exit 1
      ;;
  esac

  case "$SCOPE" in
    local|project|user) ;;
    *)
      log_err "Invalid --scope '${SCOPE}'. Expected: local|project|user"
      exit 1
      ;;
  esac
}

# -----------------------------------------------------------------------------
# JSON helpers (no .venv dependency: prefer python3/jq, fall back to awk/sed)
# -----------------------------------------------------------------------------

json_get_version_file() {
  local file="$1"
  if [[ ! -f "$file" ]]; then
    return 0
  fi
  if command -v jq >/dev/null 2>&1; then
    jq -r '(.version // (.plugins[0].version // empty))' "$file" 2>/dev/null || true
    return 0
  fi
  if command -v python3 >/dev/null 2>&1; then
    python3 - "$file" <<'PY' 2>/dev/null || true
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        data = json.load(fh)
    val = data.get("version")
    if not val and isinstance(data.get("plugins"), list) and data["plugins"]:
        val = data["plugins"][0].get("version")
    if isinstance(val, str):
        print(val)
except Exception:
    pass
PY
    return 0
  fi
  sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$file" | head -n 1
}

json_get_name_file() {
  local file="$1"
  if [[ ! -f "$file" ]]; then
    return 0
  fi
  if command -v jq >/dev/null 2>&1; then
    jq -r '.name // empty' "$file" 2>/dev/null || true
    return 0
  fi
  if command -v python3 >/dev/null 2>&1; then
    python3 - "$file" <<'PY' 2>/dev/null || true
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as fh:
        data = json.load(fh)
    val = data.get("name")
    if isinstance(val, str):
        print(val)
except Exception:
    pass
PY
    return 0
  fi
  sed -n 's/.*"name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' "$file" | head -n 1
}

json_get_version_stdin() {
  local text="$1"
  if [[ -z "$text" ]]; then
    return 0
  fi
  if command -v jq >/dev/null 2>&1; then
    printf '%s' "$text" | jq -r '(.version // (.plugins[0].version // empty))' 2>/dev/null || true
    return 0
  fi
  if command -v python3 >/dev/null 2>&1; then
    printf '%s' "$text" | python3 -c '
import json, sys
try:
    data = json.load(sys.stdin)
    val = data.get("version")
    if not val and isinstance(data.get("plugins"), list) and data["plugins"]:
        val = data["plugins"][0].get("version")
    if isinstance(val, str):
        print(val)
except Exception:
    pass
' 2>/dev/null || true
    return 0
  fi
  printf '%s\n' "$text" | sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1
}

# -----------------------------------------------------------------------------
# Local repo manifest validation (in-repo vs standalone dual mode)
# -----------------------------------------------------------------------------

detect_and_validate_repo_mode() {
  local f1="${SCRIPT_DIR}/plugins/invest-flow/.claude-plugin/plugin.json"
  local f2="${SCRIPT_DIR}/plugins/invest-flow/.codex-plugin/plugin.json"
  local f3="${SCRIPT_DIR}/.claude-plugin/marketplace.json"
  local f4="${SCRIPT_DIR}/.agents/plugins/marketplace.json"
  local f5="${SCRIPT_DIR}/plugins/invest-flow/.cursor-plugin/plugin.json"
  local f6="${SCRIPT_DIR}/.cursor-plugin/marketplace.json"
  local f7="${SCRIPT_DIR}/plugins/invest-flow/plugin.json"
  local f8="${SCRIPT_DIR}/.github/plugin/marketplace.json"

  if [[ -f "$f1" && -f "$f2" && -f "$f3" && -f "$f4" ]]; then
    RUN_MODE="in-repo"
    local v1 v2 v3 v4 v5 v7 v8 m3 m4 m6 m8 manifest_count=4
    v1="$(json_get_version_file "$f1")"
    v2="$(json_get_version_file "$f2")"
    v3="$(json_get_version_file "$f3")"
    v4="$(json_get_version_file "$f4")"
    m3="$(json_get_name_file "$f3")"
    m4="$(json_get_name_file "$f4")"

    if [[ -z "$v1" || "$v1" != "$v2" || "$v1" != "$v3" || "$v1" != "$v4" ]]; then
      log_err "Local manifest version mismatch detected:"
      log_err "  .claude-plugin/plugin.json: ${v1:-<empty>}"
      log_err "  .codex-plugin/plugin.json:  ${v2:-<empty>}"
      log_err "  .claude-plugin/marketplace.json: ${v3:-<empty>}"
      log_err "  .agents/plugins/marketplace.json: ${v4:-<empty>}"
      exit 1
    fi
    if [[ "$m3" != "$MARKETPLACE_NAME" || "$m4" != "$MARKETPLACE_NAME" ]]; then
      log_err "Local marketplace name mismatch (expected '${MARKETPLACE_NAME}'): claude='${m3}', codex='${m4}'"
      exit 1
    fi

    if [[ -f "$f5" ]]; then
      v5="$(json_get_version_file "$f5")"
      manifest_count=$((manifest_count + 1))
      if [[ "$v5" != "$v1" ]]; then
        log_err "Local manifest version mismatch: plugins/invest-flow/.cursor-plugin/plugin.json=${v5:-<empty>} (expected ${v1})"
        exit 1
      fi
    fi
    if [[ -f "$f6" ]]; then
      m6="$(json_get_name_file "$f6")"
      manifest_count=$((manifest_count + 1))
      if [[ "$m6" != "$MARKETPLACE_NAME" ]]; then
        log_err "Local marketplace name mismatch: .cursor-plugin/marketplace.json='${m6}' (expected '${MARKETPLACE_NAME}')"
        exit 1
      fi
    fi
    if [[ -f "$f7" ]]; then
      v7="$(json_get_version_file "$f7")"
      manifest_count=$((manifest_count + 1))
      if [[ "$v7" != "$v1" ]]; then
        log_err "Local manifest version mismatch: plugins/invest-flow/plugin.json=${v7:-<empty>} (expected ${v1})"
        exit 1
      fi
    fi
    if [[ -f "$f8" ]]; then
      v8="$(json_get_version_file "$f8")"
      m8="$(json_get_name_file "$f8")"
      manifest_count=$((manifest_count + 1))
      if [[ "$v8" != "$v1" ]]; then
        log_err "Local manifest version mismatch: .github/plugin/marketplace.json=${v8:-<empty>} (expected ${v1})"
        exit 1
      fi
      if [[ "$m8" != "$MARKETPLACE_NAME" ]]; then
        log_err "Local marketplace name mismatch: .github/plugin/marketplace.json='${m8}' (expected '${MARKETPLACE_NAME}')"
        exit 1
      fi
    fi

    LOCAL_REPO_VERSION="$v1"
    log_info "Detected local repository (version ${LOCAL_REPO_VERSION}, ${manifest_count} manifests in sync)"
  else
    RUN_MODE="standalone"
    LOCAL_REPO_VERSION=""
    log_info "Running in standalone mode (outside cloned repo; skipping local manifest check)"
  fi
}

fetch_remote_version() {
  local body=""
  if command -v curl >/dev/null 2>&1; then
    body="$(curl -fsSL --connect-timeout 5 --max-time 10 "$REMOTE_MANIFEST_URL" 2>/dev/null || true)"
  fi
  if [[ -n "$body" ]]; then
    json_get_version_stdin "$body"
  fi
}

# -----------------------------------------------------------------------------
# Claude Code helpers
# -----------------------------------------------------------------------------

# Populates CLAUDE_MKT_NEW_SOURCE, CLAUDE_MKT_NEW_REPO, CLAUDE_MKT_NEW_LOC,
# CLAUDE_MKT_LEGACY_SOURCE, CLAUDE_MKT_LEGACY_LOC,
# CLAUDE_PLG_NEW_VER, CLAUDE_PLG_NEW_SCOPES,
# CLAUDE_PLG_LEGACY_VER, CLAUDE_PLG_LEGACY_SCOPES
claude_inspect_state() {
  CLAUDE_MKT_NEW_SOURCE="none"
  CLAUDE_MKT_NEW_REPO=""
  CLAUDE_MKT_NEW_LOC=""
  CLAUDE_MKT_LEGACY_SOURCE="none"
  CLAUDE_MKT_LEGACY_LOC=""
  CLAUDE_PLG_NEW_VER=""
  CLAUDE_PLG_NEW_SCOPES=""
  CLAUDE_PLG_NEW_SCOPE_VERS=""
  CLAUDE_PLG_LEGACY_VER=""
  CLAUDE_PLG_LEGACY_SCOPES=""

  local mkt_json=""
  local plg_json=""
  local known_file="${CLAUDE_CONFIG_DIR}/plugins/known_marketplaces.json"
  local installed_file="${CLAUDE_CONFIG_DIR}/plugins/installed_plugins.json"

  mkt_json="$(claude plugin marketplace list --json 2>/dev/null || true)"
  plg_json="$(claude plugin list --json 2>/dev/null || true)"

  local parsed=""
  if command -v python3 >/dev/null 2>&1; then
    parsed="$(MKT_JSON="$mkt_json" PLG_JSON="$plg_json" KNOWN_FILE="$known_file" INSTALLED_FILE="$installed_file" \
      MKT_NEW="$MARKETPLACE_NAME" MKT_OLD="$LEGACY_MARKETPLACE_NAME" \
      PLG_NEW="$PLUGIN_ID" PLG_OLD="$LEGACY_PLUGIN_ID" \
      python3 - <<'PY' 2>/dev/null || true
import json, os

def load_json_text(text):
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        return None

def load_json_file(path):
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None

mkt_new = os.environ["MKT_NEW"]
mkt_old = os.environ["MKT_OLD"]
plg_new = os.environ["PLG_NEW"]
plg_old = os.environ["PLG_OLD"]

res = {
    "CLAUDE_MKT_NEW_SOURCE": "none",
    "CLAUDE_MKT_NEW_REPO": "",
    "CLAUDE_MKT_NEW_LOC": "",
    "CLAUDE_MKT_LEGACY_SOURCE": "none",
    "CLAUDE_MKT_LEGACY_LOC": "",
    "CLAUDE_PLG_NEW_VER": "",
    "CLAUDE_PLG_NEW_SCOPES": "",
    "CLAUDE_PLG_NEW_SCOPE_VERS": "",
    "CLAUDE_PLG_LEGACY_VER": "",
    "CLAUDE_PLG_LEGACY_SCOPES": "",
}

mkt_data = load_json_text(os.environ.get("MKT_JSON"))
if isinstance(mkt_data, list):
    for item in mkt_data:
        if not isinstance(item, dict):
            continue
        name = item.get("name", "")
        src = item.get("source", "")
        if isinstance(src, dict):
            src_type = src.get("source", "other")
            repo = src.get("repo", "") or src.get("path", "") or src.get("url", "")
        else:
            src_type = str(src) if src else "other"
            repo = item.get("repo", "") or item.get("path", "") or item.get("url", "")
        loc = item.get("installLocation", "")
        if name == mkt_new:
            res["CLAUDE_MKT_NEW_SOURCE"] = src_type
            res["CLAUDE_MKT_NEW_REPO"] = str(repo)
            res["CLAUDE_MKT_NEW_LOC"] = str(loc)
        elif name == mkt_old:
            res["CLAUDE_MKT_LEGACY_SOURCE"] = src_type
            res["CLAUDE_MKT_LEGACY_LOC"] = str(loc)
else:
    known = load_json_file(os.environ.get("KNOWN_FILE"))
    if isinstance(known, dict):
        for name, prefix in ((mkt_new, "NEW"), (mkt_old, "LEGACY")):
            entry = known.get(name)
            if isinstance(entry, dict):
                src = entry.get("source", {})
                if isinstance(src, dict):
                    src_type = src.get("source", "other")
                    repo = src.get("repo", "") or src.get("path", "") or src.get("url", "")
                else:
                    src_type = str(src) if src else "other"
                    repo = ""
                res[f"CLAUDE_MKT_{prefix}_SOURCE"] = src_type
                if prefix == "NEW":
                    res["CLAUDE_MKT_NEW_REPO"] = str(repo)
                res[f"CLAUDE_MKT_{prefix}_LOC"] = str(entry.get("installLocation", ""))

plg_data = load_json_text(os.environ.get("PLG_JSON"))
if isinstance(plg_data, list):
    for pid, prefix in ((plg_new, "NEW"), (plg_old, "LEGACY")):
        scopes = []
        scope_vers = []
        ver = ""
        for item in plg_data:
            if isinstance(item, dict) and item.get("id") == pid:
                iver = str(item.get("version") or "")
                if not ver and iver:
                    ver = iver
                sc = item.get("scope")
                if sc:
                    sc_str = str(sc)
                    if sc_str not in scopes:
                        scopes.append(sc_str)
                    if iver:
                        scope_vers.append(f"{sc_str}:{iver}")
        res[f"CLAUDE_PLG_{prefix}_VER"] = ver
        res[f"CLAUDE_PLG_{prefix}_SCOPES"] = ",".join(scopes)
        if prefix == "NEW":
            res["CLAUDE_PLG_NEW_SCOPE_VERS"] = ",".join(scope_vers)
else:
    installed = load_json_file(os.environ.get("INSTALLED_FILE"))
    plugins = installed.get("plugins") if isinstance(installed, dict) else None
    if isinstance(plugins, dict):
        for pid, prefix in ((plg_new, "NEW"), (plg_old, "LEGACY")):
            entries = plugins.get(pid)
            if isinstance(entries, list) and entries:
                scopes = []
                scope_vers = []
                ver = ""
                for item in entries:
                    if isinstance(item, dict):
                        iver = str(item.get("version") or "")
                        if not ver and iver:
                            ver = iver
                        sc = item.get("scope")
                        if sc:
                            sc_str = str(sc)
                            if sc_str not in scopes:
                                scopes.append(sc_str)
                            if iver:
                                scope_vers.append(f"{sc_str}:{iver}")
                res[f"CLAUDE_PLG_{prefix}_VER"] = ver
                res[f"CLAUDE_PLG_{prefix}_SCOPES"] = ",".join(scopes)
                if prefix == "NEW":
                    res["CLAUDE_PLG_NEW_SCOPE_VERS"] = ",".join(scope_vers)

for k, v in res.items():
    print(f"{k}={v}")
PY
)"
  elif command -v jq >/dev/null 2>&1; then
    if [[ -n "$mkt_json" ]]; then
      CLAUDE_MKT_NEW_SOURCE="$(printf '%s' "$mkt_json" | jq -r --arg n "$MARKETPLACE_NAME" 'map(select(.name == $n)) | .[0].source // "none"' 2>/dev/null || printf 'none')"
      CLAUDE_MKT_NEW_REPO="$(printf '%s' "$mkt_json" | jq -r --arg n "$MARKETPLACE_NAME" 'map(select(.name == $n)) | .[0] | (.repo // .path // .url // "")' 2>/dev/null || true)"
      CLAUDE_MKT_NEW_LOC="$(printf '%s' "$mkt_json" | jq -r --arg n "$MARKETPLACE_NAME" 'map(select(.name == $n)) | .[0].installLocation // ""' 2>/dev/null || true)"
      CLAUDE_MKT_LEGACY_SOURCE="$(printf '%s' "$mkt_json" | jq -r --arg n "$LEGACY_MARKETPLACE_NAME" 'map(select(.name == $n)) | .[0].source // "none"' 2>/dev/null || printf 'none')"
      CLAUDE_MKT_LEGACY_LOC="$(printf '%s' "$mkt_json" | jq -r --arg n "$LEGACY_MARKETPLACE_NAME" 'map(select(.name == $n)) | .[0].installLocation // ""' 2>/dev/null || true)"
    elif [[ -f "$known_file" ]]; then
      CLAUDE_MKT_NEW_SOURCE="$(jq -r --arg n "$MARKETPLACE_NAME" '.[$n].source.source // "none"' "$known_file" 2>/dev/null || printf 'none')"
      CLAUDE_MKT_NEW_REPO="$(jq -r --arg n "$MARKETPLACE_NAME" '.[$n].source | (.repo // .path // .url // "")' "$known_file" 2>/dev/null || true)"
      CLAUDE_MKT_NEW_LOC="$(jq -r --arg n "$MARKETPLACE_NAME" '.[$n].installLocation // ""' "$known_file" 2>/dev/null || true)"
      CLAUDE_MKT_LEGACY_SOURCE="$(jq -r --arg n "$LEGACY_MARKETPLACE_NAME" '.[$n].source.source // "none"' "$known_file" 2>/dev/null || printf 'none')"
      CLAUDE_MKT_LEGACY_LOC="$(jq -r --arg n "$LEGACY_MARKETPLACE_NAME" '.[$n].installLocation // ""' "$known_file" 2>/dev/null || true)"
    fi
    if [[ -n "$plg_json" ]]; then
      CLAUDE_PLG_NEW_VER="$(printf '%s' "$plg_json" | jq -r --arg id "$PLUGIN_ID" 'map(select(.id == $id)) | .[0].version // ""' 2>/dev/null || true)"
      CLAUDE_PLG_NEW_SCOPES="$(printf '%s' "$plg_json" | jq -r --arg id "$PLUGIN_ID" 'map(select(.id == $id) | .scope) | unique | join(",")' 2>/dev/null || true)"
      CLAUDE_PLG_NEW_SCOPE_VERS="$(printf '%s' "$plg_json" | jq -r --arg id "$PLUGIN_ID" 'map(select(.id == $id and .scope and .version) | "\(.scope):\(.version)") | join(",")' 2>/dev/null || true)"
      CLAUDE_PLG_LEGACY_VER="$(printf '%s' "$plg_json" | jq -r --arg id "$LEGACY_PLUGIN_ID" 'map(select(.id == $id)) | .[0].version // ""' 2>/dev/null || true)"
      CLAUDE_PLG_LEGACY_SCOPES="$(printf '%s' "$plg_json" | jq -r --arg id "$LEGACY_PLUGIN_ID" 'map(select(.id == $id) | .scope) | unique | join(",")' 2>/dev/null || true)"
    elif [[ -f "$installed_file" ]]; then
      CLAUDE_PLG_NEW_VER="$(jq -r --arg id "$PLUGIN_ID" '.plugins[$id][0].version // ""' "$installed_file" 2>/dev/null || true)"
      CLAUDE_PLG_NEW_SCOPES="$(jq -r --arg id "$PLUGIN_ID" '(.plugins[$id] // []) | map(.scope) | unique | join(",")' "$installed_file" 2>/dev/null || true)"
      CLAUDE_PLG_NEW_SCOPE_VERS="$(jq -r --arg id "$PLUGIN_ID" '(.plugins[$id] // []) | map(select(.scope and .version) | "\(.scope):\(.version)") | join(",")' "$installed_file" 2>/dev/null || true)"
      CLAUDE_PLG_LEGACY_VER="$(jq -r --arg id "$LEGACY_PLUGIN_ID" '.plugins[$id][0].version // ""' "$installed_file" 2>/dev/null || true)"
      CLAUDE_PLG_LEGACY_SCOPES="$(jq -r --arg id "$LEGACY_PLUGIN_ID" '(.plugins[$id] // []) | map(.scope) | unique | join(",")' "$installed_file" 2>/dev/null || true)"
    fi
    return 0
  else
    # Pure awk/sed fallback when neither python3 nor jq is installed
    local mkt_text="$mkt_json"
    if [[ -z "$mkt_text" && -f "$known_file" ]]; then
      mkt_text="$(cat "$known_file")"
    fi
    if printf '%s' "$mkt_text" | grep -q "\"${MARKETPLACE_NAME}\""; then
      local mkt_block_src=""
      mkt_block_src="$(printf '%s\n' "$mkt_text" | awk -v n="\"${MARKETPLACE_NAME}\"" '
        {
          line = $0
          if (!found) {
            pos = index(line, n)
            if (pos == 0) next
            found = 1
            line = substr(line, pos + length(n))
          }
          if (match(line, /"source"[[:space:]]*:[[:space:]]*"[^"]*"/)) {
            val = substr(line, RSTART, RLENGTH)
            sub(/.*"source"[[:space:]]*:[[:space:]]*"/, "", val)
            sub(/".*/, "", val)
            print val
            exit
          }
        }
      ')"
      if [[ "$mkt_block_src" == "directory" ]]; then
        CLAUDE_MKT_NEW_SOURCE="directory"
      elif [[ "$mkt_block_src" == "github" ]]; then
        CLAUDE_MKT_NEW_SOURCE="github"
        CLAUDE_MKT_NEW_REPO="$REPO_SLUG"
      else
        CLAUDE_MKT_NEW_SOURCE="${mkt_block_src:-other}"
      fi
    fi
    if printf '%s' "$mkt_text" | grep -q "\"${LEGACY_MARKETPLACE_NAME}\""; then
      CLAUDE_MKT_LEGACY_SOURCE="directory"
    fi

    local plg_text="$plg_json"
    if [[ -z "$plg_text" && -f "$installed_file" ]]; then
      plg_text="$(cat "$installed_file")"
    fi
    if printf '%s' "$plg_text" | grep -q "\"${PLUGIN_ID}\""; then
      CLAUDE_PLG_NEW_VER="$(printf '%s\n' "$plg_text" | awk -v id="\"${PLUGIN_ID}\"" '
        {
          line = $0
          if (!found) {
            pos = index(line, id)
            if (pos == 0) next
            found = 1
            line = substr(line, pos + length(id))
          }
          if (match(line, /"version"[[:space:]]*:[[:space:]]*"[^"]*"/)) {
            val = substr(line, RSTART, RLENGTH)
            sub(/.*"version"[[:space:]]*:[[:space:]]*"/, "", val)
            sub(/".*/, "", val)
            print val
            exit
          }
        }
      ')"
      CLAUDE_PLG_NEW_SCOPES="$SCOPE"
    fi
    if printf '%s' "$plg_text" | grep -q "\"${LEGACY_PLUGIN_ID}\""; then
      CLAUDE_PLG_LEGACY_VER="$(printf '%s\n' "$plg_text" | awk -v id="\"${LEGACY_PLUGIN_ID}\"" '
        {
          line = $0
          if (!found) {
            pos = index(line, id)
            if (pos == 0) next
            found = 1
            line = substr(line, pos + length(id))
          }
          if (match(line, /"version"[[:space:]]*:[[:space:]]*"[^"]*"/)) {
            val = substr(line, RSTART, RLENGTH)
            sub(/.*"version"[[:space:]]*:[[:space:]]*"/, "", val)
            sub(/".*/, "", val)
            print val
            exit
          }
        }
      ')"
      CLAUDE_PLG_LEGACY_SCOPES="user"
    fi
    return 0
  fi

  if [[ -n "$parsed" ]]; then
    local k="" v=""
    while IFS='=' read -r k v; do
      case "$k" in
        CLAUDE_MKT_NEW_SOURCE) CLAUDE_MKT_NEW_SOURCE="$v" ;;
        CLAUDE_MKT_NEW_REPO) CLAUDE_MKT_NEW_REPO="$v" ;;
        CLAUDE_MKT_NEW_LOC) CLAUDE_MKT_NEW_LOC="$v" ;;
        CLAUDE_MKT_LEGACY_SOURCE) CLAUDE_MKT_LEGACY_SOURCE="$v" ;;
        CLAUDE_MKT_LEGACY_LOC) CLAUDE_MKT_LEGACY_LOC="$v" ;;
        CLAUDE_PLG_NEW_VER) CLAUDE_PLG_NEW_VER="$v" ;;
        CLAUDE_PLG_NEW_SCOPES) CLAUDE_PLG_NEW_SCOPES="$v" ;;
        CLAUDE_PLG_NEW_SCOPE_VERS) CLAUDE_PLG_NEW_SCOPE_VERS="$v" ;;
        CLAUDE_PLG_LEGACY_VER) CLAUDE_PLG_LEGACY_VER="$v" ;;
        CLAUDE_PLG_LEGACY_SCOPES) CLAUDE_PLG_LEGACY_SCOPES="$v" ;;
      esac
    done <<EOF
${parsed}
EOF
  fi
}

claude_needs_migration() {
  if [[ "$CLAUDE_MKT_NEW_SOURCE" != "none" ]]; then
    if [[ "$CLAUDE_MKT_NEW_SOURCE" != "github" ]] || [[ -n "$CLAUDE_MKT_NEW_REPO" && "$CLAUDE_MKT_NEW_REPO" != "$REPO_SLUG" ]]; then
      return 0
    fi
  fi
  if [[ "$CLAUDE_MKT_LEGACY_SOURCE" != "none" || -n "$CLAUDE_PLG_LEGACY_VER" ]]; then
    return 0
  fi
  return 1
}

claude_version_for_scope() {
  local want_scope="$1"
  if [[ -n "$CLAUDE_PLG_NEW_SCOPE_VERS" ]]; then
    local old_ifs="$IFS"
    local entry=""
    IFS=','
    for entry in $CLAUDE_PLG_NEW_SCOPE_VERS; do
      IFS="$old_ifs"
      if [[ "${entry%%:*}" == "$want_scope" ]]; then
        printf '%s' "${entry#*:}"
        return 0
      fi
    done
    IFS="$old_ifs"
  fi
  printf '%s' "$CLAUDE_PLG_NEW_VER"
}

claude_resolve_installed_scope() {
  if [[ "$SCOPE_EXPLICIT" -eq 1 || -z "$CLAUDE_PLG_NEW_SCOPES" ]]; then
    printf '%s' "$SCOPE"
    return 0
  fi
  local padded=",${CLAUDE_PLG_NEW_SCOPES},"
  if [[ "$padded" == *",local,"* ]]; then
    printf 'local'
  elif [[ "$padded" == *",project,"* ]]; then
    printf 'project'
  elif [[ "$padded" == *",user,"* ]]; then
    printf 'user'
  else
    printf '%s' "${CLAUDE_PLG_NEW_SCOPES%%,*}"
  fi
}

claude_perform_migration() {
  CLAUDE_REPLACED_NEW_MKT=0
  local migrated=0
  if [[ -n "$CLAUDE_PLG_LEGACY_VER" ]]; then
    local scopes_csv="${CLAUDE_PLG_LEGACY_SCOPES:-$SCOPE}"
    local old_ifs="$IFS"
    local sc=""
    IFS=','
    for sc in $scopes_csv; do
      IFS="$old_ifs"
      if [[ -n "$sc" ]]; then
        log_info "Claude Code: uninstalling legacy ${LEGACY_PLUGIN_ID} (scope: ${sc})"
        if ! run_cmd claude plugin uninstall "$LEGACY_PLUGIN_ID" --scope "$sc"; then
          log_err "Claude Code: failed to uninstall legacy ${LEGACY_PLUGIN_ID} (scope: ${sc})"
          return 1
        fi
        migrated=1
      fi
    done
    IFS="$old_ifs"
  fi
  if [[ "$CLAUDE_MKT_LEGACY_SOURCE" != "none" ]]; then
    log_info "Claude Code: removing legacy marketplace '${LEGACY_MARKETPLACE_NAME}'"
    if ! run_cmd claude plugin marketplace remove "$LEGACY_MARKETPLACE_NAME"; then
      log_err "Claude Code: failed to remove legacy marketplace '${LEGACY_MARKETPLACE_NAME}'"
      return 1
    fi
    migrated=1
  fi
  if [[ "$CLAUDE_MKT_NEW_SOURCE" != "none" ]]; then
    if [[ "$CLAUDE_MKT_NEW_SOURCE" != "github" ]] || [[ -n "$CLAUDE_MKT_NEW_REPO" && "$CLAUDE_MKT_NEW_REPO" != "$REPO_SLUG" ]]; then
      log_info "Claude Code: removing non-remote marketplace '${MARKETPLACE_NAME}' (source: ${CLAUDE_MKT_NEW_SOURCE})"
      if ! run_cmd claude plugin marketplace remove "$MARKETPLACE_NAME"; then
        log_err "Claude Code: failed to remove marketplace '${MARKETPLACE_NAME}'"
        return 1
      fi
      # Removing a marketplace in Claude Code also uninstalls plugins installed from it.
      CLAUDE_MKT_NEW_SOURCE="none"
      CLAUDE_MKT_NEW_REPO=""
      CLAUDE_PLG_NEW_VER=""
      CLAUDE_PLG_NEW_SCOPES=""
      CLAUDE_REPLACED_NEW_MKT=1
      migrated=1
    fi
  fi
  return 0
}

handle_claude() {
  if ! command -v claude >/dev/null 2>&1; then
    if [[ "$TARGET" == "claude" ]]; then
      log_err "Claude Code CLI ('claude') not found in PATH."
      record_status "claude" "FAILED" "claude CLI not found"
    else
      record_status "claude" "SKIPPED" "claude CLI not installed"
    fi
    return 0
  fi

  claude_inspect_state

  case "$ACTION" in
    install)
      local migrated_flag=0
      if claude_needs_migration; then
        if [[ "$MIGRATE" -ne 1 ]]; then
          log_warn "Claude Code: detected local/legacy marketplace setup (${MARKETPLACE_NAME}: ${CLAUDE_MKT_NEW_SOURCE}, ${LEGACY_MARKETPLACE_NAME}: ${CLAUDE_MKT_LEGACY_SOURCE})."
          log_warn "Re-run with --migrate to switch cleanly to GitHub remote source '${REPO_SLUG}':"
          log_warn "  ./install.sh install --target claude --scope ${SCOPE} --migrate"
          record_status "claude" "MANUAL_ACTION" "local/legacy marketplace detected; re-run with --migrate"
          return 0
        fi
        if ! claude_perform_migration; then
          record_status "claude" "FAILED" "migration failed"
          return 0
        fi
        migrated_flag=1
      fi

      if [[ "$CLAUDE_MKT_NEW_SOURCE" == "none" ]]; then
        log_info "Claude Code: adding GitHub marketplace ${REPO_SLUG}"
        if ! run_cmd claude plugin marketplace add "$REPO_SLUG"; then
          print_network_troubleshooting
          record_status "claude" "FAILED" "marketplace add failed"
          return 0
        fi
      else
        log_info "Claude Code: marketplace '${MARKETPLACE_NAME}' already points to ${REPO_SLUG}"
      fi

      log_info "Claude Code: installing ${PLUGIN_ID} (scope: ${SCOPE})"
      if ! run_cmd claude plugin install "$PLUGIN_ID" --scope "$SCOPE"; then
        print_network_troubleshooting
        record_status "claude" "FAILED" "plugin install failed"
        return 0
      fi

      if [[ "$DRY_RUN" -eq 1 ]]; then
        record_status "claude" "OK" "dry-run (scope=${SCOPE})"
      else
        claude_inspect_state
        local ver_label
        ver_label="$(claude_version_for_scope "$SCOPE")"
        ver_label="${ver_label:-unknown}"
        if [[ "$migrated_flag" -eq 1 ]]; then
          record_status "claude" "UPDATED" "migrated & installed v${ver_label} (scope=${SCOPE}; restart Claude Code to apply)"
        else
          record_status "claude" "OK" "installed v${ver_label} (scope=${SCOPE}; restart Claude Code to apply)"
        fi
      fi
      ;;

    update)
      local eff_scope
      eff_scope="$(claude_resolve_installed_scope)"
      if [[ "$SCOPE_EXPLICIT" -eq 0 && "$CLAUDE_PLG_NEW_SCOPES" == *,* ]]; then
        log_info "Claude Code: multiple scopes installed (${CLAUDE_PLG_NEW_SCOPES}); targeting '${eff_scope}' (pass --scope to choose another)"
      fi
      local before_ver
      before_ver="$(claude_version_for_scope "$eff_scope")"
      local migrated_flag=0
      CLAUDE_REPLACED_NEW_MKT=0
      if claude_needs_migration; then
        if [[ "$MIGRATE" -ne 1 ]]; then
          log_warn "Claude Code: detected local/legacy marketplace setup (${MARKETPLACE_NAME}: ${CLAUDE_MKT_NEW_SOURCE}, ${LEGACY_MARKETPLACE_NAME}: ${CLAUDE_MKT_LEGACY_SOURCE})."
          log_warn "Re-run with --migrate to switch to GitHub remote source '${REPO_SLUG}':"
          log_warn "  ./install.sh update --target claude --scope ${eff_scope} --migrate"
          record_status "claude" "MANUAL_ACTION" "local/legacy marketplace detected; re-run with --migrate"
          return 0
        fi
        if ! claude_perform_migration; then
          record_status "claude" "FAILED" "migration failed"
          return 0
        fi
        migrated_flag=1
        if [[ "$DRY_RUN" -eq 0 ]]; then
          claude_inspect_state
        fi
      fi

      if [[ "$CLAUDE_MKT_NEW_SOURCE" == "none" ]]; then
        log_info "Claude Code: marketplace '${MARKETPLACE_NAME}' not registered; adding ${REPO_SLUG}"
        if ! run_cmd claude plugin marketplace add "$REPO_SLUG"; then
          print_network_troubleshooting
          record_status "claude" "FAILED" "marketplace add failed"
          return 0
        fi
      else
        log_info "Claude Code: updating marketplace '${MARKETPLACE_NAME}'"
        if ! run_cmd claude plugin marketplace update "$MARKETPLACE_NAME"; then
          print_network_troubleshooting
          record_status "claude" "FAILED" "marketplace update failed"
          return 0
        fi
      fi

      if [[ -n "$CLAUDE_PLG_NEW_VER" && "$CLAUDE_REPLACED_NEW_MKT" -eq 0 ]]; then
        log_info "Claude Code: updating ${PLUGIN_ID} (scope: ${eff_scope})"
        if ! run_cmd claude plugin update "$PLUGIN_ID" --scope "$eff_scope"; then
          print_network_troubleshooting
          record_status "claude" "FAILED" "plugin update failed"
          return 0
        fi
      else
        log_info "Claude Code: installing ${PLUGIN_ID} (scope: ${eff_scope})"
        if ! run_cmd claude plugin install "$PLUGIN_ID" --scope "$eff_scope"; then
          print_network_troubleshooting
          record_status "claude" "FAILED" "plugin install failed"
          return 0
        fi
      fi

      if [[ "$DRY_RUN" -eq 1 ]]; then
        record_status "claude" "OK" "dry-run update (scope=${eff_scope})"
      else
        claude_inspect_state
        local after_ver
        after_ver="$(claude_version_for_scope "$eff_scope")"
        after_ver="${after_ver:-unknown}"
        if [[ -z "$before_ver" ]]; then
          record_status "claude" "UPDATED" "installed v${after_ver} (scope=${eff_scope}; restart Claude Code to apply)"
        elif [[ "$before_ver" != "$after_ver" ]]; then
          log_info "Claude Code: updated ${PLUGIN_ID} v${before_ver} -> v${after_ver}"
          record_status "claude" "UPDATED" "v${before_ver} -> v${after_ver} (scope=${eff_scope}; restart Claude Code to apply)"
        elif [[ "$migrated_flag" -eq 1 ]]; then
          record_status "claude" "UPDATED" "migrated at v${after_ver} (scope=${eff_scope}; restart Claude Code to apply)"
        else
          record_status "claude" "OK" "already at latest v${after_ver} (scope=${eff_scope})"
        fi
      fi
      ;;

    check)
      local remote_ver="$1"
      if [[ -z "$remote_ver" && -n "$CLAUDE_MKT_NEW_LOC" ]]; then
        remote_ver="$(json_get_version_file "${CLAUDE_MKT_NEW_LOC}/plugins/invest-flow/.claude-plugin/plugin.json")"
      fi

      local info_parts=""
      if [[ -n "$CLAUDE_PLG_NEW_VER" ]]; then
        info_parts="installed=v${CLAUDE_PLG_NEW_VER} (scope=${CLAUDE_PLG_NEW_SCOPES:-$SCOPE}, source=${CLAUDE_MKT_NEW_SOURCE})"
      else
        info_parts="installed=none (source=${CLAUDE_MKT_NEW_SOURCE})"
      fi
      if [[ -n "$remote_ver" ]]; then
        info_parts="${info_parts}, remote=v${remote_ver}"
      else
        info_parts="${info_parts}, remote=unavailable(offline)"
      fi
      if [[ -n "$LOCAL_REPO_VERSION" ]]; then
        info_parts="${info_parts}, repo=v${LOCAL_REPO_VERSION}"
      fi

      log_info "Claude Code check: ${info_parts}"
      if claude_needs_migration; then
        log_warn "Claude Code: local/legacy marketplace detected (${LEGACY_MARKETPLACE_NAME}/${CLAUDE_MKT_NEW_SOURCE}); run './install.sh install --target claude --scope ${SCOPE} --migrate'"
        record_status "claude" "MANUAL_ACTION" "${info_parts}; legacy/local source needs --migrate"
      elif [[ -n "$CLAUDE_PLG_NEW_VER" && -n "$remote_ver" && "$CLAUDE_PLG_NEW_VER" != "$remote_ver" ]]; then
        log_info "Claude Code: update available v${CLAUDE_PLG_NEW_VER} -> v${remote_ver}; run './install.sh update --target claude --scope ${SCOPE}'"
        record_status "claude" "OK" "${info_parts} (update available)"
      else
        record_status "claude" "OK" "${info_parts}"
      fi
      ;;

    uninstall)
      local eff_scope
      eff_scope="$(claude_resolve_installed_scope)"
      if [[ "$SCOPE_EXPLICIT" -eq 0 && "$CLAUDE_PLG_NEW_SCOPES" == *,* ]]; then
        log_info "Claude Code: multiple scopes installed (${CLAUDE_PLG_NEW_SCOPES}); targeting '${eff_scope}' (pass --scope to choose another)"
      fi
      if [[ -z "$CLAUDE_PLG_NEW_VER" && "$DRY_RUN" -eq 0 ]]; then
        if [[ -n "$CLAUDE_PLG_LEGACY_VER" ]]; then
          log_warn "Claude Code: ${PLUGIN_ID} is not installed, but legacy ${LEGACY_PLUGIN_ID} (scope=${CLAUDE_PLG_LEGACY_SCOPES}) is installed."
          record_status "claude" "MANUAL_ACTION" "legacy ${LEGACY_PLUGIN_ID} installed; remove with 'claude plugin uninstall ${LEGACY_PLUGIN_ID} --scope ${CLAUDE_PLG_LEGACY_SCOPES%%,*}'"
        else
          log_info "Claude Code: ${PLUGIN_ID} is not installed"
          record_status "claude" "SKIPPED" "not installed"
        fi
        return 0
      fi
      log_info "Claude Code: uninstalling ${PLUGIN_ID} (scope: ${eff_scope})"
      if ! run_cmd claude plugin uninstall "$PLUGIN_ID" --scope "$eff_scope"; then
        record_status "claude" "FAILED" "plugin uninstall failed"
        return 0
      fi
      if [[ "$DRY_RUN" -eq 1 ]]; then
        record_status "claude" "OK" "dry-run uninstall (scope=${eff_scope})"
      else
        record_status "claude" "OK" "uninstalled ${PLUGIN_ID} (scope=${eff_scope}; restart Claude Code to apply)"
      fi
      ;;
  esac
}

# -----------------------------------------------------------------------------
# Codex helpers
# -----------------------------------------------------------------------------

codex_supports_cli_marketplace() {
  codex plugin marketplace --help >/dev/null 2>&1
}

codex_supports_cli_upgrade() {
  codex plugin marketplace upgrade --help >/dev/null 2>&1
}

# Populates CODEX_MKT_NEW_SOURCE, CODEX_MKT_NEW_ROOT,
# CODEX_MKT_LEGACY_SOURCE, CODEX_MKT_LEGACY_ROOT,
# CODEX_PLG_NEW_VER, CODEX_PLG_LEGACY_VER
codex_inspect_state() {
  CODEX_MKT_NEW_SOURCE="none"
  CODEX_MKT_NEW_ROOT=""
  CODEX_MKT_LEGACY_SOURCE="none"
  CODEX_MKT_LEGACY_ROOT=""
  CODEX_PLG_NEW_VER=""
  CODEX_PLG_LEGACY_VER=""

  local mkt_json=""
  mkt_json="$(codex plugin marketplace list --json 2>/dev/null || true)"

  local parsed=""
  if command -v python3 >/dev/null 2>&1; then
    parsed="$(MKT_JSON="$mkt_json" MKT_NEW="$MARKETPLACE_NAME" MKT_OLD="$LEGACY_MARKETPLACE_NAME" \
      python3 - <<'PY' 2>/dev/null || true
import json, os

mkt_new = os.environ["MKT_NEW"]
mkt_old = os.environ["MKT_OLD"]
res = {
    "CODEX_MKT_NEW_SOURCE": "none",
    "CODEX_MKT_NEW_ROOT": "",
    "CODEX_MKT_LEGACY_SOURCE": "none",
    "CODEX_MKT_LEGACY_ROOT": "",
}
text = (os.environ.get("MKT_JSON") or "").strip()
try:
    data = json.loads(text) if text else {}
except Exception:
    data = {}
items = data.get("marketplaces", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
for item in items:
    if not isinstance(item, dict):
        continue
    name = item.get("name", "")
    ms = item.get("marketplaceSource")
    if isinstance(ms, dict):
        stype = ms.get("sourceType", "other")
    else:
        stype = "local"
    root = item.get("root", "")
    if name == mkt_new:
        res["CODEX_MKT_NEW_SOURCE"] = str(stype)
        res["CODEX_MKT_NEW_ROOT"] = str(root)
    elif name == mkt_old:
        res["CODEX_MKT_LEGACY_SOURCE"] = str(stype)
        res["CODEX_MKT_LEGACY_ROOT"] = str(root)
for k, v in res.items():
    print(f"{k}={v}")
PY
)"
    if [[ -n "$parsed" ]]; then
      local k="" v=""
      while IFS='=' read -r k v; do
        case "$k" in
          CODEX_MKT_NEW_SOURCE) CODEX_MKT_NEW_SOURCE="$v" ;;
          CODEX_MKT_NEW_ROOT) CODEX_MKT_NEW_ROOT="$v" ;;
          CODEX_MKT_LEGACY_SOURCE) CODEX_MKT_LEGACY_SOURCE="$v" ;;
          CODEX_MKT_LEGACY_ROOT) CODEX_MKT_LEGACY_ROOT="$v" ;;
        esac
      done <<EOF
${parsed}
EOF
    fi
  elif command -v jq >/dev/null 2>&1; then
    if [[ -n "$mkt_json" ]]; then
      CODEX_MKT_NEW_SOURCE="$(printf '%s' "$mkt_json" | jq -r --arg n "$MARKETPLACE_NAME" '(.marketplaces // .) | map(select(.name == $n)) | if length > 0 then (.[0].marketplaceSource.sourceType // "local") else "none" end' 2>/dev/null || printf 'none')"
      CODEX_MKT_NEW_ROOT="$(printf '%s' "$mkt_json" | jq -r --arg n "$MARKETPLACE_NAME" '(.marketplaces // .) | map(select(.name == $n)) | .[0].root // ""' 2>/dev/null || true)"
      CODEX_MKT_LEGACY_SOURCE="$(printf '%s' "$mkt_json" | jq -r --arg n "$LEGACY_MARKETPLACE_NAME" '(.marketplaces // .) | map(select(.name == $n)) | if length > 0 then (.[0].marketplaceSource.sourceType // "local") else "none" end' 2>/dev/null || printf 'none')"
      CODEX_MKT_LEGACY_ROOT="$(printf '%s' "$mkt_json" | jq -r --arg n "$LEGACY_MARKETPLACE_NAME" '(.marketplaces // .) | map(select(.name == $n)) | .[0].root // ""' 2>/dev/null || true)"
    fi
  else
    if printf '%s' "$mkt_json" | grep -q "\"${MARKETPLACE_NAME}\""; then
      if printf '%s' "$mkt_json" | grep -q "\"git\""; then
        CODEX_MKT_NEW_SOURCE="git"
      else
        CODEX_MKT_NEW_SOURCE="local"
      fi
    fi
    if printf '%s' "$mkt_json" | grep -q "\"${LEGACY_MARKETPLACE_NAME}\""; then
      CODEX_MKT_LEGACY_SOURCE="local"
    fi
  fi

  if [[ "$CODEX_MKT_NEW_SOURCE" != "none" ]]; then
    local plg_new_json=""
    plg_new_json="$(codex plugin list -m "$MARKETPLACE_NAME" --json 2>/dev/null || true)"
    CODEX_PLG_NEW_VER="$(codex_extract_installed_version "$plg_new_json" "$PLUGIN_ID")"
  fi
  if [[ "$CODEX_MKT_LEGACY_SOURCE" != "none" ]]; then
    local plg_old_json=""
    plg_old_json="$(codex plugin list -m "$LEGACY_MARKETPLACE_NAME" --json 2>/dev/null || true)"
    CODEX_PLG_LEGACY_VER="$(codex_extract_installed_version "$plg_old_json" "$LEGACY_PLUGIN_ID")"
  fi
}

codex_extract_installed_version() {
  local json_text="$1"
  local target_id="$2"
  if [[ -z "$json_text" ]]; then
    return 0
  fi
  if command -v python3 >/dev/null 2>&1; then
    JSON_TEXT="$json_text" TARGET_ID="$target_id" python3 - <<'PY' 2>/dev/null || true
import json, os
try:
    data = json.loads(os.environ["JSON_TEXT"])
except Exception:
    data = {}
items = data.get("installed", []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
for item in items:
    if isinstance(item, dict) and item.get("pluginId") == os.environ["TARGET_ID"]:
        ver = item.get("version")
        if ver:
            print(ver)
            break
PY
    return 0
  fi
  if command -v jq >/dev/null 2>&1; then
    printf '%s' "$json_text" | jq -r --arg id "$target_id" '(.installed // .) | map(select(.pluginId == $id)) | .[0].version // ""' 2>/dev/null || true
    return 0
  fi
  printf '%s\n' "$json_text" | awk -v id="\"${target_id}\"" '
    {
      line = $0
      if (!found) {
        pos = index(line, id)
        if (pos == 0) next
        found = 1
        line = substr(line, pos + length(id))
      }
      if (match(line, /"version"[[:space:]]*:[[:space:]]*"[^"]*"/)) {
        val = substr(line, RSTART, RLENGTH)
        sub(/.*"version"[[:space:]]*:[[:space:]]*"/, "", val)
        sub(/".*/, "", val)
        print val
        exit
      }
    }
  '
}

codex_needs_migration() {
  if [[ "$CODEX_MKT_NEW_SOURCE" != "none" && "$CODEX_MKT_NEW_SOURCE" != "git" ]]; then
    return 0
  fi
  if [[ "$CODEX_MKT_LEGACY_SOURCE" != "none" || -n "$CODEX_PLG_LEGACY_VER" ]]; then
    return 0
  fi
  return 1
}

codex_perform_migration() {
  if [[ -n "$CODEX_PLG_LEGACY_VER" ]]; then
    log_info "Codex: removing legacy plugin ${LEGACY_PLUGIN_ID}"
    if ! run_cmd codex plugin remove "$LEGACY_PLUGIN_ID"; then
      log_err "Codex: failed to remove legacy plugin ${LEGACY_PLUGIN_ID}"
      return 1
    fi
  fi
  if [[ "$CODEX_MKT_LEGACY_SOURCE" != "none" ]]; then
    log_info "Codex: removing legacy marketplace '${LEGACY_MARKETPLACE_NAME}'"
    if ! run_cmd codex plugin marketplace remove "$LEGACY_MARKETPLACE_NAME"; then
      log_err "Codex: failed to remove legacy marketplace '${LEGACY_MARKETPLACE_NAME}'"
      return 1
    fi
  fi
  if [[ "$CODEX_MKT_NEW_SOURCE" != "none" && "$CODEX_MKT_NEW_SOURCE" != "git" ]]; then
    log_info "Codex: removing local marketplace '${MARKETPLACE_NAME}'"
    if ! run_cmd codex plugin marketplace remove "$MARKETPLACE_NAME"; then
      log_err "Codex: failed to remove marketplace '${MARKETPLACE_NAME}'"
      return 1
    fi
    CODEX_MKT_NEW_SOURCE="none"
  fi
  return 0
}

handle_codex() {
  if ! command -v codex >/dev/null 2>&1; then
    if [[ "$TARGET" == "codex" ]]; then
      log_err "Codex CLI ('codex') not found in PATH."
      record_status "codex" "FAILED" "codex CLI not found"
    else
      record_status "codex" "SKIPPED" "codex CLI not installed"
    fi
    return 0
  fi

  if ! codex_supports_cli_marketplace; then
    log_warn "Codex CLI does not support non-interactive 'codex plugin marketplace' subcommands (older Codex version)."
    log_warn "Please upgrade Codex CLI, or open Codex and run '/plugins' to add '${REPO_SLUG}' and install '${PLUGIN_ID}'."
    record_status "codex" "MANUAL_ACTION" "older Codex CLI lacks 'codex plugin marketplace'; use Codex TUI /plugins or upgrade Codex CLI"
    return 0
  fi

  codex_inspect_state

  case "$ACTION" in
    install)
      local migrated_flag=0
      if codex_needs_migration; then
        if [[ "$MIGRATE" -ne 1 ]]; then
          log_warn "Codex: detected local/legacy marketplace setup (${MARKETPLACE_NAME}: ${CODEX_MKT_NEW_SOURCE}, ${LEGACY_MARKETPLACE_NAME}: ${CODEX_MKT_LEGACY_SOURCE})."
          log_warn "Re-run with --migrate to switch to GitHub remote source '${REPO_SLUG}':"
          log_warn "  ./install.sh install --target codex --migrate"
          record_status "codex" "MANUAL_ACTION" "local/legacy marketplace detected; re-run with --migrate"
          return 0
        fi
        if ! codex_perform_migration; then
          record_status "codex" "FAILED" "migration failed"
          return 0
        fi
        migrated_flag=1
      fi

      if [[ "$CODEX_MKT_NEW_SOURCE" == "none" ]]; then
        log_info "Codex: adding GitHub marketplace ${REPO_SLUG}"
        if ! run_cmd codex plugin marketplace add "$REPO_SLUG"; then
          print_network_troubleshooting
          record_status "codex" "FAILED" "marketplace add failed"
          return 0
        fi
      else
        log_info "Codex: marketplace '${MARKETPLACE_NAME}' already configured (source: ${CODEX_MKT_NEW_SOURCE})"
      fi

      log_info "Codex: installing ${PLUGIN_ID}"
      if ! run_cmd codex plugin add "$PLUGIN_ID"; then
        print_network_troubleshooting
        record_status "codex" "FAILED" "plugin add failed"
        return 0
      fi

      if [[ "$DRY_RUN" -eq 1 ]]; then
        record_status "codex" "OK" "dry-run"
      else
        codex_inspect_state
        local ver_label="${CODEX_PLG_NEW_VER:-unknown}"
        if [[ "$migrated_flag" -eq 1 ]]; then
          record_status "codex" "UPDATED" "migrated & installed v${ver_label} (reload Codex if open)"
        else
          record_status "codex" "OK" "installed v${ver_label} (reload Codex if open)"
        fi
      fi
      ;;

    update)
      local before_ver="$CODEX_PLG_NEW_VER"
      local migrated_flag=0
      if codex_needs_migration; then
        if [[ "$MIGRATE" -ne 1 ]]; then
          log_warn "Codex: detected local/legacy marketplace setup (${MARKETPLACE_NAME}: ${CODEX_MKT_NEW_SOURCE}, ${LEGACY_MARKETPLACE_NAME}: ${CODEX_MKT_LEGACY_SOURCE})."
          log_warn "Re-run with --migrate to switch to GitHub remote source '${REPO_SLUG}':"
          log_warn "  ./install.sh update --target codex --migrate"
          record_status "codex" "MANUAL_ACTION" "local/legacy marketplace detected; re-run with --migrate"
          return 0
        fi
        if ! codex_perform_migration; then
          record_status "codex" "FAILED" "migration failed"
          return 0
        fi
        migrated_flag=1
      fi

      if [[ "$CODEX_MKT_NEW_SOURCE" == "none" ]]; then
        log_info "Codex: marketplace '${MARKETPLACE_NAME}' not registered; adding ${REPO_SLUG}"
        if ! run_cmd codex plugin marketplace add "$REPO_SLUG"; then
          print_network_troubleshooting
          record_status "codex" "FAILED" "marketplace add failed"
          return 0
        fi
      else
        if ! codex_supports_cli_upgrade; then
          local latest_hint=""
          latest_hint="$(fetch_remote_version)"
          log_warn "Codex CLI does not support 'codex plugin marketplace upgrade'. Reload Codex or refresh via /plugins (remote latest: ${latest_hint:-unknown})."
          record_status "codex" "MANUAL_ACTION" "reload Codex / refresh via /plugins (remote=${latest_hint:-unknown})"
          return 0
        fi
        log_info "Codex: upgrading marketplace '${MARKETPLACE_NAME}'"
        if ! run_cmd codex plugin marketplace upgrade "$MARKETPLACE_NAME"; then
          print_network_troubleshooting
          record_status "codex" "FAILED" "marketplace upgrade failed"
          return 0
        fi
      fi

      log_info "Codex: syncing ${PLUGIN_ID}"
      if ! run_cmd codex plugin add "$PLUGIN_ID"; then
        print_network_troubleshooting
        record_status "codex" "FAILED" "plugin add failed"
        return 0
      fi

      if [[ "$DRY_RUN" -eq 1 ]]; then
        record_status "codex" "OK" "dry-run update"
      else
        codex_inspect_state
        local after_ver="${CODEX_PLG_NEW_VER:-unknown}"
        if [[ -z "$before_ver" ]]; then
          record_status "codex" "UPDATED" "installed v${after_ver} (reload Codex if open)"
        elif [[ "$before_ver" != "$after_ver" ]]; then
          log_info "Codex: updated ${PLUGIN_ID} v${before_ver} -> v${after_ver}"
          record_status "codex" "UPDATED" "v${before_ver} -> v${after_ver} (reload Codex if open)"
        elif [[ "$migrated_flag" -eq 1 ]]; then
          record_status "codex" "UPDATED" "migrated at v${after_ver} (reload Codex if open)"
        else
          record_status "codex" "OK" "already at latest v${after_ver}"
        fi
      fi
      ;;

    check)
      local remote_ver="$1"
      if [[ -z "$remote_ver" && -n "$CODEX_MKT_NEW_ROOT" ]]; then
        remote_ver="$(json_get_version_file "${CODEX_MKT_NEW_ROOT}/plugins/invest-flow/.codex-plugin/plugin.json")"
      fi

      local info_parts=""
      if [[ -n "$CODEX_PLG_NEW_VER" ]]; then
        info_parts="installed=v${CODEX_PLG_NEW_VER} (source=${CODEX_MKT_NEW_SOURCE})"
      else
        info_parts="installed=none (source=${CODEX_MKT_NEW_SOURCE})"
      fi
      if [[ -n "$remote_ver" ]]; then
        info_parts="${info_parts}, remote=v${remote_ver}"
      else
        info_parts="${info_parts}, remote=unavailable(offline)"
      fi
      if [[ -n "$LOCAL_REPO_VERSION" ]]; then
        info_parts="${info_parts}, repo=v${LOCAL_REPO_VERSION}"
      fi

      log_info "Codex check: ${info_parts}"
      if codex_needs_migration; then
        log_warn "Codex: local/legacy marketplace detected (${LEGACY_MARKETPLACE_NAME}/${CODEX_MKT_NEW_SOURCE}); run './install.sh install --target codex --migrate'"
        record_status "codex" "MANUAL_ACTION" "${info_parts}; legacy/local source needs --migrate"
      elif [[ -n "$CODEX_PLG_NEW_VER" && -n "$remote_ver" && "$CODEX_PLG_NEW_VER" != "$remote_ver" ]]; then
        log_info "Codex: update available v${CODEX_PLG_NEW_VER} -> v${remote_ver}; run './install.sh update --target codex'"
        record_status "codex" "OK" "${info_parts} (update available)"
      else
        record_status "codex" "OK" "${info_parts}"
      fi
      ;;

    uninstall)
      if [[ -z "$CODEX_PLG_NEW_VER" && "$DRY_RUN" -eq 0 ]]; then
        if [[ -n "$CODEX_PLG_LEGACY_VER" ]]; then
          log_warn "Codex: ${PLUGIN_ID} is not installed, but legacy ${LEGACY_PLUGIN_ID} is installed."
          record_status "codex" "MANUAL_ACTION" "legacy ${LEGACY_PLUGIN_ID} installed; remove with 'codex plugin remove ${LEGACY_PLUGIN_ID}'"
        else
          log_info "Codex: ${PLUGIN_ID} is not installed"
          record_status "codex" "SKIPPED" "not installed"
        fi
        return 0
      fi
      log_info "Codex: removing ${PLUGIN_ID}"
      if ! run_cmd codex plugin remove "$PLUGIN_ID"; then
        record_status "codex" "FAILED" "plugin remove failed"
        return 0
      fi
      if [[ "$DRY_RUN" -eq 1 ]]; then
        record_status "codex" "OK" "dry-run uninstall"
      else
        record_status "codex" "OK" "uninstalled ${PLUGIN_ID} (reload Codex if open)"
      fi
      ;;
  esac
}

# -----------------------------------------------------------------------------
# Other agents via npx skills@latest (skills.sh)
# -----------------------------------------------------------------------------

handle_other() {
  if ! command -v npx >/dev/null 2>&1; then
    if [[ "$TARGET" == "other" ]]; then
      log_err "'npx' (Node.js) not found in PATH. Install Node.js first to use skills.sh."
      record_status "other" "FAILED" "npx not found"
    else
      record_status "other" "SKIPPED" "npx not installed"
    fi
    return 0
  fi

  case "$ACTION" in
    install)
      local cmd_args=(npx -y skills@latest add "$REPO_SLUG")
      if [[ -n "$AGENT_NAME" ]]; then
        cmd_args+=(-a "$AGENT_NAME")
      fi
      if [[ "$ASSUME_YES" -eq 1 ]]; then
        cmd_args+=(-y)
      fi
      log_info "skills.sh: installing skills from ${REPO_SLUG}"
      if ! run_cmd "${cmd_args[@]}"; then
        print_network_troubleshooting
        record_status "other" "FAILED" "npx skills add failed"
        return 0
      fi
      if [[ "$DRY_RUN" -eq 1 ]]; then
        record_status "other" "OK" "dry-run (skills.sh)"
      else
        record_status "other" "OK" "installed via skills.sh"
      fi
      ;;

    update)
      local cmd_args=(npx -y skills@latest update)
      if [[ "$ASSUME_YES" -eq 1 ]]; then
        cmd_args+=(-y)
      fi
      log_info "skills.sh: updating installed skills"
      if ! run_cmd "${cmd_args[@]}"; then
        print_network_troubleshooting
        record_status "other" "FAILED" "npx skills update failed"
        return 0
      fi
      log_info "Note: if upstream added new skills, also re-run: npx -y skills@latest add ${REPO_SLUG}"
      if [[ "$DRY_RUN" -eq 1 ]]; then
        record_status "other" "OK" "dry-run update (skills.sh)"
      else
        record_status "other" "UPDATED" "updated via skills.sh (re-run add if upstream added new skills)"
      fi
      ;;

    check)
      local remote_ver="$1"
      log_info "skills.sh: checking for skill updates (remote manifest: ${remote_ver:-unavailable(offline)})"
      if ! run_cmd npx -y skills@latest check; then
        log_warn "skills.sh check returned non-zero (network unavailable or no locked skills)"
        record_status "other" "OK" "skills.sh check degraded (remote=${remote_ver:-unavailable(offline)})"
        return 0
      fi
      record_status "other" "OK" "checked via skills.sh (remote=${remote_ver:-unavailable(offline)})"
      ;;

    uninstall)
      local remove_cmd=(npx -y skills@latest remove)
      if [[ -n "$AGENT_NAME" ]]; then
        remove_cmd+=(-a "$AGENT_NAME")
      fi
      if [[ "$ASSUME_YES" -eq 1 && "$DRY_RUN" -eq 0 ]]; then
        log_warn "skills.sh uninstall in non-interactive mode (--yes) is not run automatically to avoid removing unrelated skills."
        log_warn "Run interactively: $(quote_cmd "${remove_cmd[@]}")"
        record_status "other" "MANUAL_ACTION" "run '$(quote_cmd "${remove_cmd[@]}")' interactively to select InvestFlow skills"
        return 0
      fi
      log_info "skills.sh: running remove"
      if ! run_cmd "${remove_cmd[@]}"; then
        record_status "other" "FAILED" "npx skills remove failed"
        return 0
      fi
      if [[ "$DRY_RUN" -eq 1 ]]; then
        record_status "other" "OK" "dry-run uninstall (skills.sh)"
      else
        record_status "other" "OK" "removed via skills.sh"
      fi
      ;;
  esac
}

# -----------------------------------------------------------------------------
# Structured summary output (for humans and AI agents)
# -----------------------------------------------------------------------------

get_target_status() {
  case "$1" in
    claude) printf '%s' "$STATUS_CLAUDE" ;;
    codex) printf '%s' "$STATUS_CODEX" ;;
    other) printf '%s' "$STATUS_OTHER" ;;
  esac
}

get_target_detail() {
  case "$1" in
    claude) printf '%s' "$DETAIL_CLAUDE" ;;
    codex) printf '%s' "$DETAIL_CODEX" ;;
    other) printf '%s' "$DETAIL_OTHER" ;;
  esac
}

compute_overall_status() {
  local has_failed=0
  local has_manual=0
  local has_updated=0
  local has_ok=0
  local has_skipped=0
  local t="" st=""

  for t in $RECORDED_TARGETS; do
    st="$(get_target_status "$t")"
    case "$st" in
      FAILED) has_failed=1 ;;
      MANUAL_ACTION) has_manual=1 ;;
      UPDATED) has_updated=1 ;;
      OK) has_ok=1 ;;
      SKIPPED) has_skipped=1 ;;
    esac
  done

  if [[ "$has_failed" -eq 1 ]]; then
    printf 'FAILED'
  elif [[ "$has_manual" -eq 1 ]]; then
    printf 'MANUAL_ACTION'
  elif [[ "$has_updated" -eq 1 ]]; then
    printf 'UPDATED'
  elif [[ "$has_ok" -eq 1 ]]; then
    printf 'OK'
  elif [[ "$has_skipped" -eq 1 ]]; then
    printf 'SKIPPED'
  else
    printf 'SKIPPED'
  fi
}

print_summary() {
  local overall
  overall="$(compute_overall_status)"
  local dry_str="false"
  if [[ "$DRY_RUN" -eq 1 ]]; then
    dry_str="true"
  fi
  local mode_str="$RUN_MODE"
  if [[ -n "$LOCAL_REPO_VERSION" ]]; then
    mode_str="${RUN_MODE} (local v${LOCAL_REPO_VERSION})"
  fi

  printf '\n=== Summary ===\n'
  printf 'ACTION: %s\n' "$ACTION"
  printf 'MODE: %s\n' "$mode_str"
  printf 'DRY_RUN: %s\n' "$dry_str"
  local t="" st="" dt=""
  for t in $RECORDED_TARGETS; do
    st="$(get_target_status "$t")"
    dt="$(get_target_detail "$t")"
    printf 'TARGET %s: %s (%s)\n' "$t" "$st" "$dt"
  done
  printf 'OVERALL: %s\n' "$overall"
}

main() {
  parse_args "$@"
  detect_and_validate_repo_mode

  local remote_ver=""
  if [[ "$ACTION" == "check" ]]; then
    remote_ver="$(fetch_remote_version)"
  fi

  case "$TARGET" in
    auto)
      local found_native=0
      if command -v claude >/dev/null 2>&1; then
        found_native=1
        handle_claude "$remote_ver"
      fi
      if command -v codex >/dev/null 2>&1; then
        found_native=1
        handle_codex "$remote_ver"
      fi
      if [[ "$found_native" -eq 0 ]]; then
        log_warn "No native plugin CLI (claude / codex) detected in PATH."
        log_info "For other agents (Cursor, Windsurf, OpenCode, Gemini CLI, Copilot, etc.), use skills.sh:"
        log_info "  npx -y skills@latest add ${REPO_SLUG}"
        log_info "Or run: ./install.sh ${ACTION} --target other"
        record_status "other" "MANUAL_ACTION" "no claude/codex CLI found; run 'npx -y skills@latest add ${REPO_SLUG}' or '--target other'"
      fi
      ;;
    claude)
      handle_claude "$remote_ver"
      ;;
    codex)
      handle_codex "$remote_ver"
      ;;
    other)
      handle_other "$remote_ver"
      ;;
    all)
      log_warn "Note: Do not install both a native plugin AND skills.sh into the same agent (would duplicate skills)."
      handle_claude "$remote_ver"
      handle_codex "$remote_ver"
      handle_other "$remote_ver"
      ;;
  esac

  print_summary
  if [[ "$(compute_overall_status)" == "FAILED" ]]; then
    exit 1
  fi
}

main "$@"
