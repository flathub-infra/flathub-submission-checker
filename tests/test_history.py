from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock

import pytest

from flathub_submission_checker import github_client
from flathub_submission_checker.constants import HISTORY_COMMENT_MARKER, LABEL_TOO_NEW
from flathub_submission_checker.github_client import PyGithubClient
from flathub_submission_checker.history import (
    Upstream,
    UpstreamHistory,
    assess_history,
    find_upstream_repo,
)
from flathub_submission_checker.validator import PRValidator
from tests.test_submission_checker import (
    CHECKLIST_DATE,
    FakeComment,
    FakeUser,
    make_client,
    make_fake_raw_pr,
)

OPENED = CHECKLIST_DATE
NEW_OPENED = PRValidator.HISTORY_COMMENT_CUTOFF_DATE + timedelta(days=1)
REPO = Upstream("github.com", "submitter/foobar")


def history(
    *days_ago: int,
    login: str = "submitter",
    created_days_ago: int = 0,
    opened: datetime = OPENED,
) -> UpstreamHistory:
    return UpstreamHistory(
        created_at=opened - timedelta(days=created_days_ago),
        commits=[(opened - timedelta(days=d), login) for d in days_ago],
        truncated=False,
    )


def manifest_patch(text: str) -> str:
    return "@@ -0,0 +1 @@\n" + "\n".join(f"+{line}" for line in text.splitlines())


@pytest.mark.parametrize(
    ("manifest", "expected"),
    [
        (
            "modules:\n"
            "  - name: foobar-cli\n"
            "    sources:\n"
            "      - url: https://github.com/submitter/foobar-cli.git\n"
            "  - name: foobar\n"
            "    sources:\n"
            "      - type: patch\n"
            "        path: fix.patch\n"
            "      - url: https://github.com/submitter/foobar.git\n",
            REPO,
        ),
        (
            "modules:\n"
            "  - name: foobar\n"
            "    sources:\n"
            "      - url: https://gitlab.gnome.org/World/apps/foobar/-/archive/v1/f.tgz\n",
            Upstream("gitlab.gnome.org", "World/apps/foobar"),
        ),
        (
            "modules:\n"
            "  - name: foobar\n"
            "    sources:\n"
            "      - url: https://codeberg.org/submitter/foobar/archive/v1.tar.gz\n",
            Upstream("codeberg.org", "submitter/foobar"),
        ),
        (
            "modules:\n"
            "  - name: adhan\n"
            "    sources:\n"
            "      - url: https://github.com/submitter/adhan.git\n"
            "  - name: foobar\n"
            "    sources:\n"
            "      - url: https://cdn.example.com/foobar-1.0.tar.gz\n",
            None,
        ),
        ("modules:\n  - foobar.json\n", None),
    ],
    ids=[
        "github-after-dependency",
        "gitlab-subgroup",
        "forgejo",
        "cdn",
        "include",
    ],
)
def test_find_upstream_repo(manifest, expected):
    patches = {
        "flathub.json": manifest_patch('{"only-arches": ["x86_64"]}'),
        "com.example.foobar.yml": manifest_patch(manifest),
    }
    assert find_upstream_repo(patches, "com.example.foobar") == expected


def test_find_upstream_repo_strips_json_comments():
    manifest = (
        "{\n"
        "  /* block\n     comment */\n"
        '  "cleanup": ["/lib/*/x", "/share/*"], // trailing\n'
        '  "modules": [{"name": "foobar", "sources": [\n'
        '    {"url": "https://github.com/submitter/foobar.git"} /* inline */\n'
        "  ]}]\n"
        "}\n"
    )
    patches = {"com.example.foobar.json": manifest_patch(manifest)}
    assert find_upstream_repo(patches, "com.example.foobar") == REPO


def test_forgejo_history_drops_commits_after_opening(monkeypatch):
    commits = [
        {
            "commit": {"committer": {"date": "2026-12-05T00:00:00Z"}},
            "author": {"login": "submitter"},
        },
        {"commit": {"committer": {"date": "2026-11-01T00:00:00Z"}}, "author": None},
    ]
    responses = iter(
        [{"created_at": "2025-01-01T00:00:00Z", "full_name": REPO.path}, commits]
    )
    monkeypatch.setattr(github_client, "_get_json", lambda *_: next(responses))

    result = PyGithubClient.__new__(PyGithubClient).fetch_upstream_history(
        Upstream("codeberg.org", REPO.path), datetime(2026, 12, 1, tzinfo=UTC)
    )

    assert result is not None
    assert result.commits == [(datetime(2026, 11, 1, tzinfo=UTC), None)]
    assert result.truncated is False


@pytest.mark.parametrize(
    ("upstream", "flagged"),
    [
        (history(*range(10)), True),
        (history(*range(0, 180, 7)), False),
        (history(300, 250, 200, *[d % 10 for d in range(20)]), True),
        (
            UpstreamHistory(
                created_at=OPENED - timedelta(days=3),
                commits=[
                    *history(3, 2, 1).commits,
                    *history(*range(10, 700, 5), login="upstream-dev").commits,
                ],
                truncated=False,
            ),
            True,
        ),
        (
            UpstreamHistory(
                created_at=OPENED - timedelta(days=400),
                commits=history(*[d % 40 for d in range(500)]).commits,
                truncated=True,
            ),
            False,
        ),
        (
            UpstreamHistory(
                created_at=OPENED - timedelta(days=3650),
                commits=history(*[d % 3 for d in range(500)]).commits,
                truncated=True,
            ),
            False,
        ),
    ],
    ids=[
        "new",
        "sustained",
        "burst-after-dormancy",
        "fresh-fork",
        "busy-truncated",
        "short-truncated-sample",
    ],
)
def test_assess_history(upstream, flagged):
    hint = assess_history(REPO, upstream, "submitter", OPENED)
    assert hint is not None
    assert hint.flagged is flagged


class TestValidatorHistoryHint:
    def _client(
        self,
        labels: list[str] | None = None,
        opened: datetime = OPENED,
        comments: list[FakeComment] | None = None,
    ) -> MagicMock:
        raw_pr = make_fake_raw_pr(
            files=["com.example.foobar.json"],
            labels=labels,
            created_at=opened,
            comments=comments,
            patches={
                "com.example.foobar.json": manifest_patch(
                    '{"modules": [{"name": "foobar", "sources": '
                    '[{"url": "https://github.com/submitter/foobar.git"}]}]}'
                )
            },
        )
        client = make_client(fetch_pr=raw_pr)
        client.fetch_upstream_history.return_value = history(*range(10), opened=opened)
        return client

    @staticmethod
    def _history_comments(client: MagicMock) -> list[str]:
        return [
            c.args[1]
            for c in client.post_comment.call_args_list
            if HISTORY_COMMENT_MARKER in c.args[1]
        ]

    def test_flagged_pr_is_recorded_without_labelling(self):
        client = self._client()
        validator = PRValidator(client, "flathub/flathub")

        assert validator.validate_pr(7378) is True
        client.fetch_upstream_history.assert_called_once_with(REPO, OPENED)
        assert [number for number, _ in validator.history_hints] == [7378]
        labels_added = [c.args[1:] for c in client.add_labels.call_args_list]
        assert all(LABEL_TOO_NEW not in labels for labels in labels_added)
        assert self._history_comments(client) == []

    def test_spam_closed_pr_is_still_recorded(self):
        client = self._client(opened=NEW_OPENED)
        client.fetch_pull_request.return_value.body = ""
        validator = PRValidator(client, "flathub/flathub")

        assert validator.validate_pr(7378) is True
        client.close_pr.assert_called_once_with(7378)
        assert len(self._history_comments(client)) == 1
        assert [number for number, _ in validator.history_hints] == [7378]

    def test_flagged_new_pr_gets_history_comment(self):
        client = self._client(opened=NEW_OPENED)

        assert PRValidator(client, "flathub/flathub").validate_pr(7378) is True
        assert len(self._history_comments(client)) == 1

    def test_history_comment_is_not_repeated(self):
        bot = FakeUser(login="github-actions[bot]")
        client = self._client(
            opened=NEW_OPENED,
            comments=[FakeComment(body=f"{HISTORY_COMMENT_MARKER}\nold", user=bot)],
        )

        assert PRValidator(client, "flathub/flathub").validate_pr(7378) is True
        client.fetch_upstream_history.assert_not_called()
        assert self._history_comments(client) == []

    def test_too_new_pr_is_skipped(self):
        client = self._client(labels=[LABEL_TOO_NEW])
        validator = PRValidator(client, "flathub/flathub")

        assert validator.validate_pr(7378) is True
        client.fetch_upstream_history.assert_not_called()
        assert validator.history_hints == []
