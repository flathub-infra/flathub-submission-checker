from datetime import timedelta
from unittest.mock import MagicMock

import pytest

from flathub_submission_checker.constants import LABEL_TOO_NEW
from flathub_submission_checker.history import (
    UpstreamHistory,
    assess_history,
    find_upstream_repo,
)
from flathub_submission_checker.validator import PRValidator
from tests.test_submission_checker import (
    CHECKLIST_DATE,
    make_client,
    make_fake_raw_pr,
)

OPENED = CHECKLIST_DATE
REPO = "submitter/foobar"


def history(
    *days_ago: int, login: str = "submitter", created_days_ago: int = 0
) -> UpstreamHistory:
    return UpstreamHistory(
        created_at=OPENED - timedelta(days=created_days_ago),
        commits=[(OPENED - timedelta(days=d), login) for d in days_ago],
        truncated=False,
    )


@pytest.mark.parametrize(
    ("manifest", "author", "appid", "expected"),
    [
        (
            "url: https://github.com/libsdl-org/SDL.git\n"
            "url: https://github.com/submitter/foobar.git",
            "submitter",
            "com.example.foobar",
            "submitter/foobar",
        ),
        (
            '"url": "https://github.com/libsdl-org/SDL",\n'
            '"url": "https://github.com/taara-apps/raag/archive/v1.tar.gz"',
            "someone",
            "io.github.taara_apps.Raag",
            "taara-apps/raag",
        ),
        ("url: https://github.com/libsdl-org/SDL.git", "someone", "com.a.b", None),
    ],
)
def test_find_upstream_repo(manifest, author, appid, expected):
    assert find_upstream_repo(manifest, author, appid) == expected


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
    ],
    ids=["new", "sustained", "burst-after-dormancy", "fresh-fork", "busy-truncated"],
)
def test_assess_history(upstream, flagged):
    hint = assess_history(REPO, upstream, "submitter", OPENED)
    assert hint is not None
    assert hint.flagged is flagged


class TestValidatorHistoryHint:
    def _client(self, labels: list[str] | None = None) -> MagicMock:
        raw_pr = make_fake_raw_pr(
            files=["com.example.foobar.json"],
            labels=labels,
            patches={
                "com.example.foobar.json": (
                    '+  "url": "https://github.com/submitter/foobar.git"'
                )
            },
        )
        client = make_client(fetch_pr=raw_pr)
        client.fetch_upstream_history.return_value = history(*range(10))
        return client

    def test_flagged_pr_is_recorded_without_labelling(self):
        client = self._client()
        validator = PRValidator(client, "flathub/flathub")

        assert validator.validate_pr(7378) is True
        client.fetch_upstream_history.assert_called_once_with(REPO, OPENED)
        assert [number for number, _ in validator.history_hints] == [7378]
        labels_added = [c.args[1:] for c in client.add_labels.call_args_list]
        assert all(LABEL_TOO_NEW not in labels for labels in labels_added)

    def test_too_new_pr_is_skipped(self):
        client = self._client(labels=[LABEL_TOO_NEW])
        validator = PRValidator(client, "flathub/flathub")

        assert validator.validate_pr(7378) is True
        client.fetch_upstream_history.assert_not_called()
        assert validator.history_hints == []
