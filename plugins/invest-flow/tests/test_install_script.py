"""Unit tests for the root ./install.sh lightweight plugin installer."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]
INSTALL_SCRIPT = PROJECT_ROOT / "install.sh"
BASH_BIN = "/bin/bash" if Path("/bin/bash").is_file() else "bash"


def _write_executable(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _make_mock_claude(bin_dir: Path, state_file: Path, log_file: Path) -> None:
    """Create a stateful mock `claude` CLI backed by a JSON state file."""
    script = f"""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

state_path = Path({str(state_file)!r})
log_path = Path({str(log_file)!r})
args = sys.argv[1:]

state = json.loads(state_path.read_text(encoding="utf-8"))

def save():
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

def log_mutation():
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write("claude " + " ".join(args) + "\\n")

if args[:3] == ["plugin", "marketplace", "list"]:
    print(json.dumps(state.get("marketplaces", [])))
    sys.exit(0)

if args[:2] == ["plugin", "list"]:
    print(json.dumps(state.get("plugins", [])))
    sys.exit(0)

if args[:3] == ["plugin", "marketplace", "add"]:
    log_mutation()
    if state.get("fail_marketplace_add"):
        print("network error: unable to reach github.com", file=sys.stderr)
        sys.exit(1)
    source = args[3]
    mkts = state.setdefault("marketplaces", [])
    for m in mkts:
        if m["name"] == "investflow" and m["source"] != "github":
            print("Cannot add marketplace investflow: source conflict", file=sys.stderr)
            sys.exit(1)
    mkts = [m for m in mkts if m["name"] != "investflow"]
    mkts.append({{
        "name": "investflow",
        "source": "github",
        "repo": source,
        "installLocation": "/tmp/mock-claude/marketplaces/investflow",
    }})
    state["marketplaces"] = mkts
    save()
    sys.exit(0)

if args[:3] == ["plugin", "marketplace", "remove"]:
    log_mutation()
    name = args[3]
    state["marketplaces"] = [m for m in state.get("marketplaces", []) if m["name"] != name]
    # Claude Code uninstalls plugins belonging to a removed marketplace
    state["plugins"] = [p for p in state.get("plugins", []) if not p.get("id", "").endswith("@" + name)]
    save()
    sys.exit(0)

if args[:3] == ["plugin", "marketplace", "update"]:
    log_mutation()
    if state.get("fail_marketplace_update"):
        print("network timeout", file=sys.stderr)
        sys.exit(1)
    sys.exit(0)

if args[:2] == ["plugin", "install"]:
    log_mutation()
    pid = args[2]
    scope = "user"
    if "--scope" in args:
        scope = args[args.index("--scope") + 1]
    ver = state.get("available_version", "0.5.11")
    plgs = [p for p in state.get("plugins", []) if not (p["id"] == pid and p["scope"] == scope)]
    plgs.append({{"id": pid, "version": ver, "scope": scope, "enabled": True}})
    state["plugins"] = plgs
    save()
    sys.exit(0)

if args[:2] == ["plugin", "update"]:
    log_mutation()
    pid = args[2]
    scope = "local"
    if "--scope" in args:
        scope = args[args.index("--scope") + 1]
    new_ver = state.get("next_version", state.get("available_version", "0.5.11"))
    matched = False
    for p in state.get("plugins", []):
        if p["id"] == pid and p["scope"] == scope:
            p["version"] = new_ver
            matched = True
    if not matched:
        print(f"Plugin {{pid}} is not installed at scope {{scope}}", file=sys.stderr)
        sys.exit(1)
    save()
    sys.exit(0)

if args[:2] == ["plugin", "uninstall"]:
    log_mutation()
    pid = args[2]
    scope = "user"
    if "--scope" in args:
        scope = args[args.index("--scope") + 1]
    state["plugins"] = [p for p in state.get("plugins", []) if not (p["id"] == pid and p["scope"] == scope)]
    save()
    sys.exit(0)

print(f"unexpected mock claude args: {{args}}", file=sys.stderr)
sys.exit(2)
"""
    _write_executable(bin_dir / "claude", script)


def _make_mock_codex(bin_dir: Path, state_file: Path, log_file: Path) -> None:
    """Create a stateful mock `codex` CLI backed by a JSON state file."""
    script = f"""#!/usr/bin/env python3
import json, sys
from pathlib import Path

state_path = Path({str(state_file)!r})
log_path = Path({str(log_file)!r})
args = sys.argv[1:]

state = json.loads(state_path.read_text(encoding="utf-8"))

def save():
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

def log_mutation():
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write("codex " + " ".join(args) + "\\n")

if args == ["plugin", "marketplace", "--help"]:
    if state.get("legacy_cli_no_marketplace"):
        print("unrecognized subcommand 'marketplace'", file=sys.stderr)
        sys.exit(2)
    print("Usage: codex plugin marketplace <COMMAND>")
    sys.exit(0)

if args == ["plugin", "marketplace", "upgrade", "--help"]:
    if state.get("legacy_cli_no_upgrade"):
        print("unrecognized subcommand 'upgrade'", file=sys.stderr)
        sys.exit(2)
    print("Usage: codex plugin marketplace upgrade [NAME]")
    sys.exit(0)

if args[:3] == ["plugin", "marketplace", "list"]:
    print(json.dumps({{"marketplaces": state.get("marketplaces", [])}}))
    sys.exit(0)

if args[:2] == ["plugin", "list"]:
    mkt = None
    if "-m" in args:
        mkt = args[args.index("-m") + 1]
    installed = [
        p for p in state.get("plugins", [])
        if mkt is None or p.get("marketplaceName") == mkt
    ]
    print(json.dumps({{"installed": installed, "available": []}}))
    sys.exit(0)

if args[:3] == ["plugin", "marketplace", "add"]:
    log_mutation()
    if state.get("fail_marketplace_add"):
        print("git clone failed", file=sys.stderr)
        sys.exit(1)
    source = args[3]
    mkts = [m for m in state.get("marketplaces", []) if m["name"] != "investflow"]
    mkts.append({{
        "name": "investflow",
        "root": "/tmp/mock-codex/.tmp/marketplaces/investflow",
        "marketplaceSource": {{"sourceType": "git", "source": f"https://github.com/{{source}}.git"}},
    }})
    state["marketplaces"] = mkts
    save()
    sys.exit(0)

if args[:3] == ["plugin", "marketplace", "remove"]:
    log_mutation()
    name = args[3]
    state["marketplaces"] = [m for m in state.get("marketplaces", []) if m["name"] != name]
    # Claude Code uninstalls plugins belonging to a removed marketplace
    state["plugins"] = [p for p in state.get("plugins", []) if not p.get("id", "").endswith("@" + name)]
    save()
    sys.exit(0)

if args[:3] == ["plugin", "marketplace", "upgrade"]:
    log_mutation()
    if state.get("fail_marketplace_upgrade"):
        print("git fetch failed", file=sys.stderr)
        sys.exit(1)
    state["upgraded"] = True
    save()
    sys.exit(0)

if args[:2] == ["plugin", "add"]:
    log_mutation()
    pid = args[2]
    name, mkt = pid.split("@", 1)
    ver = state.get("next_version") if state.get("upgraded") and state.get("next_version") else state.get("available_version", "0.5.11")
    plgs = [p for p in state.get("plugins", []) if p["pluginId"] != pid]
    plgs.append({{"pluginId": pid, "name": name, "marketplaceName": mkt, "version": ver}})
    state["plugins"] = plgs
    save()
    sys.exit(0)

if args[:2] == ["plugin", "remove"]:
    log_mutation()
    pid = args[2]
    state["plugins"] = [p for p in state.get("plugins", []) if p["pluginId"] != pid]
    save()
    sys.exit(0)

print(f"unexpected mock codex args: {{args}}", file=sys.stderr)
sys.exit(2)
"""
    _write_executable(bin_dir / "codex", script)


def _make_mock_npx(bin_dir: Path, log_file: Path, fail: bool = False) -> None:
    script = f"""#!/usr/bin/env python3
import sys
from pathlib import Path

log_path = Path({str(log_file)!r})
args = sys.argv[1:]
with log_path.open("a", encoding="utf-8") as fh:
    fh.write("npx " + " ".join(args) + "\\n")
if {fail!r}:
    print("npm ERR! network error", file=sys.stderr)
    sys.exit(1)
print("mock npx ok")
"""
    _write_executable(bin_dir / "npx", script)


def _make_mock_curl(bin_dir: Path, body: str | None = None, exit_code: int = 0) -> None:
    script = f"""#!/usr/bin/env python3
import sys
if {exit_code} != 0:
    sys.exit({exit_code})
sys.stdout.write({(body or "")!r})
"""
    _write_executable(bin_dir / "curl", script)


class InstallScriptTests(unittest.TestCase):
    def _build_env(
        self,
        bin_dir: Path,
        home_dir: Path,
        include_system_path: bool = True,
        extra: dict[str, str] | None = None,
    ) -> dict[str, str]:
        env = {
            "HOME": str(home_dir),
            "CLAUDE_CONFIG_DIR": str(home_dir / ".claude"),
            "CODEX_HOME": str(home_dir / ".codex"),
            "LANG": "C",
            "LC_ALL": "C",
        }
        if include_system_path:
            # Keep /usr/bin and /bin for standard POSIX utils, plus python3's dir,
            # while shadowing claude/codex/npx/curl via bin_dir first.
            sys_paths = [str(bin_dir)]
            for candidate in ("/usr/bin", "/bin", str(Path(shutil.which("python3") or "/usr/bin/python3").parent)):
                if candidate not in sys_paths and Path(candidate).is_dir():
                    sys_paths.append(candidate)
            env["PATH"] = os.pathsep.join(sys_paths)
        else:
            env["PATH"] = str(bin_dir)
        if extra:
            env.update(extra)
        return env

    def _run_install(
        self,
        args: list[str],
        env: dict[str, str],
        script_path: Path = INSTALL_SCRIPT,
        cwd: Path = PROJECT_ROOT,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [BASH_BIN, str(script_path), *args],
            cwd=cwd,
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_bash_syntax_and_no_bash4_only_constructs(self) -> None:
        self.assertTrue(INSTALL_SCRIPT.is_file(), "install.sh must exist at repo root")
        self.assertTrue(
            os.access(INSTALL_SCRIPT, os.X_OK),
            "install.sh must be executable",
        )
        syntax = subprocess.run(
            [BASH_BIN, "-n", str(INSTALL_SCRIPT)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        content = INSTALL_SCRIPT.read_text(encoding="utf-8")
        # Strip inline Python heredocs before scanning for Bash 4+ syntax
        shell_only = re.sub(r"<<'PY'.*?\nPY\b", "", content, flags=re.DOTALL)
        forbidden_patterns = [
            (r"\bdeclare\s+-[a-zA-Z]*A", "declare -A (associative arrays)"),
            (r"\bdeclare\s+-[a-zA-Z]*n", "declare -n (namerefs)"),
            (r"\blocal\s+-[a-zA-Z]*n", "local -n (namerefs)"),
            (r"\bmapfile\b", "mapfile"),
            (r"\breadarray\b", "readarray"),
            (r"\$\{[A-Za-z_][A-Za-z0-9_]*,,\}", "${var,,} lowercase expansion"),
            (r"\$\{[A-Za-z_][A-Za-z0-9_]*\^\^\}", "${var^^} uppercase expansion"),
            (r"\|&", "|& pipe stderr shorthand"),
            (r"&>>", "&>> append redirect shorthand"),
        ]
        for pattern, label in forbidden_patterns:
            with self.subTest(construct=label):
                self.assertIsNone(
                    re.search(pattern, shell_only),
                    f"Bash 4+-only syntax detected in install.sh: {label}",
                )

    def test_dry_run_has_zero_side_effects(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            log_file = tmp_path / "mutations.log"
            claude_state = tmp_path / "claude.json"
            codex_state = tmp_path / "codex.json"
            claude_state.write_text(json.dumps({"marketplaces": [], "plugins": []}), encoding="utf-8")
            codex_state.write_text(json.dumps({"marketplaces": [], "plugins": []}), encoding="utf-8")

            _make_mock_claude(bin_dir, claude_state, log_file)
            _make_mock_codex(bin_dir, codex_state, log_file)
            _make_mock_npx(bin_dir, log_file)

            env = self._build_env(bin_dir, tmp_path / "home")
            for args in (
                ["--dry-run", "--target", "all"],
                ["update", "--dry-run", "--target", "all"],
                ["uninstall", "--dry-run", "--target", "all"],
            ):
                with self.subTest(args=args):
                    res = self._run_install(args, env)
                    self.assertEqual(res.returncode, 0, res.stderr)
                    self.assertIn("DRY_RUN: true", res.stdout)
                    self.assertIn("[dry-run]", res.stdout)
                    self.assertFalse(
                        log_file.exists(),
                        f"Dry run executed mutating commands: {log_file.read_text() if log_file.exists() else ''}",
                    )

    def test_in_repo_and_standalone_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            log_file = tmp_path / "mutations.log"
            claude_state = tmp_path / "claude.json"
            claude_state.write_text(json.dumps({"marketplaces": [], "plugins": []}), encoding="utf-8")
            _make_mock_claude(bin_dir, claude_state, log_file)

            env = self._build_env(bin_dir, tmp_path / "home")

            # In-repo mode
            in_repo = self._run_install(["--target", "claude", "--dry-run"], env)
            self.assertEqual(in_repo.returncode, 0, in_repo.stderr)
            self.assertIn("MODE: in-repo (local v", in_repo.stdout)

            # Standalone mode (script copied outside repo)
            standalone_dir = tmp_path / "outside"
            standalone_dir.mkdir()
            standalone_script = standalone_dir / "install.sh"
            shutil.copy2(INSTALL_SCRIPT, standalone_script)

            standalone = self._run_install(
                ["--target", "claude", "--dry-run"],
                env,
                script_path=standalone_script,
                cwd=standalone_dir,
            )
            self.assertEqual(standalone.returncode, 0, standalone.stderr)
            self.assertIn("MODE: standalone", standalone.stdout)
            self.assertIn("OVERALL: OK", standalone.stdout)

    def test_claude_install_update_check_uninstall_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            log_file = tmp_path / "mutations.log"
            claude_state = tmp_path / "claude.json"
            claude_state.write_text(
                json.dumps(
                    {
                        "marketplaces": [],
                        "plugins": [],
                        "available_version": "0.5.11",
                        "next_version": "0.6.0",
                    }
                ),
                encoding="utf-8",
            )
            _make_mock_claude(bin_dir, claude_state, log_file)
            _make_mock_curl(bin_dir, body='{"version": "0.6.0"}', exit_code=0)

            env = self._build_env(bin_dir, tmp_path / "home")

            # 1. Install (default --scope local)
            inst = self._run_install(["--target", "claude", "--yes"], env)
            self.assertEqual(inst.returncode, 0, inst.stderr)
            self.assertIn("TARGET claude: OK", inst.stdout)
            self.assertIn("scope=local", inst.stdout)
            self.assertIn("claude plugin marketplace add cryptowizard0/ai-investment-advisor", log_file.read_text())
            self.assertIn("claude plugin install invest-flow@investflow --scope local", log_file.read_text())

            # 2. Check (online: detects update 0.5.11 -> 0.6.0)
            chk = self._run_install(["--check", "--target", "claude"], env)
            self.assertEqual(chk.returncode, 0, chk.stderr)
            self.assertIn("installed=v0.5.11", chk.stdout)
            self.assertIn("remote=v0.6.0", chk.stdout)
            self.assertIn("update available", chk.stdout)

            # 3. Update (0.5.11 -> 0.6.0)
            upd = self._run_install(["--update", "--target", "claude", "--yes"], env)
            self.assertEqual(upd.returncode, 0, upd.stderr)
            self.assertIn("TARGET claude: UPDATED", upd.stdout)
            self.assertIn("v0.5.11 -> v0.6.0", upd.stdout)
            self.assertIn("OVERALL: UPDATED", upd.stdout)

            # 4. Check (offline degradation when curl fails)
            _make_mock_curl(bin_dir, body="", exit_code=7)
            chk_off = self._run_install(["check", "--target", "claude"], env)
            self.assertEqual(chk_off.returncode, 0, chk_off.stderr)
            self.assertIn("installed=v0.6.0", chk_off.stdout)
            self.assertIn("remote=unavailable(offline)", chk_off.stdout)
            self.assertIn("OVERALL: OK", chk_off.stdout)

            # 5. Uninstall
            uninst = self._run_install(["--uninstall", "--target", "claude"], env)
            self.assertEqual(uninst.returncode, 0, uninst.stderr)
            self.assertIn("TARGET claude: OK", uninst.stdout)
            self.assertIn("claude plugin uninstall invest-flow@investflow --scope local", log_file.read_text())

            # 6. Second uninstall is SKIPPED
            uninst2 = self._run_install(["uninstall", "--target", "claude"], env)
            self.assertEqual(uninst2.returncode, 0, uninst2.stderr)
            self.assertIn("TARGET claude: SKIPPED", uninst2.stdout)

    def test_claude_local_and_legacy_migration_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            log_file = tmp_path / "mutations.log"
            claude_state = tmp_path / "claude.json"
            claude_state.write_text(
                json.dumps(
                    {
                        "marketplaces": [
                            {
                                "name": "investflow-local",
                                "source": "directory",
                                "path": "/Users/dev/ai-investment-advisor",
                            }
                        ],
                        "plugins": [
                            {
                                "id": "invest-flow@investflow-local",
                                "version": "0.5.11",
                                "scope": "user",
                                "enabled": True,
                            }
                        ],
                        "available_version": "0.5.11",
                    }
                ),
                encoding="utf-8",
            )
            _make_mock_claude(bin_dir, claude_state, log_file)
            env = self._build_env(bin_dir, tmp_path / "home")

            # Without --migrate: refuses to mutate and asks for --migrate
            blocked = self._run_install(["install", "--target", "claude"], env)
            self.assertEqual(blocked.returncode, 0, blocked.stderr)
            self.assertIn("TARGET claude: MANUAL_ACTION", blocked.stdout)
            self.assertIn("OVERALL: MANUAL_ACTION", blocked.stdout)
            self.assertIn("--migrate", blocked.stderr)
            self.assertFalse(log_file.exists())

            # With --migrate: uninstalls legacy (at detected user scope), removes legacy marketplace, installs remote
            migrated = self._run_install(["install", "--target", "claude", "--scope", "local", "--migrate"], env)
            self.assertEqual(migrated.returncode, 0, migrated.stderr)
            self.assertIn("TARGET claude: UPDATED", migrated.stdout)
            mutations = log_file.read_text().splitlines()
            self.assertEqual(
                mutations,
                [
                    "claude plugin uninstall invest-flow@investflow-local --scope user",
                    "claude plugin marketplace remove investflow-local",
                    "claude plugin marketplace add cryptowizard0/ai-investment-advisor",
                    "claude plugin install invest-flow@investflow --scope local",
                ],
            )

    def test_claude_update_migrate_reinstalls_after_replacing_same_name_marketplace(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            log_file = tmp_path / "mutations.log"
            claude_state = tmp_path / "claude.json"
            claude_state.write_text(
                json.dumps(
                    {
                        "marketplaces": [
                            {
                                "name": "investflow",
                                "source": "directory",
                                "path": "/Users/dev/ai-investment-advisor",
                            }
                        ],
                        "plugins": [
                            {
                                "id": "invest-flow@investflow",
                                "version": "0.5.11",
                                "scope": "user",
                                "enabled": True,
                            }
                        ],
                        "available_version": "0.6.0",
                    }
                ),
                encoding="utf-8",
            )
            _make_mock_claude(bin_dir, claude_state, log_file)
            env = self._build_env(bin_dir, tmp_path / "home")

            res = self._run_install(["update", "--target", "claude", "--migrate"], env)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("TARGET claude: UPDATED", res.stdout)
            self.assertIn("v0.5.11 -> v0.6.0", res.stdout)
            self.assertEqual(
                log_file.read_text().splitlines(),
                [
                    "claude plugin marketplace remove investflow",
                    "claude plugin marketplace add cryptowizard0/ai-investment-advisor",
                    "claude plugin install invest-flow@investflow --scope user",
                ],
            )

    def test_claude_multi_scope_resolves_most_specific_installed_scope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            log_file = tmp_path / "mutations.log"
            claude_state = tmp_path / "claude.json"
            claude_state.write_text(
                json.dumps(
                    {
                        "marketplaces": [
                            {
                                "name": "investflow",
                                "source": "github",
                                "repo": "cryptowizard0/ai-investment-advisor",
                            }
                        ],
                        "plugins": [
                            {"id": "invest-flow@investflow", "version": "0.5.11", "scope": "user", "enabled": True},
                            {"id": "invest-flow@investflow", "version": "0.5.11", "scope": "project", "enabled": True},
                        ],
                        "available_version": "0.5.11",
                        "next_version": "0.6.0",
                    }
                ),
                encoding="utf-8",
            )
            _make_mock_claude(bin_dir, claude_state, log_file)
            env = self._build_env(bin_dir, tmp_path / "home")

            # Without --scope: selects `project` (project > user, avoiding absent `local`)
            upd = self._run_install(["update", "--target", "claude"], env)
            self.assertEqual(upd.returncode, 0, upd.stderr)
            self.assertIn("TARGET claude: UPDATED", upd.stdout)
            self.assertIn("scope=project", upd.stdout)
            self.assertIn("claude plugin update invest-flow@investflow --scope project", log_file.read_text())

            # Uninstall without --scope also picks `project` first, then next call picks `user`
            uninst1 = self._run_install(["uninstall", "--target", "claude"], env)
            self.assertEqual(uninst1.returncode, 0, uninst1.stderr)
            self.assertIn("claude plugin uninstall invest-flow@investflow --scope project", log_file.read_text())

            uninst2 = self._run_install(["uninstall", "--target", "claude"], env)
            self.assertEqual(uninst2.returncode, 0, uninst2.stderr)
            self.assertIn("claude plugin uninstall invest-flow@investflow --scope user", log_file.read_text())

    def test_claude_network_failure_prints_troubleshooting_and_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            log_file = tmp_path / "mutations.log"
            claude_state = tmp_path / "claude.json"
            claude_state.write_text(
                json.dumps({"marketplaces": [], "plugins": [], "fail_marketplace_add": True}),
                encoding="utf-8",
            )
            _make_mock_claude(bin_dir, claude_state, log_file)
            env = self._build_env(bin_dir, tmp_path / "home")

            res = self._run_install(["install", "--target", "claude"], env)
            self.assertEqual(res.returncode, 1)
            self.assertIn("TARGET claude: FAILED", res.stdout)
            self.assertIn("OVERALL: FAILED", res.stdout)
            self.assertIn("HTTPS_PROXY", res.stderr)
            self.assertIn("SSH", res.stderr)

    def test_codex_lifecycle_and_legacy_cli_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            log_file = tmp_path / "mutations.log"
            codex_state = tmp_path / "codex.json"

            # 1. Legacy Codex CLI without `codex plugin marketplace`
            codex_state.write_text(
                json.dumps({"legacy_cli_no_marketplace": True}),
                encoding="utf-8",
            )
            _make_mock_codex(bin_dir, codex_state, log_file)
            env = self._build_env(bin_dir, tmp_path / "home")

            legacy_res = self._run_install(["install", "--target", "codex"], env)
            self.assertEqual(legacy_res.returncode, 0, legacy_res.stderr)
            self.assertIn("TARGET codex: MANUAL_ACTION", legacy_res.stdout)
            self.assertIn("/plugins", legacy_res.stderr)

            # 2. Modern Codex CLI: install -> update -> check -> uninstall
            codex_state.write_text(
                json.dumps(
                    {
                        "marketplaces": [],
                        "plugins": [],
                        "available_version": "0.5.11",
                        "next_version": "0.6.0",
                    }
                ),
                encoding="utf-8",
            )
            inst = self._run_install(["install", "--target", "codex"], env)
            self.assertEqual(inst.returncode, 0, inst.stderr)
            self.assertIn("TARGET codex: OK", inst.stdout)
            self.assertIn("codex plugin marketplace add cryptowizard0/ai-investment-advisor", log_file.read_text())
            self.assertIn("codex plugin add invest-flow@investflow", log_file.read_text())

            upd = self._run_install(["update", "--target", "codex"], env)
            self.assertEqual(upd.returncode, 0, upd.stderr)
            self.assertIn("TARGET codex: UPDATED", upd.stdout)
            self.assertIn("v0.5.11 -> v0.6.0", upd.stdout)
            self.assertIn("codex plugin marketplace upgrade investflow", log_file.read_text())

            uninst = self._run_install(["uninstall", "--target", "codex"], env)
            self.assertEqual(uninst.returncode, 0, uninst.stderr)
            self.assertIn("TARGET codex: OK", uninst.stdout)
            self.assertIn("codex plugin remove invest-flow@investflow", log_file.read_text())

    def test_codex_migration_gate_and_missing_upgrade_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            log_file = tmp_path / "mutations.log"
            codex_state = tmp_path / "codex.json"
            codex_state.write_text(
                json.dumps(
                    {
                        "marketplaces": [
                            {
                                "name": "investflow-local",
                                "root": "/Users/dev/ai-investment-advisor",
                                "marketplaceSource": {
                                    "sourceType": "local",
                                    "source": "/Users/dev/ai-investment-advisor",
                                },
                            }
                        ],
                        "plugins": [
                            {
                                "pluginId": "invest-flow@investflow-local",
                                "name": "invest-flow",
                                "marketplaceName": "investflow-local",
                                "version": "0.5.11",
                            }
                        ],
                        "available_version": "0.5.11",
                    }
                ),
                encoding="utf-8",
            )
            _make_mock_codex(bin_dir, codex_state, log_file)
            _make_mock_curl(bin_dir, body='{"version": "0.6.0"}', exit_code=0)
            env = self._build_env(bin_dir, tmp_path / "home")

            # Without --migrate: blocked with MANUAL_ACTION
            blocked = self._run_install(["install", "--target", "codex"], env)
            self.assertEqual(blocked.returncode, 0, blocked.stderr)
            self.assertIn("TARGET codex: MANUAL_ACTION", blocked.stdout)
            self.assertFalse(log_file.exists())

            # With --migrate: removes legacy plugin & marketplace, adds remote
            migrated = self._run_install(["install", "--target", "codex", "--migrate"], env)
            self.assertEqual(migrated.returncode, 0, migrated.stderr)
            self.assertIn("TARGET codex: UPDATED", migrated.stdout)
            self.assertEqual(
                log_file.read_text().splitlines(),
                [
                    "codex plugin remove invest-flow@investflow-local",
                    "codex plugin marketplace remove investflow-local",
                    "codex plugin marketplace add cryptowizard0/ai-investment-advisor",
                    "codex plugin add invest-flow@investflow",
                ],
            )

            # Older Codex lacking `marketplace upgrade` reports MANUAL_ACTION on update
            state = json.loads(codex_state.read_text(encoding="utf-8"))
            state["legacy_cli_no_upgrade"] = True
            codex_state.write_text(json.dumps(state), encoding="utf-8")
            no_upg = self._run_install(["update", "--target", "codex"], env)
            self.assertEqual(no_upg.returncode, 0, no_upg.stderr)
            self.assertIn("TARGET codex: MANUAL_ACTION", no_upg.stdout)
            self.assertIn("0.6.0", no_upg.stdout)

    def test_other_target_and_auto_fallback_when_no_native_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            log_file = tmp_path / "mutations.log"
            _make_mock_npx(bin_dir, log_file)

            # Put only our bin_dir + standard system dirs (none of which have claude/codex)
            env = self._build_env(bin_dir, tmp_path / "home")

            # Auto with neither claude nor codex installed prints skills.sh guidance
            auto_res = self._run_install(["install", "--target", "auto"], env)
            self.assertEqual(auto_res.returncode, 0, auto_res.stderr)
            self.assertIn("TARGET other: MANUAL_ACTION", auto_res.stdout)
            self.assertIn("npx -y skills@latest add cryptowizard0/ai-investment-advisor", auto_res.stdout)

            # --target other install with --agent and --yes
            other_inst = self._run_install(
                ["install", "--target", "other", "--agent", "cursor", "--yes"],
                env,
            )
            self.assertEqual(other_inst.returncode, 0, other_inst.stderr)
            self.assertIn("TARGET other: OK", other_inst.stdout)
            self.assertIn(
                "npx -y skills@latest add cryptowizard0/ai-investment-advisor -a cursor -y",
                log_file.read_text(),
            )

            # --target other update --yes
            other_upd = self._run_install(["update", "--target", "other", "--yes"], env)
            self.assertEqual(other_upd.returncode, 0, other_upd.stderr)
            self.assertIn("TARGET other: UPDATED", other_upd.stdout)
            self.assertIn("npx -y skills@latest update -y", log_file.read_text())

            # --target other uninstall --yes does not auto-wipe skills
            other_uninst = self._run_install(["uninstall", "--target", "other", "--yes"], env)
            self.assertEqual(other_uninst.returncode, 0, other_uninst.stderr)
            self.assertIn("TARGET other: MANUAL_ACTION", other_uninst.stdout)

    def test_pure_shell_fallback_without_python3_or_jq(self) -> None:
        """Ensure JSON manifest validation & Claude file inspection work even without python3/jq."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()

            # Symlink only basic POSIX tools (deliberately omitting python3 and jq)
            for tool in ("awk", "sed", "grep", "head", "cat", "dirname", "pwd", "tr"):
                found = shutil.which(tool)
                if found:
                    (bin_dir / tool).symlink_to(found)

            home_dir = tmp_path / "home"
            plugins_dir = home_dir / ".claude" / "plugins"
            plugins_dir.mkdir(parents=True)
            (plugins_dir / "known_marketplaces.json").write_text(
                json.dumps(
                    {
                        "investflow": {
                            "source": {"source": "github", "repo": "cryptowizard0/ai-investment-advisor"},
                            "installLocation": "/tmp/mock",
                        }
                    }
                ),
                encoding="utf-8",
            )
            (plugins_dir / "installed_plugins.json").write_text(
                json.dumps(
                    {
                        "version": 2,
                        "plugins": {
                            "invest-flow@investflow": [
                                {"scope": "local", "version": "0.5.11"}
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )

            # Minimal bash-only mock claude that fails --json list so install.sh falls back to files
            _write_executable(
                bin_dir / "claude",
                "#!/bin/sh\nexit 1\n",
            )

            env = self._build_env(bin_dir, home_dir, include_system_path=False)
            res = self._run_install(["check", "--target", "claude"], env)
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertIn("MODE: in-repo (local v0.5.11)", res.stdout)
            self.assertIn("installed=v0.5.11", res.stdout)
            self.assertIn("OVERALL: OK", res.stdout)


if __name__ == "__main__":
    unittest.main()
