#!/usr/bin/env python3
"""
qualys_cleanup.py

A small wrapper around the `qualys_inventory` CLI you were calling in the shell
script. This file is intended to be readable by someone learning Python, so it
contains longer docstrings and comments explaining what each part does.

High-level flow:
- Build CLI commands that call `qualys_inventory` (using `poetry run` by default)
- Run three cleanup steps (delete old IP assets, uninstall cloud agents, delete stale)
- Capture stdout/stderr from each step
- Parse those outputs with simple heuristics to extract counts
- Print a human-readable summary and append a machine-readable JSON line to a log

Safety notes for learners:
- The script can run in --dry-run mode which should not perform destructive actions.
- Use --yes to auto-confirm prompts (this pipes a single 'y' to stdin). If the
  underlying CLI prompts differently, auto-confirm may not be sufficient.

Examples (from the directory that contains this script):

# Dry-run (safe):
# python3 qualys_cleanup.py --config ./quinv-commercial.ini --dry-run

# Confirmed execution (actual deletes) - be careful:
# python3 qualys_cleanup.py --config ./quinv-commercial.ini --yes

"""

from __future__ import annotations

# Standard library imports. These are safe to use and come with Python.
import argparse
import datetime
import json
import re
import subprocess
import sys
from typing import Dict, List, Tuple

# ----------------------
# Regular expressions used by the parser
# ----------------------
# Match simple IPv4 addresses in output text. This is a heuristic to find IPs.
IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
# Match lines like: "Purged hosts: 3" (case-insensitive)
PURGED_RE = re.compile(r"Purged hosts?:\s*(\d+)", re.IGNORECASE)
# Search for words that indicate an uninstall action occurred
UNINSTALLED_RE = re.compile(r"uninstall|uninstalled|removed", re.IGNORECASE)
# Search for words that indicate deletion occurred
DELETED_RE = re.compile(r"delete|deleted", re.IGNORECASE)


# ----------------------
# Helper: build the base command list
# ----------------------
def build_base_command(config_file: str, use_poetry: bool = True) -> List[str]:
    """
    Build and return the command prefix as a list suitable for subprocess.run.

    Why a list? subprocess.run accepts a list of arguments which avoids shell
    quoting problems. We prefer calling `poetry run python -m qualys_inventory`
    to match how you invoked the actions in the original shell script.

    Args:
        config_file: path to the qualys_inventory .ini config file
        use_poetry: if True, run the command under `poetry run` (default)

    Returns: list of command tokens
    """
    if use_poetry:
        return ["poetry", "run", "python", "-m", "qualys_inventory", "--config-file", config_file, "qualys"]
    else:
        # Use the current Python interpreter instead of poetry
        return [sys.executable, "-m", "qualys_inventory", "--config-file", config_file, "qualys"]


# ----------------------
# Helper: run a command and capture its output
# ----------------------
def run_command(cmd: List[str], auto_yes: bool = False) -> Tuple[int, str, str]:
    """
    Execute `cmd` and return (exitcode, stdout, stderr).

    If auto_yes is True we send a single 'y' followed by newline to stdin.
    This simulates piping `yes` or `echo y |` like in your shell script, but it
    only provides a single 'y' (some CLIs accept multiple prompts; adjust if needed).

    We capture stdout and stderr so the caller can both display and parse them.
    """
    try:
        if auto_yes:
            # text=True makes run() accept and return strings instead of bytes
            proc = subprocess.run(cmd, input="y\n", text=True, capture_output=True)
        else:
            proc = subprocess.run(cmd, text=True, capture_output=True)
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError as e:
        # If the command is not found (e.g., poetry not installed), return a 127-like code
        return 127, "", str(e)


# ----------------------
# Parsing the CLI output
# ----------------------
def parse_output_for_summary(stdout: str) -> Dict[str, int]:
    """
    Apply simple heuristics to extract counts and evidence from the CLI output.

    The parser is intentionally conservative and easy to read for learners:
      - counts lines returned
      - finds IPv4 addresses (counts and unique set)
      - sums up any explicit "Purged hosts: N" occurrences
      - counts occurrences of keywords like "delete"/"uninstall"

    This is not perfect parsing — for robust production code you'd have an
    explicit machine-readable output from the underlying tool (JSON, CSV, etc.)
    or a stricter text format to parse.
    """
    summary = {
        "lines": 0,
        "ip_addresses_found": 0,
        "unique_ip_addresses": 0,
        "purged_count_reported": 0,
        "deleted_words": 0,
        "uninstalled_words": 0,
    }

    if not stdout:
        return summary

    lines = stdout.splitlines()
    summary["lines"] = len(lines)

    ips = IP_RE.findall(stdout)
    summary["ip_addresses_found"] = len(ips)
    # Convert to set to count unique IPs found in the text
    summary["unique_ip_addresses"] = len(set(ips))

    # Find any explicit reported purged counts and sum them
    purged_numbers = [int(m) for m in PURGED_RE.findall(stdout)]
    summary["purged_count_reported"] = sum(purged_numbers)

    summary["deleted_words"] = len(DELETED_RE.findall(stdout))
    summary["uninstalled_words"] = len(UNINSTALLED_RE.findall(stdout))

    return summary


# ----------------------
# Helper to format a human + machine friendly report structure
# ----------------------
def human_report(title: str, rc: int, stdout: str, stderr: str) -> Dict[str, object]:
    """
    Create a small report dictionary for one step. This is useful for logging
    and for printing a human-readable summary.
    """
    parsed = parse_output_for_summary(stdout)
    report = {
        "title": title,
        "exit_code": rc,
        "parsed": parsed,
        # Keep a snippet of stdout/stderr for debugging in the JSON log
        "stdout_snippet": "\n".join(stdout.splitlines()[-20:]),
        "stderr_snippet": stderr.strip(),
    }
    return report


# ----------------------
# The main workflow that mirrors your shell script steps
# ----------------------
def run_workflow(
    config_file: str,
    filters: str | None,
    days_ip: int,
    days_agents: int,
    use_poetry: bool,
    dry_run: bool,
    auto_yes: bool,
) -> List[Dict[str, object]]:
    """
    Run the three cleanup steps and return a list of report dicts.

    Parameters mirror the flags you had in the shell script. Each step appends
    a report created by `human_report` which contains parsed counts and snippets.
    """
    base = build_base_command(config_file, use_poetry=use_poetry)

    reports: List[Dict[str, object]] = []

    # Step 1 — delete old IP tracked assets
    cmd_ip = base + ["delete-old-ip-tracked-assets", "--days", str(days_ip)]
    if filters:
        cmd_ip += ["--filters", filters]
    if dry_run:
        cmd_ip += ["--dry-run"]

    rc, out, err = run_command(cmd_ip, auto_yes=auto_yes)
    reports.append(human_report("delete-old-ip-tracked-assets", rc, out, err))

    # Step 2 — uninstall old cloud agents
    cmd_agents = base + ["uninstall-old-cloud-agents", "--days", str(days_agents)]
    if filters:
        cmd_agents += ["--filters", filters]
    if dry_run:
        cmd_agents += ["--dry-run"]

    rc, out, err = run_command(cmd_agents, auto_yes=auto_yes)
    reports.append(human_report("uninstall-old-cloud-agents", rc, out, err))

    # Step 3 — delete stale assets (mirrors your shell call with --no-dry-run)
    cmd_stale = base + ["delete-stale"]
    if dry_run:
        cmd_stale += ["--dry-run"]
    else:
        cmd_stale += ["--no-dry-run"]

    rc, out, err = run_command(cmd_stale, auto_yes=auto_yes)
    reports.append(human_report("delete-stale", rc, out, err))

    return reports


# ----------------------
# Logging helper: append a JSON line (timestamp + reports)
# ----------------------
def write_log(reports: List[Dict[str, object]], filepath: str) -> None:
    """
    Append a single JSON line to `filepath` that contains a timestamp and the
    list of reports. Each run adds one more JSON object per line which is
    convenient for simple logging and later processing with `jq` or Python.
    """
    with open(filepath, "a", encoding="utf-8") as f:
        data = {"timestamp": datetime.datetime.utcnow().isoformat(), "reports": reports}
        f.write(json.dumps(data) + "\n")


# ----------------------
# Entry point: parse args and run the workflow
# ----------------------
def main(argv: List[str] | None = None) -> int:
    """
    Parse command-line arguments and execute the cleanup workflow.

    The CLI mirrors the flags from your shell script but provides some safety
    (dry-run and a confirmation prompt unless --yes is used).
    """
    parser = argparse.ArgumentParser(description="Run qualys inventory cleanup steps and summarize the results.")
    parser.add_argument("--config", required=True, help="Path to qualys_inventory config (.ini) file")
    parser.add_argument("--filters", help="Filters string to pass to commands (XML Criteria in your script)")
    parser.add_argument("--days-ip", type=int, default=35, help="Days for old IP tracked assets (default 35)")
    parser.add_argument("--days-agents", type=int, default=5, help="Days for old cloud agents (default 5)")
    parser.add_argument("--no-poetry", dest="use_poetry", action="store_false", help="Call qualys_inventory with the current Python interpreter instead of poetry")
    parser.add_argument("--dry-run", action="store_true", help="Don't actually delete; run in dry-run mode")
    parser.add_argument("--yes", action="store_true", help="Auto-confirm prompts (same as piping 'y')")
    parser.add_argument("--log", default="qualys_cleanup.log", help="Log file to append JSON reports to")

    args = parser.parse_args(argv)

    # Interactive safety: show what will run and require confirmation (unless --yes)
    if not args.yes:
        print("About to run the cleanup workflow with the following settings:")
        print(f"  config: {args.config}")
        print(f"  filters: {args.filters}")
        print(f"  dry-run: {args.dry_run}")
        print(f"  use poetry: {args.use_poetry}")
        ok = input("Proceed? [y/N]: ")
        if ok.lower() != "y":
            print("Aborted by user.")
            return 2

    reports = run_workflow(
        config_file=args.config,
        filters=args.filters,
        days_ip=args.days_ip,
        days_agents=args.days_agents,
        use_poetry=args.use_poetry,
        dry_run=args.dry_run,
        auto_yes=args.yes,
    )

    # Print a readable summary for the human operator
    total_purged_explicit = 0
    total_unique_ips = 0
    total_deleted_words = 0
    total_uninstalled_words = 0

    print("\n=== Cleanup Summary ===")
    for r in reports:
        t = r["title"]
        p = r["parsed"]
        print(f"\nStep: {t}")
        print(f"  Exit code: {r['exit_code']}")
        print(f"  Lines returned: {p['lines']}")
        print(f"  IPs found in output: {p['ip_addresses_found']}")
        print(f"  Unique IPs found: {p['unique_ip_addresses']}")
        print(f"  Purged count (explicit in output): {p['purged_count_reported']}")
        print(f"  'delete' occurrences: {p['deleted_words']}, 'uninstall' occurrences: {p['uninstalled_words']}")

        total_purged_explicit += p['purged_count_reported']
        total_unique_ips += p['unique_ip_addresses']
        total_deleted_words += p['deleted_words']
        total_uninstalled_words += p['uninstalled_words']

    print("\n=== Totals ===")
    print(f"Total explicit purged count (sum of reported Purged hosts: values): {total_purged_explicit}")
    print(f"Total unique IPs discovered across outputs: {total_unique_ips}")
    print(f"Total 'delete' token occurrences: {total_deleted_words}")
    print(f"Total 'uninstall' token occurrences: {total_uninstalled_words}")

    # write machine-readable log (append mode) so each run adds one JSON object per line
    try:
        write_log(reports, args.log)
        print(f"\nWrote a JSON summary line to {args.log}")
    except Exception as e:
        # Don't crash the script if logging fails; report the error instead
        print(f"Failed to write log: {e}")

    return 0


if __name__ == "__main__":
    # Exit with the integer code returned by main()
    raise SystemExit(main())
