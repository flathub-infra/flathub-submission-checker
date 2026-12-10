from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlparse

import yaml

from flathub_submission_checker.constants import (
    FORGEJO_HOSTS,
    GITHUB_BASE_URL,
    GITLAB_HOSTS,
    HISTORY_COMMENT,
    HISTORY_COMMENT_MARKER,
    HISTORY_MIN_DAYS,
    HISTORY_MIN_QUIET_WEEKS,
    HISTORY_QUIET_WINDOW_DAYS,
    HISTORY_RECENT_DAYS,
    HISTORY_RECENT_SHARE,
    JSON_COMMENT_RE,
)


@dataclass(frozen=True)
class Upstream:
    host: str
    path: str

    @property
    def url(self) -> str:
        return f"https://{self.host}/{self.path}"


@dataclass(frozen=True)
class UpstreamHistory:
    created_at: datetime
    commits: list[tuple[datetime, str | None]]
    truncated: bool


@dataclass(frozen=True)
class HistoryHint:
    repo: Upstream
    first_commit_days: int
    recent_share: float
    quiet_weeks: int
    partial: bool

    @property
    def young(self) -> bool:
        return self.first_commit_days < HISTORY_MIN_DAYS

    @property
    def burst(self) -> bool:
        return (
            not self.partial
            and self.recent_share >= HISTORY_RECENT_SHARE
            and self.quiet_weeks < HISTORY_MIN_QUIET_WEEKS
        )

    @property
    def flagged(self) -> bool:
        return self.young or self.burst


def find_upstream_repo(manifest_patches: dict[str, str], appid: str) -> Upstream | None:
    name, patch = next(
        ((n, p) for n, p in manifest_patches.items() if n.rsplit(".", 1)[0] == appid),
        ("", ""),
    )
    text = "\n".join(line[1:] for line in patch.splitlines() if line.startswith("+"))
    if name.endswith(".json"):
        text = JSON_COMMENT_RE.sub(
            lambda m: m[0] if m[0].startswith('"') else " ", text
        )
    try:
        manifest = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    modules = manifest.get("modules") if isinstance(manifest, dict) else None
    app = modules[-1] if isinstance(modules, list) and modules else None
    sources = app.get("sources") if isinstance(app, dict) else None
    urls = [s.get("url") for s in sources or [] if isinstance(s, dict)]
    url = urlparse(next((u for u in urls if isinstance(u, str)), ""))
    host = (url.hostname or "").lower()
    parts = [part for part in url.path.split("/") if part]
    if host in GITLAB_HOSTS:
        parts = parts[: parts.index("-")] if "-" in parts else parts
    elif host == "github.com" or host in FORGEJO_HOSTS:
        parts = parts[:2]
    else:
        return None
    if url.scheme != "https" or len(parts) < 2:
        return None
    return Upstream(host, "/".join(parts).removesuffix(".git"))


def assess_history(
    repo: Upstream, history: UpstreamHistory, author: str, opened_at: datetime
) -> HistoryHint | None:
    own_logins = {author.lower(), repo.path.partition("/")[0].lower()}
    dates = [
        date for date, login in history.commits if login and login.lower() in own_logins
    ] or [date for date, _ in history.commits]
    if not dates:
        return None

    first = min(dates)
    if history.truncated:
        first = min(first, history.created_at)
    ages = [(opened_at - date).days for date in dates]
    quiet_start, quiet_end = HISTORY_QUIET_WINDOW_DAYS
    quiet_weeks = {
        date.isocalendar()[:2]
        for date, age in zip(dates, ages, strict=True)
        if quiet_start < age <= quiet_end
    }
    return HistoryHint(
        repo=repo,
        first_commit_days=(opened_at - first).days,
        recent_share=sum(age <= HISTORY_RECENT_DAYS for age in ages) / len(ages),
        quiet_weeks=len(quiet_weeks),
        partial=history.truncated
        and (opened_at - min(date for date, _ in history.commits)).days < quiet_end,
    )


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def build_history_comment(hint: HistoryHint) -> str:
    opened = "this pull request was opened"
    details = []
    if hint.young:
        when = (
            "the day"
            if hint.first_commit_days == 0
            else f"{_plural(hint.first_commit_days, 'day')} before"
        )
        details.append(f"its first commit is from {when} {opened}")
        opened = "it"
    if hint.burst:
        share = "all" if hint.recent_share == 1 else f"{hint.recent_share:.0%}"
        activity = (
            "no activity"
            if hint.quiet_weeks == 0
            else f"activity in only {_plural(hint.quiet_weeks, 'week')}"
        )
        quiet_start, quiet_end = HISTORY_QUIET_WINDOW_DAYS
        details += [
            f"{share} of its commits are from the {HISTORY_RECENT_DAYS} days "
            f"before {opened}",
            f"it shows {activity} {quiet_start}-{quiet_end} days before it",
        ]
    *head, last = details
    body = HISTORY_COMMENT.format(
        repo=f"[{hint.repo.path}]({hint.repo.url})",
        details=f"{', '.join(head)}, and {last}" if head else last,
    )
    return f"{HISTORY_COMMENT_MARKER}\n{body}"


def format_history_summary(gh_repo: str, hints: list[tuple[int, HistoryHint]]) -> str:
    quiet_start, quiet_end = HISTORY_QUIET_WINDOW_DAYS
    lines = [
        "## Development history hints",
        "",
        "| PR | Upstream | First own commit | Own commits in last "
        f"{HISTORY_RECENT_DAYS} days | Active weeks {quiet_start}-{quiet_end} "
        "days before PR |",
        "|---|---|---|---|---|",
    ]
    for number, hint in hints:
        lines.append(
            f"| [#{number}]({GITHUB_BASE_URL}/{gh_repo}/pull/{number}) "
            f"| [{hint.repo.path}]({hint.repo.url}) "
            f"| {hint.first_commit_days} days before PR "
            f"| {hint.recent_share:.0%} | {hint.quiet_weeks} |"
        )
    return "\n".join(lines) + "\n"
