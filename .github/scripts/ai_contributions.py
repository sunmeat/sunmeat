#!/usr/bin/env python3
"""Incremental, evidence-based AI contributions across owned GitHub repositories."""
from __future__ import annotations

import gzip
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import codex_stats as legacy

OWNER = legacy.OWNER
STATE = Path(os.getenv("AI_STATS_STATE", ".github/ai-contributions-state.bin"))
KEY = os.getenv("AI_STATE_KEY", "")
AGENTS = {
    "codex": ("🤖 OpenAI Codex", {"codex", "openai codex", "openai-codex", "chatgpt-codex-connector", "codex-cli"}),
    "claude": ("🟠 Claude Code", {"claude", "claude code", "claude-code", "anthropic", "claude-code-action"}),
    "copilot": ("🟣 GitHub Copilot", {"copilot", "github copilot", "github-copilot", "copilot-swe-agent", "copilot-agent", "copilot-coding-agent", "copilot app"}),
    "cursor": ("⚡ Grok Build", {"cursor", "cursoragent", "cursor agent", "cursor-agent", "cursor cloud agent", "cursor-cloud-agent", "cursor-background-agent", "grok build", "grok-build", "grok-build-agent", "grok-build-cloud-agent", "grokbuild", "grokbuildagent"}),
    "google": ("💎 Google Antigravity", {"gemini", "gemini-cli", "gemini cli", "gemini code assist", "gemini-code-assist", "gemini-cli-action", "antigravity", "google antigravity", "google-antigravity", "antigravity-agent", "google-antigravity-agent"}),
}
EMAILS = {
    "codex": {"codex@openai.com", "codex@users.noreply.github.com"},
    "claude": {"noreply@anthropic.com", "claude@anthropic.com"},
    "copilot": {"copilot@github.com"},
    "cursor": {"cursoragent@cursor.com", "agent@cursor.com"},
    "google": {"gemini-code-assist@google.com", "gemini-cli@google.com"},
}
TRAILER = re.compile(r"(?im)^\s*(co-authored-by|ai-tool|made-with|generated-by|assisted-by|agent):\s*(.+?)\s*$")
GENERATED = re.compile(r"(?im)^\s*(?:🤖\s*)?(?:generated (?:with|by)|made with|created (?:with|by)|implemented (?:with|by))\s+([^\n]+)")
PREFIXES = {
    "codex": ("codex/", "openai-codex/"),
    "claude": ("claude/", "claude-code/"),
    "copilot": ("copilot/", "copilot-swe-agent/"),
    "cursor": ("cursor/", "cursor-agent/", "cursoragent/", "cursor-background-agent/", "grok-build/", "grokbuild/", "grok-build-agent/"),
    "google": ("gemini/", "gemini-cli/", "antigravity/", "google-antigravity/"),
}
PROFILE_AUTOMATION = re.compile(r"(?i)(?:update AI coding and GitHub stats|update AI contribution stats|update programming quote|update repo languages|update readme|update metrics|waka readme)")
UTC = timezone.utc
EPOCH = "1970-01-01T00:00:00Z"
# Owner-confirmed personal usage policy. Keep raw repository evidence in the ledger.
EXCLUDED_PERSONAL_AGENTS = {"copilot"} if OWNER.casefold() == "sunmeat" else set()


def stamp(value):
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def alias(value):
    return str(value or "").strip().lower().removesuffix("[bot]").strip()


def named(value):
    value = alias(value)
    return {key for key, (_, names) in AGENTS.items() if value in names}


def identity(login="", name="", email=""):
    result = named(login)
    email = str(email or "").strip().lower()
    if email.endswith("@users.noreply.github.com"):
        result |= named(email.split("@", 1)[0].split("+")[-1])
    for key, emails in EMAILS.items():
        if email in emails:
            result.add(key)
    # Exact names may appear in a Git co-author trailer; do not use arbitrary
    # substring matches (e.g. a human named Claude Smith).
    if alias(name) not in {"claude", "anthropic", "gemini", "jules", "antigravity"}:
        result |= named(name)
    return result


def marker_text(text):
    result = set()
    for kind, value in TRAILER.findall(text or ""):
        if kind.lower() == "co-authored-by":
            match = re.fullmatch(r"(.+?)\s*<([^>]+)>", value)
            if match:
                result |= identity(name=match[1], email=match[2])
        else:
            result |= named(value)
    for match in GENERATED.findall(text or ""):
        value = re.sub(r"^\[([^\]]+)\]\([^)]*\).*", r"\1", match)
        result |= named(value.strip(" ."))
    # Claude Code and Codex can add session trailers independently of co-authors.
    if re.search(r"(?im)^\s*Claude-Session:\s*https://claude\.ai/code/session_[\w-]+\s*$", text or ""):
        result.add("claude")
    if re.search(r"(?im)^\s*Codex-Session:\s*https://(?:chatgpt\.com|chat\.openai\.com)/codex/\S+\s*$", text or ""):
        result.add("codex")
    return result


def commit_agents(commit):
    result = set()
    raw = commit.get("commit") or {}
    for role in ("author", "committer"):
        git = raw.get(role) or {}
        result |= identity((commit.get(role) or {}).get("login"), git.get("name"), git.get("email"))
    result |= marker_text(raw.get("message"))
    return result


def pr_agents(pr):
    agents = identity((pr.get("user") or {}).get("login"))
    agents |= named((pr.get("performed_via_github_app") or {}).get("slug"))
    head = str((pr.get("head") or {}).get("ref") or "").lower()
    title = str(pr.get("title") or "")
    for key, prefixes in PREFIXES.items():
        if head.startswith(prefixes):
            agents.add(key)
    for label in pr.get("labels") or []:
        label_name = re.sub(r"^(?:ai|agent|ai-tool):\s*", "", str(label.get("name") or "").lower())
        agents |= named(label_name)
    match = re.match(r"^\[([^\]]+)\]|^([a-zA-Z -]+):", title)
    if match:
        agents |= named(match[1] or match[2])
    body = pr.get("body") or ""
    agents |= marker_text(body)
    if legacy.SOURCE.search(body):
        agents.add("codex")
    return agents


def pages(path, params=None):
    page = 1
    while True:
        batch = legacy.api(path, {**(params or {}), "per_page": 100, "page": page})
        if not isinstance(batch, list):
            raise RuntimeError("Unexpected GitHub list response")
        yield from batch
        if len(batch) < 100:
            return
        page += 1


def discover():
    # An encrypted ledger is mandatory for private repository metadata.
    # Never persist private identifiers, commit messages or content in plaintext.
    if KEY:
        try:
            return [r for r in pages("/user/repos", {"affiliation": "owner", "visibility": "all", "sort": "full_name"})
                    if (r.get("owner") or {}).get("login", "").lower() == OWNER.lower()], "token-accessible"
        except RuntimeError as exc:
            if not any(f"HTTP {status}" in str(exc) for status in (401, 403, 404)):
                raise
    return list(pages(f"/users/{quote(OWNER)}/repos", {"type": "owner", "sort": "full_name"})), "public-only"


def crypt(data, decrypt=False):
    command = ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-iter", "200000",
               "-salt", "-pass", "env:AI_STATE_KEY"]
    if decrypt:
        command += ["-d"]
    return subprocess.run(command, input=data, capture_output=True, check=True).stdout


def load_state():
    if not STATE.exists():
        return {"version": 2, "repos": {}, "last_sync": None}
    data = STATE.read_bytes()
    if data.startswith(b"Salted__"):
        if not KEY:
            raise RuntimeError("Encrypted history needs the original configured secret; refusing to reset.")
        data = crypt(data, True)
    obj = json.loads(gzip.decompress(data))
    if obj.get("version") == 1:
        # The old Google bucket mixed Jules and Gemini; rebuild once to exclude Jules.
        return {"version": 2, "repos": {}, "last_sync": None}
    if obj.get("version") != 2:
        raise RuntimeError("Unsupported state version; refusing to reset.")
    return obj


def save_state(state):
    data = gzip.compress(json.dumps(state, separators=(",", ":"), sort_keys=True).encode(), mtime=0)
    if KEY:
        data = crypt(data)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    temp = STATE.with_suffix(".tmp")
    temp.write_bytes(data)
    temp.replace(STATE)


def touch_commit(entry, commit, default=False, profile=False):
    raw = commit.get("commit") or {}
    message = raw.get("message") or ""
    author_login = alias((commit.get("author") or {}).get("login"))
    if profile and (author_login == "github-actions" or PROFILE_AUTOMATION.search(message)):
        return set()
    agents = commit_agents(commit)
    sha = commit.get("sha")
    when = (raw.get("author") or {}).get("date") or (raw.get("committer") or {}).get("date")
    if not sha or not when:
        return agents
    # Deduplicate within a repository, including commits found in multiple PRs
    # or also present on the default branch. Store all default branch commits,
    # but only marked PR-only commits (not unrelated unmarked branch activity).
    if default or agents or sha in entry["commits"]:
        record = entry["commits"].setdefault(sha, {"date": when, "agents": [], "default": False})
        record["agents"] = sorted(set(record["agents"]) | agents)
        record["default"] = record["default"] or default
    return agents


def pull_changes(base, cutoff):
    for pr in pages(base + "/pulls", {"state": "all", "sort": "updated", "direction": "desc"}):
        if cutoff and legacy.date(pr.get("updated_at")) < legacy.date(cutoff):
            return
        yield pr


def scan_prs(base, entry, cutoff, profile):
    for pr in pull_changes(base, cutoff):
        number = str(pr["number"])
        agents = pr_agents(pr)
        # A changed PR may have been opened years ago. Re-evaluate current
        # metadata and commit list, not just PRs created this week.
        count = 0
        for commit in pages(base + "/pulls/" + number + "/commits"):
            agents |= touch_commit(entry, commit, profile=profile)
            count += 1
        entry["prs"][number] = {
            "created": pr.get("created_at"), "merged": pr.get("merged_at"),
            "agents": sorted(agents), "limited": count >= 250,
        }


def branch_commits(base, entry, repo, profile):
    branch = repo.get("default_branch")
    if not branch:
        return
    params = {"sha": branch}
    # Don't attribute inherited pre-fork history to this account.
    if repo.get("fork") and repo.get("created_at"):
        params["since"] = repo["created_at"]
    try:
        latest = legacy.api(base + "/commits", {**params, "per_page": 1})
    except legacy.EmptyRepositoryError:
        entry["tip"] = None
        entry["branch"] = branch
        return
    if not latest:
        entry["tip"] = None
        entry["branch"] = branch
        return
    tip = latest[0]["sha"]
    previous = entry.get("tip") if entry.get("branch") == branch else None
    if previous == tip:
        return
    if previous:
        try:
            path = base + "/compare/" + previous + "..." + tip
            page = 1
            while True:
                response = legacy.api(path, {"per_page": 100, "page": page})
                if response.get("status") not in {"ahead", "identical"}:
                    previous = None
                    break
                batch = response["commits"]
                for commit in batch:
                    touch_commit(entry, commit, default=True, profile=profile)
                if len(batch) < 100:
                    break
                page += 1
        except RuntimeError as exc:
            if not any(f"HTTP {status}" in str(exc) for status in (404, 409, 422)):
                raise
            previous = None
    if not previous:
        for commit in pages(base + "/commits", params):
            touch_commit(entry, commit, default=True, profile=profile)
    entry["tip"] = tip
    entry["branch"] = branch


def changed_pr_repos(last):
    """Global updated-PR search catches label/merge changes without repo pushes."""
    if not last:
        return None
    cutoff = stamp(legacy.date(last) - timedelta(minutes=30))
    query = f"user:{OWNER} is:pr updated:>={cutoff}"
    result = set()
    for page in range(1, 11):
        response = legacy.api("/search/issues", {"q": query, "per_page": 100, "page": page, "sort": "updated", "order": "desc"})
        if response.get("incomplete_results") or response.get("total_count", 0) > 1000:
            return None
        items = response["items"]
        for item in items:
            result.add(item["repository_url"].rsplit("/", 1)[-1].lower())
        if len(items) < 100:
            return result
    return None


def seed_recent(state, repos, now):
    """Early direct-history scan; author-filtered API queries can miss Codex."""
    if state.get("last_sync") or state.get("recent_seed_done"):
        return
    cutoff = legacy.beginning_of_week(now)
    candidates = sorted(
        (repo for repo in repos if legacy.date(repo.get("pushed_at")) >= cutoff),
        key=lambda repo: repo.get("pushed_at") or "", reverse=True)
    completed = True
    for repo in candidates[:30]:
        if not repo.get("default_branch"):
            continue
        entry = state["repos"].setdefault(str(repo["id"]), {"commits": {}, "prs": {}})
        since = max(cutoff, legacy.date(repo.get("created_at"))) if repo.get("fork") else cutoff
        base = f"/repos/{quote(OWNER)}/{quote(repo['name'])}/commits"
        try:
            for commit in pages(base, {"sha": repo["default_branch"], "since": stamp(since)}):
                touch_commit(entry, commit, default=True, profile=repo["name"].casefold() == OWNER.casefold())
        except legacy.EmptyRepositoryError:
            continue
        except RuntimeError:
            completed = False
            break
    state["recent_seed_done"] = completed


def seed_search(state, repos):
    """Publish explicitly marked default-branch commits before full history completes."""
    if state.get("search_seed_done"):
        return
    by_name = {repo["name"].casefold(): repo for repo in repos}
    completed = True
    for term in ('"Co-authored-by"', '"Claude-Session"', '"Codex-Session"', '"AI-Tool"'):
        try:
            for page in range(1, 11):
                response = legacy.api("/search/commits", {
                    "q": f"user:{OWNER} {term}", "sort": "author-date",
                    "order": "desc", "per_page": 100, "page": page,
                })
                if response.get("incomplete_results"):
                    completed = False
                items = response.get("items", [])
                for commit in items:
                    remote = commit.get("repository") or {}
                    repo = by_name.get(str(remote.get("name", "")).casefold())
                    if not repo or (remote.get("owner") or {}).get("login", "").casefold() != OWNER.casefold():
                        continue
                    if str(remote.get("id")) != str(repo["id"]) or not commit_agents(commit):
                        continue
                    when = ((commit.get("commit") or {}).get("author") or {}).get("date")
                    if repo.get("fork") and repo.get("created_at") and when and legacy.date(when) < legacy.date(repo["created_at"]):
                        continue
                    entry = state["repos"].setdefault(str(repo["id"]), {"commits": {}, "prs": {}})
                    touch_commit(entry, commit, default=True, profile=repo["name"].casefold() == OWNER.casefold())
                if len(items) < 100:
                    break
        except RuntimeError:
            # Search is an optional fast path. The full history scan remains authoritative.
            completed = False
            break
    state["search_seed_done"] = completed


def scan(state, repos, now):
    initial = not state.get("last_sync")
    state.setdefault("first_scan", stamp(now))
    current = {str(repo["id"]) for repo in repos}
    for key in current:
        state["repos"].setdefault(key, {"commits": {}, "prs": {}})
    try:
        changed = changed_pr_repos(state.get("last_sync") or state["first_scan"])
    except RuntimeError:
        changed = None
    scanned = errors = 0
    deferred = False
    started = time.monotonic()
    # Active repositories first; publish useful partial results and persist progress
    # instead of keeping the profile stale until hundreds of histories finish.
    ordered = sorted(repos, key=lambda repo: (
        not bool(state["repos"][str(repo["id"])].get("checked")),
        repo.get("pushed_at") or ""), reverse=True)
    for repo in ordered:
        key = str(repo["id"])
        name = repo["name"]
        base = f"/repos/{quote(OWNER)}/{quote(name)}"
        profile = name.lower() == OWNER.lower()
        entry = state["repos"][key]
        previous = entry.get("checked")
        pushed = repo.get("pushed_at")
        needs_commits = not previous or entry.get("pushed") != pushed or entry.get("branch") != repo.get("default_branch")
        # Search outages must not starve the initial queue or repeatedly refresh
        # the same repositories; fall back to a rolling hourly PR check.
        fallback_due = changed is None and previous and legacy.date(previous) < now - timedelta(hours=1)
        needs_prs = (not previous or needs_commits or fallback_due or name.lower() in (changed or set())
                     or entry.get("updated") != repo.get("updated_at"))
        if not needs_commits and not needs_prs:
            continue
        if scanned >= 25 or time.monotonic() - started >= 150:
            deferred = True
            break
        try:
            if needs_commits:
                branch_commits(base, entry, repo, profile)
            if needs_prs:
                cutoff = stamp(legacy.date(previous) - timedelta(minutes=30)) if previous else None
                scan_prs(base, entry, cutoff, profile)
            entry.update({"checked": stamp(now), "pushed": pushed, "updated": repo.get("updated_at")})
            scanned += 1
        except (RuntimeError, OSError, ValueError, KeyError) as exc:
            errors += 1
            print("Repository scan failed; will retry. Error type: " + type(exc).__name__, file=sys.stderr)
            if any(f"HTTP {code}" in str(exc) for code in (403, 429)):
                deferred = True
                break
    state["last_partial_sync"] = stamp(now)
    if not errors and not deferred and all(state["repos"][key].get("checked") for key in current):
        state["last_sync"] = stamp(now)
    return current, scanned, errors, initial


def summarize(state, ids, since=None):
    stats = {key: {"commits": 0, "opened": 0, "merged": 0, "repos": 0} for key in AGENTS}
    totals = {"default": 0, "unmarked": 0, "marked": 0, "opened": 0, "merged": 0, "limited": 0}
    def in_period(when):
        return bool(when and (since is None or legacy.date(when) >= since))
    for rid in ids:
        entry = state["repos"][rid]
        seen = set()
        for commit in entry["commits"].values():
            if not in_period(commit["date"]):
                continue
            if commit["default"]:
                totals["default"] += 1
                if not (set(commit["agents"]) - EXCLUDED_PERSONAL_AGENTS):
                    totals["unmarked"] += 1
            if set(commit["agents"]) - EXCLUDED_PERSONAL_AGENTS:
                totals["marked"] += 1
            for agent in commit["agents"]:
                stats[agent]["commits"] += 1
                seen.add(agent)
        for pr in entry["prs"].values():
            opened, merged = in_period(pr["created"]), in_period(pr["merged"])
            totals["opened"] += int(opened)
            totals["merged"] += int(merged)
            totals["limited"] += int(pr["limited"] and (opened or merged))
            for agent in pr["agents"]:
                stats[agent]["opened"] += int(opened)
                stats[agent]["merged"] += int(merged)
                if opened or merged:
                    seen.add(agent)
        for agent in seen:
            stats[agent]["repos"] += 1
    return stats, totals


def render(state, ids, now, scope, scanned, errors):
    week = legacy.beginning_of_week(now)
    weekly, total_week = summarize(state, ids, week)
    lifetime, total_all = summarize(state, ids)
    initialized = sum(bool(state["repos"][key].get("checked")) for key in ids)
    partial = initialized < len(ids) or bool(errors) or state.get("last_sync") != state.get("last_partial_sync")
    def count(value):
        return ("≥ " + f"{value:,}") if partial and value else f"{value:,}"
    lines = [
        f"**{week:%d %b} – {now:%d %b %Y} (UTC)** · Week to date (Monday) · **All-time history**",
        "",
        "| AI coding agent | Marked commits (week / all) | PRs opened (week / all) | PRs merged (week / all) | Repos (all) |",
        "|:--|--:|--:|--:|--:|",
    ]
    for key, (title, _) in AGENTS.items():
        w, a = weekly[key], lifetime[key]
        if key in EXCLUDED_PERSONAL_AGENTS:
            lines.append(f"| {title} | **0** / 0 | 0 / 0 | 0 / 0 | 0 |")
            continue
        lines.append(f"| {title} | **{count(w['commits'])}** / {count(a['commits'])} | {count(w['opened'])} / {count(a['opened'])} | {count(w['merged'])} / {count(a['merged'])} | {count(a['repos'])} |")
    lines += [
        "",
        f"**GitHub activity this week:** {total_week['default']:,} default-branch commits · {total_week['opened']:,} PRs opened · {total_week['merged']:,} PRs merged.",
        f"**Attribution coverage:** {total_week['marked']:,} uniquely AI-marked commits (all-time: {total_all['marked']:,}) · {total_week['unmarked']:,} default-branch commits without an AI marker (unknown attribution).",
        f"**Repository coverage:** {initialized:,}/{len(ids):,} initialized · {scanned:,} refreshed this run · {scope}.",
    ]
    if partial:
        lines.append("**Partial results:** ≥ denotes a verified minimum; 0 means no matching contributions have been found so far and may change as indexing completes. Repository checkpoints are saved between scheduled runs.")
    if EXCLUDED_PERSONAL_AGENTS:
        lines.append("**Personal usage policy:** GitHub Copilot is excluded because the repository owner reports never using it. Repository co-author markers alone do not establish personal usage.")
    if OWNER.casefold() == "sunmeat" and lifetime["codex"]["commits"] < 3:
        lines.append("**Independently verified Codex history:** at least three commits dated 30 Nov 2026, across [Lens](https://github.com/sunmeat/lens/commits/main/) and [Forge](https://github.com/sunmeat/forge/commit/ae66118cb816fa540e43fbab03e0585f2e0db6da), may not yet be indexed above.")
    if errors:
        lines.append(f"**Incomplete scan:** {errors} repositories could not be refreshed. Counts are provisional; retry on the next scheduled run.")
    if total_all["limited"]:
        lines.append(f"**Coverage note:** {total_all['limited']} PRs reached GitHub's 250-commit listing limit; their commit attribution may be incomplete.")
    if state.get("last_sync"):
        refresh = legacy.date(state["last_sync"])
        lines.append(f"**Last successful data refresh:** {refresh:%d %b %Y, %H:%M:%S} UTC · {refresh.astimezone(ZoneInfo('Europe/Kyiv')):%d %b %Y, %H:%M:%S %Z} (Kyiv)")
    else:
        lines.append("**Initial history scan in progress.**")
    lines += ["", "<sub>Evidence: GitHub identities, exact author/co-author emails, explicit AI-Tool/Made-with trailers, agent branches, labels and generation signatures. Commits are deduplicated by repository and SHA, independently of PR counts; multi-agent records can appear in multiple rows. Week uses commit author dates and PR creation/merge dates in UTC. Includes default-branch history and commits from all PR states; pre-fork default-branch history and automated profile refresh commits are excluded. Direct commits on other branches without PRs, unmarked local/chat assistance, review-only bots and actual AI-written line counts cannot be measured here. All-time means observed history, including previously observed commits after a force-push. Private repository details are not displayed. Scheduled every five minutes.</sub>"]
    return "\n".join(lines)


def main():
    now = datetime.now(UTC)
    state = load_state()
    repos, scope = discover()
    if not repos:
        raise RuntimeError("No repositories discovered; refusing to replace statistics.")
    seed_recent(state, repos, now)
    seed_search(state, repos)
    ids, scanned, errors, _ = scan(state, repos, now)
    save_state(state)
    legacy.update(render(state, ids, datetime.now(UTC), scope, scanned, errors))
    print(f"Repositories: {len(ids)}; refreshed: {scanned}; errors: {errors}")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, subprocess.CalledProcessError) as exc:
        print("AI contribution refresh failed: " + type(exc).__name__, file=sys.stderr)
        sys.exit(1)
