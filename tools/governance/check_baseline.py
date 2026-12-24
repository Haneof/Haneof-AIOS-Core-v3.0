#!/usr/bin/env python3
"""AIOS 基线漂移检查器 (M2)。

用途：把 governance/baseline.json 里钉住的实现基线变成 CI 强制检查，
防止「任务书声明 pinned baseline，但 main 上继续长代码」的漂移。

退出码：
  0 = 无漂移 / 漂移已被授权
  1 = 检测到未授权漂移或未授权凭证

用法：
  python tools/governance/check_baseline.py --repo . --baseline governance/baseline.json
  python tools/governance/check_baseline.py --repo . --head HEAD --json report.json
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

SECRET_PATTERNS = [
    ("openai_like_key", re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}")),
    ("nvidia_nim_key", re.compile(r"\bnvapi-[A-Za-z0-9_\-]{16,}")),
]

TRAILER_RE = re.compile(r"^Authorized-Task:\s*(\S+)\s*$", re.MULTILINE)


SCOPE_PATH_RE = re.compile(
    r"(?<![A-Za-z0-9_.-])("
    r"(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+(?:\.[A-Za-z0-9_.-]+)?/?"
    r"|[A-Za-z0-9_.-]+\.(?:py|toml|yml|yaml|json|md|txt)"
    r")"
)
EXACT_SCOPE_PATTERNS = (
    re.compile(r"Exact protected implementation scope[^:]*:\s*(.*)", re.IGNORECASE),
    re.compile(r"Exact scope:\s*(.*)", re.IGNORECASE),
    re.compile(r"exactly two protected files:\s*(.*)", re.IGNORECASE),
)
PROTECTED_SCOPE_PATTERNS = (
    re.compile(r"Protected paths?(?: are limited to| is limited to|:)\s*(.*)", re.IGNORECASE),
    re.compile(r"Protected-path scope(?: is limited to|:)\s*(.*)", re.IGNORECASE),
)
GENERAL_SCOPE_PATTERNS = (
    re.compile(r"Scope is limited to\s*(.*)", re.IGNORECASE),
    re.compile(r"\bScope:\s*(.*)", re.IGNORECASE),
    re.compile(r"修复范围(?:限定为|:)\s*(.*)"),
)


def _scope_paths_from_text(text: str, patterns: tuple[re.Pattern[str], ...]) -> set[str]:
    paths: set[str] = set()
    for line in text.splitlines():
        for pattern in patterns:
            match = pattern.search(line)
            if match is None:
                continue
            value = re.split(
                r"\b(?:out of scope|explicitly excluded|remain unchanged)\b",
                match.group(1),
                maxsplit=1,
                flags=re.IGNORECASE,
            )[0]
            for path_match in SCOPE_PATH_RE.finditer(value):
                path = path_match.group(1).strip().rstrip(".,;:)]}")
                if path:
                    paths.add(path)
            break
    return paths


def _task_board_sections(board_text: str, task_id: str) -> list[str]:
    headings = list(re.finditer(r"(?m)^##\s+.*$", board_text))
    if not headings:
        return [board_text] if task_id in board_text else []
    sections: list[str] = []
    for index, heading in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(board_text)
        section = board_text[heading.start():end]
        if task_id in section:
            sections.append(section)
    return sections


def load_task_file_scopes(repo: Path, baseline: dict, registered_tasks: set[str]) -> dict[str, set[str]]:
    """Load explicit dispatch scopes; task registration alone grants no file authority."""
    scopes: dict[str, set[str]] = {}
    raw_scopes = baseline.get("task_scopes", {})
    if isinstance(raw_scopes, dict):
        for task_id, declared in raw_scopes.items():
            if task_id not in registered_tasks:
                continue
            values = [declared] if isinstance(declared, str) else declared
            if not isinstance(values, list):
                continue
            clean = {
                str(value).strip().strip(chr(96)).rstrip(".,;:)]}")
                for value in values
                if isinstance(value, str) and str(value).strip()
            }
            if clean:
                scopes[task_id] = clean
    try:
        board_text = (repo / "governance" / "AIOS_SINGLE_WINDOW_TASK_BOARD.md").read_text(encoding="utf-8")
    except OSError:
        board_text = ""
    notes = baseline.get("notes", [])
    if not isinstance(notes, list):
        notes = []
    for task_id in registered_tasks:
        if task_id in scopes:
            continue
        sources = [note for note in notes if isinstance(note, str) and task_id in note]
        sources.extend(_task_board_sections(board_text, task_id))
        for patterns in (EXACT_SCOPE_PATTERNS, PROTECTED_SCOPE_PATTERNS, GENERAL_SCOPE_PATTERNS):
            extracted: set[str] = set()
            for source in sources:
                extracted.update(_scope_paths_from_text(source, patterns))
            if extracted:
                scopes[task_id] = extracted
                break
    return scopes


def _task_scope_allows(path: str, declared_paths: set[str]) -> bool:
    return any(path.startswith(scope) if scope.endswith("/") else path == scope for scope in declared_paths)




def run_git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def changed_files(repo: Path, base: str, head: str) -> list[str]:
    out = run_git(repo, "diff", "--name-only", f"{base}..{head}")
    return [line.strip() for line in out.splitlines() if line.strip()]


def commits_in_range(repo: Path, base: str, head: str) -> list[tuple[str, str, list[str]]]:
    """返回区间内每个提交的 ``(sha, body, files)``。

    ``files`` 是该提交实际触碰的路径（逐提交粒度），用于逐提交+逐路径授权，
    防止「区间内某个提交带了 trailer，却放行另一个没带 trailer 的提交所改的路径」。
    merge commit 或 shallow graft 点的 diff-tree 可能拿不到文件，容错为空列表。
    """
    out = run_git(repo, "log", "--format=%H%x1f%B%x1e", f"{base}..{head}")
    commits: list[tuple[str, str, list[str]]] = []
    for chunk in out.split("\x1e"):
        chunk = chunk.strip()
        if not chunk:
            continue
        sha, _, body = chunk.partition("\x1f")
        sha = sha.strip()
        if not sha:
            continue
        files: list[str] = []
        try:
            files_out = run_git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", sha)
            files = [f.strip() for f in files_out.splitlines() if f.strip()]
        except RuntimeError:
            pass
        commits.append((sha, body, files))
    return commits


def match_prefix(path: str, prefixes: list[str]) -> str | None:
    for prefix in prefixes:
        if prefix.endswith("/"):
            if path.startswith(prefix):
                return prefix
        elif path == prefix:
            return prefix
    return None


def load_allowlist(baseline: dict) -> list[dict]:
    """``secret_allowlist``: ``[{file, pattern, note}]``。

    命中即放行。用于登记 owner 明确授权的硬编码凭证例外（例如 owner 要求写死
    进代码的 NVIDIA NIM key），把「盲区放行」变成「有据可查的显式例外」。
    """
    return [e for e in baseline.get("secret_allowlist", []) if isinstance(e, dict)]


def is_allowlisted(path: str, pattern_name: str, allowlist: list[dict]) -> bool:
    for entry in allowlist:
        if entry.get("file") == path and entry.get("pattern") == pattern_name:
            return True
    return False


def scan_secrets(
    repo: Path,
    files: list[str],
    head: str,
    scan_prefixes: list[str],
    allowlist: list[dict],
) -> list[dict]:
    findings: list[dict] = []
    for path in files:
        if match_prefix(path, scan_prefixes) is None:
            continue
        try:
            blob = run_git(repo, "show", f"{head}:{path}")
        except RuntimeError:
            continue
        for lineno, line in enumerate(blob.splitlines(), start=1):
            for name, pattern in SECRET_PATTERNS:
                if pattern.search(line) and not is_allowlisted(path, name, allowlist):
                    findings.append({"file": path, "line": lineno, "pattern": name})
    return findings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", default=".", help="仓库根目录")
    parser.add_argument("--baseline", default="governance/baseline.json")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--json", dest="json_out", default=None)
    args = parser.parse_args()

    repo = Path(args.repo).resolve()
    baseline_path = (repo / args.baseline).resolve()
    if not baseline_path.is_file():
        print(f"[FAIL] baseline not found: {baseline_path}")
        return 1

    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    pinned = baseline["pinned_sha"]
    task_id = baseline["task_id"]
    # `task_id` 可为字符串或列表：多个授权任务并行（含 stacked 分支）时登记全部。
    expected_tasks = {task_id} if isinstance(task_id, str) else set(task_id)
    protected = baseline.get("protected_paths", [])
    scan_prefixes = baseline.get("secret_scan_paths", [])
    require_trailer = baseline.get("require_trailer", True)
    allowlist = load_allowlist(baseline)

    files = changed_files(repo, pinned, args.head)
    commits = commits_in_range(repo, pinned, args.head)

    task_file_scopes = load_task_file_scopes(repo, baseline, expected_tasks)
    unauthorized: list[dict] = []
    authorized_details: list[dict] = []
    governance_only: list[str] = []
    registered_tasks_found: set[str] = set()
    protected_paths_seen: set[str] = set()

    # Validate every commit/path pair independently; no trailer can cross-authorize commits.
    for commit_sha, body, commit_files in commits:
        commit_tasks = sorted(set(TRAILER_RE.findall(body)))
        registered_commit_tasks = [task_id for task_id in commit_tasks if task_id in expected_tasks]
        registered_tasks_found.update(registered_commit_tasks)
        for path in sorted(set(commit_files)):
            if match_prefix(path, protected) is None:
                continue
            protected_paths_seen.add(path)
            entry = {"commit_sha": commit_sha, "file": path, "task_ids": commit_tasks, "reason": None}
            if not require_trailer:
                authorized_details.append(entry)
                continue
            if not commit_tasks:
                entry["reason"] = "missing Authorized-Task trailer on this commit"
                unauthorized.append(entry)
                continue
            if not registered_commit_tasks:
                entry["reason"] = "commit trailer contains no task ID registered in baseline.task_id"
                unauthorized.append(entry)
                continue
            matching_tasks = [
                task_id for task_id in registered_commit_tasks
                if _task_scope_allows(path, task_file_scopes.get(task_id, set()))
            ]
            if matching_tasks:
                entry["authorized_task"] = matching_tasks[0]
                authorized_details.append(entry)
                continue
            missing_scope = [task_id for task_id in registered_commit_tasks if not task_file_scopes.get(task_id)]
            if missing_scope:
                entry["reason"] = (
                    "registered task has no explicit file scope (fail-closed): " + ", ".join(missing_scope)
                )
                entry["missing_scope_tasks"] = missing_scope
            else:
                entry["reason"] = "changed path is outside every registered trailer task's declared file scope"
                entry["declared_task_scopes"] = {
                    task_id: sorted(task_file_scopes[task_id]) for task_id in registered_commit_tasks
                }
            unauthorized.append(entry)

    for path in files:
        if match_prefix(path, protected) is None:
            governance_only.append(path)
        elif path not in protected_paths_seen:
            unauthorized.append({
                "commit_sha": None, "file": path, "task_ids": [],
                "reason": "no per-commit file metadata found for protected path (fail-closed)",
            })
    authorized_paths = sorted({entry["file"] for entry in authorized_details})
    authorized_tasks = sorted(registered_tasks_found)

    secrets = scan_secrets(repo, files, args.head, scan_prefixes, allowlist)

    report = {
        "pinned_sha": pinned,
        "head": run_git(repo, "rev-parse", args.head).strip(),
        "expected_task": task_id,
        "authorized_tasks_found": sorted(authorized_tasks),
        "total_changed_files": len(files),
        "governance_only_changes": len(governance_only),
        "authorized_protected_changes": authorized_paths,
        "authorized_protected_change_details": authorized_details,
        "unauthorized_protected_changes": unauthorized,
        "task_file_scopes": {task_id: sorted(paths) for task_id, paths in sorted(task_file_scopes.items())},
        "secret_findings": secrets,
        "verdict": "PASS" if not unauthorized and not secrets else "FAIL",
    }

    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print("=" * 68)
    print("AIOS BASELINE DRIFT CHECK")
    print("=" * 68)
    print(f"pinned_sha        : {pinned}")
    print(f"head              : {report['head']}")
    print(f"expected task     : {task_id}")
    print(f"tasks found       : {authorized_tasks or '(none)'}")
    print(f"scoped tasks      : {sorted(task_file_scopes) or '(none)'}")
    print(f"changed files     : {len(files)} (governance-only: {len(governance_only)})")
    print(
        f"protected commit/path changes : {len(authorized_details) + len(unauthorized)} "
        f"(authorized: {len(authorized_details)})"
    )
    print("-" * 68)

    if unauthorized:
        print("[FAIL] 未授权的受保护路径变更：")
        for entry in unauthorized:
            commit_label = (entry["commit_sha"] or "UNKNOWN")[:12]
            print(f"  - {commit_label} {entry['file']}  ({entry['reason']})")
    else:
        print("[OK] 受保护路径无未授权变更")

    if secrets:
        print("[FAIL] 未授权凭证模式命中：")
        for item in secrets:
            print(f"  - {item['file']}:{item['line']}  ({item['pattern']})")
    else:
        print("[OK] 未发现未授权凭证模式")

    print("-" * 68)
    print(f"VERDICT: {report['verdict']}")
    print("=" * 68)
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
