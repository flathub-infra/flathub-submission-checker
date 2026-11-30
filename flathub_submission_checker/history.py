from dataclasses import dataclass
from datetime import datetime

from flathub_submission_checker.constants import (
    GITHUB_BASE_URL,
    GITHUB_REPO_URL_RE,
    HISTORY_MIN_DAYS,
    HISTORY_MIN_QUIET_WEEKS,
    HISTORY_QUIET_WINDOW_DAYS,
    HISTORY_RECENT_DAYS,
    HISTORY_RECENT_SHARE,
)


@dataclass(frozen=True)
class UpstreamHistory:
    created_at: datetime
    commits: list[tuple[datetime, str | None]]
    truncated: bool


@dataclass(frozen=True)
class HistoryHint:
    repo: str
    first_commit_days: int
    recent_share: float
    quiet_weeks: int

    @property
    def flagged(self) -> bool:
        return self.first_commit_days < HISTORY_MIN_DAYS or (
            self.recent_share >= HISTORY_RECENT_SHARE
            and self.quiet_weeks < HISTORY_MIN_QUIET_WEEKS
        )


def _normalize(value: str) -> str:
    return value.lower().replace("-", "").replace("_", "")


def find_upstream_repo(manifest_text: str, author: str, appid: str) -> str | None:
    components = {_normalize(c) for c in appid.split(".")}
    repos = [
        (owner, name.removesuffix(".git"))
        for owner, name in GITHUB_REPO_URL_RE.findall(manifest_text)
    ]
    for owner, name in repos:
        if owner.lower() == author.lower():
            return f"{owner}/{name}"
    for owner, name in repos:
        if _normalize(owner) in components or _normalize(name) in components:
            return f"{owner}/{name}"
    return None


def assess_history(
    repo: str, history: UpstreamHistory, author: str, opened_at: datetime
) -> HistoryHint | None:
    own_logins = {author.lower(), repo.partition("/")[0].lower()}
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
    )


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
            f"| [{hint.repo}]({GITHUB_BASE_URL}/{hint.repo}) "
            f"| {hint.first_commit_days} days before PR "
            f"| {hint.recent_share:.0%} | {hint.quiet_weeks} |"
        )
    return "\n".join(lines) + "\n"
