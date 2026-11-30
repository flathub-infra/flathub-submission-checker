from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

import pytest

from flathub_submission_checker import parsing
from flathub_submission_checker.constants import (
    BUILD_START_COMMENT_PARTIAL,
    BUILD_SUCCESS_COMMENT,
    CHECKLIST_ITEMS,
    COMMENT_FOOTER,
    DOMAIN_COMMENT_PARTIAL,
    LABEL_AWAITING_CHANGES,
    LABEL_AWAITING_REVIEW,
    LABEL_BLOCKED,
    LABEL_LEAVE_OPEN,
    LABEL_PR_CHECK_BLOCKED,
    LABEL_REVIEWED_WAITING,
    LABEL_WORK_IN_PROGRESS,
    REVIEW_COMMENT_PARTIAL,
    SPAM_CLOSE_COMMENT,
)
from flathub_submission_checker.github_client import (
    PyGithubClient,
    ReviewState,
    has_pending_changes,
)
from flathub_submission_checker.models import PRContext, has_master_commit
from flathub_submission_checker.parsing import (
    _role_checklist_matches,
    checklist_fully_checked,
    checklist_matches_template,
    count_unchecked_relevant_items,
    get_appid_from_pr_title,
    has_missing_video,
    parse_checklist,
)
from flathub_submission_checker.validation import (
    build_domain_comment,
    build_review_comment,
    get_domain,
    is_appid_addon,
    is_considered_spam,
    validate_pr_structure,
)
from flathub_submission_checker.validator import (
    PRValidator,
    should_demote_to_awaiting_changes,
    should_mark_awaiting_review,
    should_post_domain_comment,
    should_promote_to_awaiting_review,
    should_start_build,
)

ROLE_LINE = (
    "I am an _(please keep whichever is applicable and remove the rest)_ "
    "author/developer/upstream contributor to the project."
)

CHECKLIST_DATE = datetime(2026, 9, 9, tzinfo=UTC)

NON_ROLE_ITEMS = """\
- [x] Please describe the application briefly.
- [x] Please attach a video showcasing the application on Linux using the Flatpak.
      https://example.com/demo-video.mp4
- [x] The Flatpak ID follows all the rules listed in the requirements.
- [x] I have read and followed all the submission requirements and the Submission guide.
  - [x] The application has a meaningful development history, evidence of real-world use, and a clear commitment to ongoing maintenance, as required by the development history requirements.
  - [x] I have disclosed any AI-generated material included in the application or its Flathub packaging, as required by the Generative AI policy. **Affected parts and approximate extent:** None
  - [x] I have not used AI tools or agents to generate or automate this submission pull request or its review interactions.
"""


def checklist_body(role_line: str = ROLE_LINE, unchecked: int = 0) -> str:
    lines = [*NON_ROLE_ITEMS.strip().split("\n")]
    checklist_line_indices = [i for i, line in enumerate(lines) if "[x]" in line]
    for idx in checklist_line_indices[:unchecked]:
        lines[idx] = lines[idx].replace("[x]", "[ ]", 1)
    lines.append(f"- [x] {role_line}")
    return "\n".join(lines) + "\n"


FULL_CHECKLIST_BODY = checklist_body()
PARTIAL_CHECKLIST_BODY = checklist_body(unchecked=1)
MISSING_ITEM_CHECKLIST_BODY = NON_ROLE_ITEMS
NO_CHECKLIST_BODY = "Just a plain PR description with no checklist at all."
LEGACY_CHECKLIST_BODY = """\
- [x] Please describe the application briefly.
- [x] Please attach a video showcasing the application on Linux using the Flatpak.
      https://example.com/demo-video.mp4
- [x] The Flatpak ID follows all the rules listed in the requirements.
- [x] I have read and followed all the submission requirements and the Submission guide.
- [x] I am the author/developer/upstream contributor to the project.
"""
PR_10111_CHECKLIST_BODY = """\
- [x] Please describe the application briefly.
- [x] Please attach a video showcasing the application on Linux using the Flatpak.
https://github.com/user-attachments/assets/9f827b16-c627-4f47-8067-4ac0a108fcad
  - [x] The Flatpak ID follows all the rules listed in the requirements.
  - [x] I have read and followed all the submission requirements and the Submission guide.
  - [x] The application has a meaningful development history, evidence of real-world use, and a clear commitment to ongoing maintenance, as required by the development history requirements.
  - [x] I have disclosed any AI-generated material included in the application or its Flathub packaging, as required by the Generative AI policy. Affected parts and approximate extent: None
  - [x] I have not used AI tools or agents to generate or automate this submission pull request or its review interactions.
  - [x] **I am an author/developer/upstream contributor to the project.**
"""

VALID_FILES = [
    ".github/workflows/update_sources.yaml",
    "com.example.foobar.json",
    "cargo-sources.json",
]


@dataclass
class FakeUser:
    login: str


@dataclass
class FakeComment:
    body: str
    user: FakeUser


@dataclass
class FakeCommitInner:
    email: str
    message: str

    @property
    def author(self):
        return self

    @property
    def commit(self):
        return self


@dataclass
class FakeRawCommit:
    _commit: FakeCommitInner

    @property
    def commit(self):
        return self._commit


@dataclass
class FakeLabel:
    name: str


@dataclass
class FakeFile:
    filename: str
    patch: str | None = None


@dataclass
class FakeRawPR:
    number: int
    title: str | None
    body: str | None
    draft: bool
    created_at: datetime | None
    _comments: list[FakeComment] = field(default_factory=list)
    _files: list[FakeFile] = field(default_factory=list)
    _labels: list[FakeLabel] = field(default_factory=list)
    _commits: list[FakeRawCommit] = field(default_factory=list)
    user: FakeUser = field(default_factory=lambda: FakeUser(login="submitter"))

    def get_issue_comments(self):
        return self._comments

    def get_files(self):
        return self._files

    def get_labels(self):
        return self._labels

    def get_commits(self):
        return self._commits


def make_pr_context(
    number: int = 7378,
    title: str = "Add com.example.foobar",
    body: str = FULL_CHECKLIST_BODY,
    is_draft: bool = False,
    files: list[str] | None = None,
    labels: set[str] | None = None,
    comment_lines: list[str] | None = None,
    has_master_commit_: bool = False,
    created_at: datetime | None = CHECKLIST_DATE,
) -> PRContext:
    return PRContext(
        number=number,
        title=title,
        body=body,
        is_draft=is_draft,
        files=files if files is not None else list(VALID_FILES),
        labels=labels if labels is not None else set(),
        created_at=created_at,
        comment_lines=comment_lines if comment_lines is not None else [],
        has_master_commit=has_master_commit_,
    )


def make_fake_raw_pr(
    number: int = 7378,
    title: str = "Add com.example.foobar",
    body: str = FULL_CHECKLIST_BODY,
    draft: bool = False,
    comments: list[FakeComment] | None = None,
    files: list[str] | None = None,
    labels: list[str] | None = None,
    commits: list[FakeRawCommit] | None = None,
    created_at: datetime | None = CHECKLIST_DATE,
    patches: dict[str, str] | None = None,
) -> FakeRawPR:
    return FakeRawPR(
        number=number,
        title=title,
        body=body,
        draft=draft,
        created_at=created_at,
        _comments=[FakeComment(body=c.body, user=c.user) for c in (comments or [])],
        _files=[
            FakeFile(filename=f, patch=(patches or {}).get(f))
            for f in (files or VALID_FILES)
        ],
        _labels=[FakeLabel(name=n) for n in (labels or [])],
        _commits=commits or [],
    )


def make_client(
    fetch_pr=None,
    unresolved_threads: int = 0,
    changes_pending: bool = False,
    add_labels_ok: bool = True,
    remove_labels_ok: bool = True,
    post_comment_ok: bool = True,
    close_pr_ok: bool = True,
    pr_numbers: list[int] | None = None,
) -> MagicMock:
    client = MagicMock()
    client.fetch_pull_request.return_value = fetch_pr
    client.fetch_review_state.return_value = ReviewState(
        unresolved_threads=unresolved_threads,
        changes_pending=changes_pending,
    )
    client.add_labels.return_value = add_labels_ok
    client.remove_labels.return_value = remove_labels_ok
    client.post_comment.return_value = post_comment_ok
    client.close_pr.return_value = close_pr_ok
    client.has_human_reopened.return_value = False
    client.fetch_pr_numbers.return_value = pr_numbers if pr_numbers is not None else []
    client.fetch_upstream_history.return_value = None
    return client


class TestAppIdFromTitle:
    @pytest.mark.parametrize(
        ("title", "expected"),
        [
            ("Add com.example.App", "com.example.App"),
            ("Add org.example.some.App", "org.example.some.App"),
            ("ADD com.example.App", "com.example.App"),
            ("add com.example.App", "com.example.App"),
            ("Update com.example.App", None),
            ("Add com.example", None),
            ("Add 1com.example.App", None),
            ("Add com.my-app.Foo", "com.my-app.Foo"),
            ("Add com.example.My_App", "com.example.My_App"),
        ],
    )
    def test_extracts_or_rejects(self, title, expected):
        assert get_appid_from_pr_title(title) == expected


class TestGetDomain:
    @pytest.mark.parametrize(
        ("appid", "expected"),
        [
            ("com.example.foobar", "example.com"),
            ("com.github.someuser.App", None),
            ("com.gitlab.someuser.App", None),
            ("io.github.someuser.App", None),
            ("com.example.App.BaseApp", None),
            ("com.example.addon.Something", None),
            ("com.example.extension.Something", None),
            ("com.example.plugin.Something", None),
            ("org.freedesktop.Platform.GL.default", None),
            ("org.kde.Platform.SomeThing", None),
            ("page.codeberg.someuser.App", "someuser.codeberg.page"),
            ("io.sourceforge.myproject.App", "myproject.sourceforge.io"),
            ("org.kde.Kate", None),
            ("org.gnome.TextEditor", None),
        ],
    )
    def test_derives_or_excludes(self, appid, expected):
        assert get_domain(appid) == expected

    def test_underscored_name_demangled(self):
        domain = get_domain("com._example.App")
        assert domain is not None
        assert "example" in domain


class TestIsAppidAddon:
    def test_none_is_not_addon(self):
        assert is_appid_addon(None) is False

    def test_too_few_components_is_not_addon(self):
        assert is_appid_addon("com.foo") is False

    def test_addon_component_detected(self):
        assert is_appid_addon("org.freedesktop.Sdk.Extension.foobar") is True

    def test_non_addon_component_not_detected(self):
        assert is_appid_addon("com.example.foobar") is False


class TestParseChecklist:
    @pytest.mark.parametrize(
        ("line", "expected"),
        [
            (" - [x] Do something", (True, "Do something")),
            ("\t+ [X] Do another", (True, "Do another")),
            ("  * [ ] Skip this", (False, "Skip this")),
        ],
    )
    def test_parses_markers_and_indentation(self, line, expected):
        assert parse_checklist(f"{line}\n") == [expected]

    def test_empty_body_returns_empty_list(self):
        assert parse_checklist(NO_CHECKLIST_BODY) == []

    def test_full_checklist_body(self):
        result = parse_checklist(FULL_CHECKLIST_BODY)
        assert len(result) == 8
        assert all(checked for checked, _ in result)

    def test_partial_checklist_body(self):
        result = parse_checklist(PARTIAL_CHECKLIST_BODY)
        assert [checked for checked, _ in result] == [
            False,
            True,
            True,
            True,
            True,
            True,
            True,
            True,
        ]

    def test_pr_10111_checklist_is_complete_and_valid(self):
        checklist = parse_checklist(PR_10111_CHECKLIST_BODY)
        assert len(checklist) == 8
        assert checklist_fully_checked(checklist, CHECKLIST_DATE) is True
        assert (
            is_considered_spam(
                checklist,
                ["uk._92li.lingyicute.ComputeSec.yml"],
                PR_10111_CHECKLIST_BODY,
                set(),
                "uk._92li.lingyicute.ComputeSec",
                CHECKLIST_DATE,
            )[0]
            is False
        )
        assert (
            validate_pr_structure(
                make_pr_context(
                    body=PR_10111_CHECKLIST_BODY,
                    files=["uk._92li.lingyicute.ComputeSec.yml"],
                ),
                checklist,
                "uk._92li.lingyicute.ComputeSec",
            ).is_valid
            is True
        )


class TestChecklistMatchesTemplate:
    def test_full_checklist_matches(self):
        assert (
            checklist_matches_template(
                parse_checklist(FULL_CHECKLIST_BODY), CHECKLIST_DATE
            )
            is True
        )

    def test_partial_checklist_still_matches_template(self):
        assert (
            checklist_matches_template(
                parse_checklist(PARTIAL_CHECKLIST_BODY), CHECKLIST_DATE
            )
            is True
        )

    def test_unrelated_body_does_not_match(self):
        checklist = parse_checklist("- [x] Some random item\n- [x] Another item\n")
        assert checklist_matches_template(checklist, CHECKLIST_DATE) is False

    @pytest.mark.parametrize("missing_item", [item for item, _ in CHECKLIST_ITEMS])
    def test_missing_item_fails_even_with_duplicate(self, missing_item):
        items = [item for item, _ in CHECKLIST_ITEMS]
        checklist = [(True, item) for item in items if item != missing_item]
        checklist.extend(
            [
                (True, next(item for item in items if item != missing_item)),
                (True, ROLE_LINE),
            ]
        )
        assert checklist_matches_template(checklist, CHECKLIST_DATE) is False

    def test_normalizes_inline_emphasis(self):
        body = FULL_CHECKLIST_BODY.replace(
            "Please describe the application briefly.",
            "*PLEASE   DESCRIBE* the `application` briefly.",
        )
        assert checklist_matches_template(parse_checklist(body), CHECKLIST_DATE) is True

    @pytest.mark.parametrize(
        ("role_line", "expected"),
        [
            ("I am the author/developer/upstream contributor to the project.", True),
            ("I am an author to the project.", True),
            ("I am a developer to the project.", True),
            ("I am an upstream contributor to the project.", True),
            (
                "If not, I contacted upstream developers about this submission. Link: https://example.com/1",
                True,
            ),
            ("I am a contributor to the project, occasionally.", True),
            ("I am the developer of the project", True),
            ("I am the maintainer to the project.", True),
            ("I am an author to the codebase.", True),
            ("I am the original author of this application.", True),
        ],
    )
    def test_role_line_variants(self, role_line, expected):
        assert _role_checklist_matches(role_line) is expected


class TestChecklistFullyChecked:
    def test_all_checked_returns_true(self):
        assert (
            checklist_fully_checked(
                parse_checklist(FULL_CHECKLIST_BODY), CHECKLIST_DATE
            )
            is True
        )

    def test_one_unchecked_returns_false(self):
        assert (
            checklist_fully_checked(
                parse_checklist(PARTIAL_CHECKLIST_BODY), CHECKLIST_DATE
            )
            is False
        )

    def test_missing_role_item_returns_false(self):
        checklist = parse_checklist(MISSING_ITEM_CHECKLIST_BODY)
        assert checklist_fully_checked(checklist, CHECKLIST_DATE) is False

    def test_extra_unchecked_item_returns_false(self):
        body = f"{FULL_CHECKLIST_BODY}- [ ] Extra item\n"
        assert checklist_fully_checked(parse_checklist(body), CHECKLIST_DATE) is False

    def test_extra_checked_item_returns_true(self):
        body = f"{FULL_CHECKLIST_BODY}- [x] Extra item\n"
        assert checklist_fully_checked(parse_checklist(body), CHECKLIST_DATE) is True

    def test_empty_checklist_returns_false(self):
        assert (
            checklist_fully_checked(parse_checklist(NO_CHECKLIST_BODY), CHECKLIST_DATE)
            is False
        )


class TestCountUncheckedRelevantItems:
    def test_fully_checked_has_zero_unchecked(self):
        assert (
            count_unchecked_relevant_items(
                parse_checklist(FULL_CHECKLIST_BODY), CHECKLIST_DATE
            )
            == 0
        )

    @pytest.mark.parametrize("unchecked", [1, 2])
    def test_unchecked_count_matches_input(self, unchecked):
        assert (
            count_unchecked_relevant_items(
                parse_checklist(checklist_body(unchecked=unchecked)), CHECKLIST_DATE
            )
            == unchecked
        )


class TestIsConsideredSpam:
    def test_valid_submission_is_not_spam(self):
        assert (
            is_considered_spam(
                parse_checklist(FULL_CHECKLIST_BODY),
                VALID_FILES,
                FULL_CHECKLIST_BODY,
                set(),
                "com.example.foobar",
                CHECKLIST_DATE,
            )[0]
            is False
        )

    def test_all_files_in_subdirectory_is_spam(self):
        body = FULL_CHECKLIST_BODY
        assert (
            is_considered_spam(
                parse_checklist(body),
                ["some/nested/file.json", "another/nested/file.yaml"],
                body,
                set(),
                "com.example.foobar",
                CHECKLIST_DATE,
            )[0]
            is True
        )

    def test_missing_checklist_template_is_spam(self):
        assert (
            is_considered_spam(
                parse_checklist(NO_CHECKLIST_BODY),
                VALID_FILES,
                NO_CHECKLIST_BODY,
                set(),
                "com.example.foobar",
                CHECKLIST_DATE,
            )[0]
            is True
        )

    def test_incomplete_checklist_template_is_spam(self):
        assert (
            is_considered_spam(
                parse_checklist(MISSING_ITEM_CHECKLIST_BODY),
                VALID_FILES,
                MISSING_ITEM_CHECKLIST_BODY,
                set(),
                "com.example.foobar",
                CHECKLIST_DATE,
            )[0]
            is True
        )

    @pytest.mark.parametrize("unchecked", [2, 3])
    def test_too_many_unchecked_items_is_spam(self, unchecked):
        lines = checklist_body().splitlines()
        non_video_indices = [
            index
            for index, line in enumerate(lines)
            if "[x]" in line and "video" not in line
        ]
        for index in non_video_indices[:unchecked]:
            lines[index] = lines[index].replace("[x]", "[ ]", 1)
        body = "\n".join(lines) + "\n"
        assert (
            is_considered_spam(
                parse_checklist(body),
                VALID_FILES,
                body,
                set(),
                "com.example.foobar",
                CHECKLIST_DATE,
            )[0]
            is True
        )

    def test_one_unchecked_item_is_not_spam(self):
        body = checklist_body(unchecked=1)
        assert (
            is_considered_spam(
                parse_checklist(body),
                VALID_FILES,
                body,
                set(),
                "com.example.foobar",
                CHECKLIST_DATE,
            )[0]
            is False
        )

    def test_missing_video_is_spam(self):
        body = FULL_CHECKLIST_BODY.replace(
            "      https://example.com/demo-video.mp4\n", ""
        )
        assert (
            is_considered_spam(
                parse_checklist(body),
                VALID_FILES,
                body,
                set(),
                "com.example.foobar",
                CHECKLIST_DATE,
            )[0]
            is True
        )

    @pytest.mark.parametrize(
        ("labels", "appid"),
        [
            ({"migrate-app-id"}, "com.example.foobar"),
            (set(), "org.freedesktop.Sdk.Extension.foobar"),
        ],
    )
    def test_video_requirement_exemptions_are_not_spam(self, labels, appid):
        body = FULL_CHECKLIST_BODY.replace(
            "      https://example.com/demo-video.mp4\n", ""
        )
        assert (
            is_considered_spam(
                parse_checklist(body), VALID_FILES, body, labels, appid, CHECKLIST_DATE
            )[0]
            is False
        )


class TestDateAwareChecklist:
    def test_legacy_checklist_before_cutoff_passes(self):
        created_at = datetime(2026, 9, 8, 23, 59, 59, tzinfo=UTC)
        checklist = parse_checklist(LEGACY_CHECKLIST_BODY)
        assert checklist_matches_template(checklist, created_at) is True
        assert checklist_fully_checked(checklist, created_at) is True
        assert (
            is_considered_spam(
                checklist,
                VALID_FILES,
                LEGACY_CHECKLIST_BODY,
                set(),
                "com.example.foobar",
                created_at,
            )[0]
            is False
        )
        assert (
            validate_pr_structure(
                make_pr_context(
                    body=LEGACY_CHECKLIST_BODY,
                    created_at=created_at,
                ),
                checklist,
                "com.example.foobar",
            ).is_valid
            is True
        )

        client = make_client(
            fetch_pr=make_fake_raw_pr(
                body=LEGACY_CHECKLIST_BODY,
                created_at=created_at,
            )
        )
        assert PRValidator(client, "flathub/flathub").validate_pr(7378) is True
        client.close_pr.assert_not_called()
        client.add_labels.assert_any_call(7378, LABEL_AWAITING_REVIEW)

    def test_legacy_checklist_at_cutoff_closes(self):
        checklist = parse_checklist(LEGACY_CHECKLIST_BODY)
        assert checklist_matches_template(checklist, CHECKLIST_DATE) is False
        assert (
            checklist_matches_template(
                parse_checklist(FULL_CHECKLIST_BODY), CHECKLIST_DATE
            )
            is True
        )

        client = make_client(
            fetch_pr=make_fake_raw_pr(
                body=LEGACY_CHECKLIST_BODY,
                created_at=CHECKLIST_DATE,
            )
        )
        assert PRValidator(client, "flathub/flathub").validate_pr(7378) is True
        client.close_pr.assert_called_once_with(7378)
        assert SPAM_CLOSE_COMMENT in client.post_comment.call_args[0][1]

    @pytest.mark.parametrize(
        ("body", "files"),
        [
            (NO_CHECKLIST_BODY, VALID_FILES),
            (
                FULL_CHECKLIST_BODY,
                ["some/nested/file.json", "another/nested/file.yaml"],
            ),
        ],
    )
    def test_pre_cutoff_spam_stays_open(self, body, files):
        created_at = datetime(2026, 9, 8, 23, 59, 59, tzinfo=UTC)
        raw_pr = make_fake_raw_pr(body=body, files=files, created_at=created_at)
        client = make_client(fetch_pr=raw_pr)
        assert PRValidator(client, "flathub/flathub").validate_pr(7378) is True
        client.close_pr.assert_not_called()
        client.post_comment.assert_not_called()

    def test_missing_creation_date_stays_open(self):
        checklist = parse_checklist(LEGACY_CHECKLIST_BODY)
        assert checklist_matches_template(checklist, None) is True
        assert checklist_fully_checked(checklist, None) is True

        client = make_client(
            fetch_pr=make_fake_raw_pr(
                body=NO_CHECKLIST_BODY,
                created_at=None,
            )
        )
        assert PRValidator(client, "flathub/flathub").validate_pr(7378) is True
        client.close_pr.assert_not_called()
        client.post_comment.assert_not_called()

    def test_future_checklist_addition_uses_creation_date(self, monkeypatch):
        future_item = (
            "Future submission requirement.",
            datetime(2026, 10, 1, tzinfo=UTC),
        )
        monkeypatch.setattr(parsing, "CHECKLIST_ITEMS", (*CHECKLIST_ITEMS, future_item))
        september = datetime(2026, 9, 10, tzinfo=UTC)
        october = datetime(2026, 10, 1, tzinfo=UTC)
        after_october = datetime(2026, 10, 1, 0, 0, 1, tzinfo=UTC)
        eastern_after_october = datetime.fromisoformat("2026-09-30T20:00:01-04:00")
        future_body = f"{FULL_CHECKLIST_BODY}- [x] {future_item[0]}\n"

        assert (
            checklist_fully_checked(parse_checklist(FULL_CHECKLIST_BODY), september)
            is True
        )
        assert (
            checklist_matches_template(parse_checklist(FULL_CHECKLIST_BODY), october)
            is False
        )
        assert (
            checklist_matches_template(
                parse_checklist(FULL_CHECKLIST_BODY), after_october
            )
            is False
        )
        assert (
            checklist_matches_template(
                parse_checklist(FULL_CHECKLIST_BODY), eastern_after_october
            )
            is False
        )
        assert checklist_fully_checked(parse_checklist(future_body), october) is True

    def test_future_unchecked_items_are_exempt(self, monkeypatch):
        effective_date = datetime(2026, 10, 1, tzinfo=UTC)
        future_items = (
            ("Future submission requirement one.", effective_date),
            ("Future submission requirement two.", effective_date),
        )
        monkeypatch.setattr(
            parsing, "CHECKLIST_ITEMS", (*CHECKLIST_ITEMS, *future_items)
        )
        body = (
            f"{FULL_CHECKLIST_BODY}- [ ] {future_items[0][0]}\n"
            f"- [ ] {future_items[1][0]}\n"
        )
        checklist = parse_checklist(body)
        september = datetime(2026, 9, 10, tzinfo=UTC)

        assert count_unchecked_relevant_items(checklist, september) == 0
        assert (
            validate_pr_structure(
                make_pr_context(body=body, created_at=september),
                checklist,
                "com.example.foobar",
            ).is_valid
            is True
        )
        assert count_unchecked_relevant_items(checklist, effective_date) == 2
        assert (
            validate_pr_structure(
                make_pr_context(body=body, created_at=effective_date),
                checklist,
                "com.example.foobar",
            ).is_valid
            is False
        )
        assert (
            is_considered_spam(
                checklist,
                VALID_FILES,
                body,
                set(),
                "com.example.foobar",
                effective_date,
            )[0]
            is True
        )


class TestHasMasterCommit:
    def test_detected_as_second_commit(self):
        inner1 = FakeCommitInner(email="someone@example.com", message="Initial commit")
        inner2 = FakeCommitInner(
            email="mclasen@redhat.com", message="Add some instructions"
        )
        pr = make_fake_raw_pr(commits=[FakeRawCommit(inner1), FakeRawCommit(inner2)])
        assert has_master_commit(pr) is True

    def test_not_detected_when_second_commit_differs(self):
        inner1 = FakeCommitInner(email="someone@example.com", message="Initial commit")
        inner2 = FakeCommitInner(email="someone@example.com", message="Another commit")
        pr = make_fake_raw_pr(commits=[FakeRawCommit(inner1), FakeRawCommit(inner2)])
        assert has_master_commit(pr) is False

    def test_not_detected_with_single_commit(self):
        inner = FakeCommitInner(
            email="mclasen@redhat.com", message="Add some instructions"
        )
        pr = make_fake_raw_pr(commits=[FakeRawCommit(inner)])
        assert has_master_commit(pr) is False


class TestPRContextFromPullRequest:
    def test_builds_context_from_fake_pr(self):
        bot_comment = FakeComment(
            body="Starting a test build of the submission",
            user=FakeUser(login="github-actions"),
        )
        pr = make_fake_raw_pr(
            number=7378,
            title="Add com.example.foobar",
            body=FULL_CHECKLIST_BODY,
            comments=[bot_comment],
            files=VALID_FILES,
            labels=["ready"],
        )
        ctx = PRContext.from_pull_request(pr)
        assert ctx.number == 7378
        assert ctx.title == "Add com.example.foobar"
        assert ctx.is_draft is False
        assert "com.example.foobar.json" in ctx.files
        assert "ready" in ctx.labels
        assert any("Starting a test build" in line for line in ctx.comment_lines)

    def test_excludes_non_bot_comments(self):
        user_comment = FakeComment(
            body="Please review my PR", user=FakeUser(login="some-human")
        )
        pr = make_fake_raw_pr(comments=[user_comment])
        ctx = PRContext.from_pull_request(pr)
        assert not any("Please review my PR" in line for line in ctx.comment_lines)

    def test_strips_carriage_returns_from_body(self):
        pr = make_fake_raw_pr(body="line1\r\nline2\r\n")
        ctx = PRContext.from_pull_request(pr)
        assert "\r" not in ctx.body

    def test_draft_flag_carried_over(self):
        pr = make_fake_raw_pr(draft=True)
        assert PRContext.from_pull_request(pr).is_draft is True


class TestPRContextMethods:
    def test_comment_exists_finds_substring(self):
        ctx = make_pr_context(comment_lines=["Starting a test build of the submission"])
        assert ctx.comment_exists("Starting a test build") is True
        assert ctx.comment_exists("build failed") is False

    def test_comment_exists_any_finds_first_match(self):
        ctx = make_pr_context(comment_lines=["build succeeded"])
        assert ctx.comment_exists_any("nothing", "build succeeded") is True
        assert ctx.comment_exists_any("nothing", "also nothing") is False

    def test_has_any_label(self):
        ctx = make_pr_context(labels={"awaiting-review", "ready"})
        assert ctx.has_any_label("awaiting-review") is True
        assert ctx.has_any_label("blocked") is False
        assert ctx.has_any_label("blocked", "awaiting-review") is True

    def test_latest_build_succeeded_when_last_line_is_success(self):
        ctx = make_pr_context(
            comment_lines=["Test build failed", "Test build [Test build succeeded]"]
        )
        assert ctx.latest_build_succeeded() is True

    def test_latest_build_not_succeeded_when_last_line_is_failure(self):
        ctx = make_pr_context(
            comment_lines=["Test build [Test build succeeded]", "Test build failed"]
        )
        assert ctx.latest_build_succeeded() is False

    def test_latest_build_not_succeeded_with_no_build_lines(self):
        ctx = make_pr_context(comment_lines=["Some unrelated comment"])
        assert ctx.latest_build_succeeded() is False

    def test_record_comment_appends_lines(self):
        ctx = make_pr_context(comment_lines=[])
        ctx.record_comment("line one\nline two")
        assert "line one" in ctx.comment_lines
        assert "line two" in ctx.comment_lines


class TestValidatePRStructure:
    def test_valid_pr_passes_all_checks(self):
        ctx = make_pr_context(
            title="Add com.example.foobar",
            body=FULL_CHECKLIST_BODY,
            files=["com.example.foobar.json", "cargo-sources.json"],
        )
        result = validate_pr_structure(
            ctx, parse_checklist(FULL_CHECKLIST_BODY), "com.example.foobar"
        )
        assert result.is_valid is True
        assert result.reasons == []
        assert result.domain == "example.com"

    def test_wrong_title_format_fails(self):
        result = validate_pr_structure(
            make_pr_context(title="Update com.example.foobar"), [], None
        )
        assert result.is_valid is False
        assert any("PR title" in r for r in result.reasons)

    def test_master_commit_present_fails(self):
        result = validate_pr_structure(
            make_pr_context(has_master_commit_=True), [], None
        )
        assert result.is_valid is False
        assert any("master branch" in r for r in result.reasons)

    def test_flathub_json_in_subdirectory_fails(self):
        ctx = make_pr_context(files=["com.example.foobar.json", "subdir/flathub.json"])
        result = validate_pr_structure(ctx, [], None)
        assert result.is_valid is False
        assert any("flathub.json" in r for r in result.reasons)

    def test_no_toplevel_manifest_fails(self):
        ctx = make_pr_context(
            files=["subdir/com.example.foobar.json", "subdir/cargo-sources.json"]
        )
        result = validate_pr_structure(ctx, [], None)
        assert result.is_valid is False
        assert any("manifest" in r for r in result.reasons)

    def test_incomplete_checklist_fails(self):
        body = checklist_body(unchecked=2)
        ctx = make_pr_context(body=body)
        result = validate_pr_structure(ctx, parse_checklist(body), None)
        assert result.is_valid is False
        assert any("checklists" in r for r in result.reasons)

    def test_domain_none_for_excluded_prefix(self):
        ctx = make_pr_context(
            title="Add io.github.user.App",
            body=FULL_CHECKLIST_BODY,
            files=["io.github.user.App.json"],
        )
        assert (
            validate_pr_structure(
                ctx, parse_checklist(FULL_CHECKLIST_BODY), "io.github.user.App"
            ).domain
            is None
        )

    def test_multiple_failures_all_reported(self):
        ctx = make_pr_context(
            title="Update com.example.foobar",
            body=MISSING_ITEM_CHECKLIST_BODY,
            has_master_commit_=True,
        )
        result = validate_pr_structure(
            ctx, parse_checklist(MISSING_ITEM_CHECKLIST_BODY), "com.example.foobar"
        )
        assert result.is_valid is False
        assert len(result.reasons) >= 2


class TestShouldStartBuild:
    def test_starts_on_clean_pr(self):
        assert (
            should_start_build(make_pr_context(labels=set(), comment_lines=[])) is True
        )

    @pytest.mark.parametrize("label", [LABEL_BLOCKED, LABEL_PR_CHECK_BLOCKED])
    def test_skipped_when_blocking_label_present(self, label):
        assert should_start_build(make_pr_context(labels={label})) is False

    def test_skipped_if_already_started(self):
        ctx = make_pr_context(comment_lines=[BUILD_START_COMMENT_PARTIAL])
        assert should_start_build(ctx) is False

    def test_skipped_if_already_succeeded(self):
        ctx = make_pr_context(comment_lines=[f"Test build {BUILD_SUCCESS_COMMENT}"])
        assert should_start_build(ctx) is False

    def test_skipped_if_build_ongoing(self):
        ctx = make_pr_context(
            comment_lines=[
                "🚧 Started [test build](https://example.com/actions/runs/1)."
            ]
        )
        assert should_start_build(ctx) is False


class TestShouldPostDomainComment:
    def test_posts_on_fresh_pr(self):
        ctx = make_pr_context(labels=set(), comment_lines=[])
        assert should_post_domain_comment(ctx, "example.com") is True

    def test_skips_if_no_domain(self):
        assert should_post_domain_comment(make_pr_context(), None) is False

    def test_skips_if_blocked(self):
        ctx = make_pr_context(labels={LABEL_BLOCKED})
        assert should_post_domain_comment(ctx, "example.com") is False

    def test_skips_if_already_commented(self):
        verif_url = "https://example.com/.well-known/org.flathub.VerifiedApps.txt"
        ctx = make_pr_context(comment_lines=[f"upload a file to {verif_url}"])
        assert should_post_domain_comment(ctx, "example.com") is False


class TestShouldMarkAwaitingReview:
    def test_marks_clean_pr(self):
        assert should_mark_awaiting_review(make_pr_context(labels=set())) is True

    @pytest.mark.parametrize(
        "label",
        [LABEL_AWAITING_CHANGES, LABEL_BLOCKED, LABEL_REVIEWED_WAITING],
    )
    def test_skipped_with_conflicting_label(self, label):
        assert should_mark_awaiting_review(make_pr_context(labels={label})) is False


class TestShouldDemoteAndPromote:
    def test_demotes_when_threads_open(self):
        ctx = make_pr_context(labels={LABEL_AWAITING_REVIEW})
        review = ReviewState(unresolved_threads=2, changes_pending=False)
        assert should_demote_to_awaiting_changes(ctx, review) is True

    def test_demotes_on_body_only_change_request(self):
        ctx = make_pr_context(labels={LABEL_AWAITING_REVIEW})
        review = ReviewState(unresolved_threads=0, changes_pending=True)
        assert should_demote_to_awaiting_changes(ctx, review) is True

    def test_no_demote_without_unresolved_threads(self):
        ctx = make_pr_context(labels={LABEL_AWAITING_REVIEW})
        review = ReviewState(unresolved_threads=0, changes_pending=False)
        assert should_demote_to_awaiting_changes(ctx, review) is False

    def test_no_demote_when_not_awaiting_review(self):
        ctx = make_pr_context(labels={LABEL_AWAITING_CHANGES})
        review = ReviewState(unresolved_threads=3, changes_pending=True)
        assert should_demote_to_awaiting_changes(ctx, review) is False

    def test_promotes_when_build_succeeded_and_no_threads(self):
        ctx = make_pr_context(
            labels={LABEL_AWAITING_CHANGES},
            comment_lines=[f"Test build {BUILD_SUCCESS_COMMENT}"],
        )
        review = ReviewState(unresolved_threads=0, changes_pending=False)
        assert should_promote_to_awaiting_review(ctx, review) is True

    def test_no_promote_with_unresolved_threads(self):
        ctx = make_pr_context(
            labels={LABEL_AWAITING_CHANGES},
            comment_lines=[f"Test build {BUILD_SUCCESS_COMMENT}"],
        )
        review = ReviewState(unresolved_threads=1, changes_pending=False)
        assert should_promote_to_awaiting_review(ctx, review) is False

    def test_no_promote_with_pending_change_request(self):
        ctx = make_pr_context(
            labels={LABEL_AWAITING_CHANGES},
            comment_lines=[f"Test build {BUILD_SUCCESS_COMMENT}"],
        )
        review = ReviewState(unresolved_threads=0, changes_pending=True)
        assert should_promote_to_awaiting_review(ctx, review) is False

    def test_no_promote_without_successful_build(self):
        ctx = make_pr_context(labels={LABEL_AWAITING_CHANGES}, comment_lines=[])
        review = ReviewState(unresolved_threads=0, changes_pending=False)
        assert should_promote_to_awaiting_review(ctx, review) is False

    def test_no_promote_when_pr_check_blocked(self):
        ctx = make_pr_context(
            labels={LABEL_AWAITING_CHANGES, LABEL_PR_CHECK_BLOCKED},
            comment_lines=[f"Test build {BUILD_SUCCESS_COMMENT}"],
        )
        review = ReviewState(unresolved_threads=0, changes_pending=False)
        assert should_promote_to_awaiting_review(ctx, review) is False


class TestBuildComments:
    def test_review_comment_lists_all_reasons(self):
        comment = build_review_comment(["- reason one", "- reason two"])
        assert "reason one" in comment
        assert "reason two" in comment
        assert REVIEW_COMMENT_PARTIAL in comment
        assert "requirements" in comment

    def test_domain_comment_has_domain_and_url(self):
        comment = build_domain_comment("example.com")
        assert DOMAIN_COMMENT_PARTIAL in comment
        assert "example.com" in comment
        assert "org.flathub.VerifiedApps.txt" in comment
        assert "TXT record at `_flathub.example.com`" in comment


class TestHasMissingVideo:
    def test_video_link_on_same_line_is_not_missing(self):
        body = (
            "- [x] Please attach a video showcasing the application on Linux "
            "using the Flatpak. https://example.com/video.mp4\n"
        )
        assert has_missing_video(body) is False

    def test_video_link_on_continuation_line_is_not_missing(self):
        body = (
            "- [x] Please attach a video showcasing the application on Linux "
            "using the Flatpak.\n"
            "\n"
            "\n"
            "https://github.com/user-attachments/assets/9f827b16-c627-4f47-8067-4ac0a108fcad\n"
        )
        assert has_missing_video(body) is False

    def test_video_link_in_nested_task_item_is_not_missing(self):
        body = (
            "- [x] Please attach a video showcasing the application on Linux "
            "using the Flatpak.\n"
            "  - [x] Demo video: https://example.com/video.mp4\n"
        )
        assert has_missing_video(body) is False

    def test_video_reference_link_defined_later_is_not_missing(self):
        body = (
            "- [x] Please attach a video showcasing the application on Linux "
            "using the Flatpak. [Demo Video]\n"
            "- [x] I am an author to the project.\n"
            "\n"
            "[demo video]: https://example.com/video.mp4\n"
        )
        assert has_missing_video(body) is False

    @pytest.mark.parametrize("marker", ["N/A", "n/a", "NA", "no video available"])
    def test_marked_na_is_missing(self, marker):
        body = (
            "- [x] Please attach a video showcasing the application on Linux "
            f"using the Flatpak. {marker}\n"
        )
        assert has_missing_video(body) is True

    def test_valid_video_link_overrides_na_marker(self):
        body = (
            "- [x] Please attach a video showcasing the application on Linux "
            "using the Flatpak. N/A — actually: https://example.com/video.mp4\n"
        )
        assert has_missing_video(body) is False

    def test_unchecked_video_item_with_link_is_still_missing(self):
        body = (
            "- [ ] Please attach a video showcasing the application on Linux "
            "using the Flatpak. https://example.com/video.mp4\n"
        )
        assert has_missing_video(body) is True

    def test_docs_link_is_not_a_video_link(self):
        body = (
            "- [x] Please attach a video showcasing the application on Linux "
            "using the Flatpak. https://docs.flathub.org/docs/for-app-authors/submission\n"
        )
        assert has_missing_video(body) is True

    def test_continuation_stops_at_next_task_item(self):
        body = (
            "- [x] Please attach a video showcasing the application on Linux "
            "using the Flatpak.\n"
            "- [x] I am an author to the project. Link: https://example.com/issues/1\n"
        )
        assert has_missing_video(body) is True

    def test_video_item_absent_from_body_is_missing(self):
        assert has_missing_video(NO_CHECKLIST_BODY) is True


class TestValidatePR:
    def _validator(self, client) -> PRValidator:
        return PRValidator(client, "flathub/flathub")

    def test_valid_pr_triggers_build_and_awaiting_review(self):
        raw_pr = make_fake_raw_pr(
            title="Add com.example.foobar",
            body=FULL_CHECKLIST_BODY,
            files=["com.example.foobar.json", "cargo-sources.json"],
        )
        client = make_client(fetch_pr=raw_pr)
        validator = self._validator(client)

        assert validator.validate_pr(7378) is True
        comment_bodies = [c[0][1] for c in client.post_comment.call_args_list]
        assert any(BUILD_START_COMMENT_PARTIAL in b for b in comment_bodies)
        assert any(DOMAIN_COMMENT_PARTIAL in b for b in comment_bodies)
        client.add_labels.assert_any_call(7378, LABEL_AWAITING_REVIEW)

    def test_blocked_pr_gets_labelled_and_commented(self):
        raw_pr = make_fake_raw_pr(
            title="Not a valid title",
            body=FULL_CHECKLIST_BODY,
            files=["com.example.foobar.json"],
        )
        client = make_client(fetch_pr=raw_pr)
        validator = self._validator(client)

        assert validator.validate_pr(7378) is True
        client.add_labels.assert_any_call(7378, LABEL_PR_CHECK_BLOCKED)
        client.remove_labels.assert_any_call(7378, LABEL_AWAITING_REVIEW)
        assert REVIEW_COMMENT_PARTIAL in client.post_comment.call_args[0][1]

    def test_spam_pr_is_closed_with_comment(self):
        raw_pr = make_fake_raw_pr(
            title="Add com.example.foobar",
            body="Foobar",
            files=[".github/workflows/update_sources.yaml", "subdir/manifest.json"],
        )
        client = make_client(fetch_pr=raw_pr)
        validator = self._validator(client)

        assert validator.validate_pr(7378) is True
        client.close_pr.assert_called_once_with(7378)
        assert SPAM_CLOSE_COMMENT in client.post_comment.call_args[0][1]

    def test_missing_video_closes_pr(self):
        body = FULL_CHECKLIST_BODY.replace(
            "      https://example.com/demo-video.mp4\n", ""
        )
        raw_pr = make_fake_raw_pr(
            title="Add com.example.foobar",
            body=body,
            files=["com.example.foobar.json"],
        )
        client = make_client(fetch_pr=raw_pr)

        assert self._validator(client).validate_pr(7378) is True
        client.close_pr.assert_called_once_with(7378)
        assert "Diagnostics:" in client.post_comment.call_args[0][1]

    def test_undrafted_pr_loses_work_in_progress_label(self):
        raw_pr = make_fake_raw_pr(
            title="Add com.example.foobar",
            body=FULL_CHECKLIST_BODY,
            draft=False,
            files=["com.example.foobar.json"],
        )
        client = make_client(fetch_pr=raw_pr)
        self._validator(client).validate_pr(7378)
        client.remove_labels.assert_any_call(7378, LABEL_WORK_IN_PROGRESS)

    def test_no_build_when_blocked_label_present(self):
        raw_pr = make_fake_raw_pr(
            title="Add com.example.foobar",
            body=FULL_CHECKLIST_BODY,
            files=["com.example.foobar.json"],
            labels=[LABEL_BLOCKED],
        )
        client = make_client(fetch_pr=raw_pr)
        self._validator(client).validate_pr(7378)

        comment_bodies = [c[0][1] for c in client.post_comment.call_args_list]
        assert not any(BUILD_START_COMMENT_PARTIAL in b for b in comment_bodies)

    def test_demoted_when_unresolved_threads_present(self):
        raw_pr = make_fake_raw_pr(
            title="Add com.example.foobar",
            body=FULL_CHECKLIST_BODY,
            files=["com.example.foobar.json"],
            labels=[LABEL_AWAITING_REVIEW],
        )
        client = make_client(fetch_pr=raw_pr, unresolved_threads=2)
        self._validator(client).validate_pr(7378)

        client.add_labels.assert_any_call(7378, LABEL_AWAITING_CHANGES)
        client.remove_labels.assert_any_call(7378, LABEL_AWAITING_REVIEW)

    def test_unlabelled_pr_demotes_in_same_run(self):
        raw_pr = make_fake_raw_pr(
            title="Add com.example.foobar",
            body=FULL_CHECKLIST_BODY,
            files=["com.example.foobar.json"],
            labels=[],
        )
        client = make_client(fetch_pr=raw_pr, changes_pending=True)
        self._validator(client).validate_pr(7378)

        client.add_labels.assert_any_call(7378, LABEL_AWAITING_CHANGES)
        client.remove_labels.assert_any_call(7378, LABEL_AWAITING_REVIEW)

    def test_review_comment_not_duplicated(self):
        raw_pr = make_fake_raw_pr(
            title="Not a valid title",
            body=FULL_CHECKLIST_BODY,
            files=["com.example.foobar.json"],
            comments=[
                FakeComment(
                    body=f"{REVIEW_COMMENT_PARTIAL} automated checks failed",
                    user=FakeUser(login="github-actions"),
                )
            ],
        )
        client = make_client(fetch_pr=raw_pr)
        self._validator(client).validate_pr(7378)

        comment_bodies = [c[0][1] for c in client.post_comment.call_args_list]
        assert not any(REVIEW_COMMENT_PARTIAL in b for b in comment_bodies)

    def test_false_when_pr_not_found(self):
        validator = self._validator(make_client(fetch_pr=None))
        assert validator.validate_pr(9999) is False

    def test_false_when_review_state_call_fails(self):
        raw_pr = make_fake_raw_pr(
            title="Add com.example.foobar",
            body=FULL_CHECKLIST_BODY,
            files=["com.example.foobar.json"],
        )
        client = make_client(fetch_pr=raw_pr)
        client.fetch_review_state.return_value = None
        assert self._validator(client).validate_pr(7378) is False

    def test_leave_open_label_prevents_closure_but_still_processes(self):
        raw_pr = make_fake_raw_pr(
            title="Not a valid title",
            body=NO_CHECKLIST_BODY,
            files=["subdir/file.json"],
            labels=[LABEL_LEAVE_OPEN],
        )
        client = make_client(fetch_pr=raw_pr)
        validator = self._validator(client)

        assert validator.validate_pr(7378) is True
        client.close_pr.assert_not_called()
        client.add_labels.assert_any_call(7378, LABEL_PR_CHECK_BLOCKED)
        assert REVIEW_COMMENT_PARTIAL in client.post_comment.call_args[0][1]
        client.fetch_review_state.assert_called_once_with(7378)


class TestComment:
    def _validator(self, client) -> PRValidator:
        return PRValidator(client, "flathub/flathub")

    def test_footer_appended_to_comment(self):
        ctx = make_pr_context(comment_lines=[])
        client = make_client()
        validator = self._validator(client)
        assert validator._comment(ctx, "Some comment body") is True
        posted_body = client.post_comment.call_args[0][1]
        assert posted_body == "Some comment body" + COMMENT_FOOTER

    def test_footer_appended_to_recorded_comment(self):
        ctx = make_pr_context(comment_lines=[])
        client = make_client()
        self._validator(client)._comment(ctx, "Some comment body")
        recorded = "\n".join(ctx.comment_lines)
        assert ("Some comment body" + COMMENT_FOOTER) in recorded

    def test_deduper_uses_original_body(self):
        ctx = make_pr_context(comment_lines=["Some comment body"])
        client = make_client()
        assert self._validator(client)._comment(ctx, "Some comment body") is True
        client.post_comment.assert_not_called()

    def test_deduper_matches_footered_comment(self):
        previous_comment = "Some comment body" + COMMENT_FOOTER
        previous_lines = [str(line) for line in previous_comment.split("\n")]
        ctx = make_pr_context(comment_lines=previous_lines)
        client = make_client()
        assert self._validator(client)._comment(ctx, "Some comment body") is True
        client.post_comment.assert_not_called()

    @pytest.mark.parametrize(
        "partial,title,body,files",
        [
            pytest.param(
                BUILD_START_COMMENT_PARTIAL,
                "Add com.example.foobar",
                FULL_CHECKLIST_BODY,
                ["com.example.foobar.json", "cargo-sources.json"],
                id="build",
            ),
            pytest.param(
                DOMAIN_COMMENT_PARTIAL,
                "Add com.example.foobar",
                FULL_CHECKLIST_BODY,
                ["com.example.foobar.json", "cargo-sources.json"],
                id="domain",
            ),
            pytest.param(
                REVIEW_COMMENT_PARTIAL,
                "Not a valid title",
                FULL_CHECKLIST_BODY,
                ["com.example.foobar.json"],
                id="review",
            ),
        ],
    )
    def test_comment_e2ee(self, partial, title, body, files):
        raw_pr = make_fake_raw_pr(title=title, body=body, files=files)
        client = make_client(fetch_pr=raw_pr)
        self._validator(client).validate_pr(7378)
        comment_bodies = [c[0][1] for c in client.post_comment.call_args_list]
        assert any(partial in b and b.endswith(COMMENT_FOOTER) for b in comment_bodies)

    def test_deduper_matches_only_original_body(self):
        ctx = make_pr_context(comment_lines=[])
        client = make_client()
        validator = self._validator(client)
        validator._comment(ctx, "Some comment body")
        client.post_comment.reset_mock()
        assert validator._comment(ctx, "Some comment body") is True
        client.post_comment.assert_not_called()

    @pytest.mark.parametrize(
        "title,body,files",
        [
            pytest.param(
                "Add com.example.foobar",
                FULL_CHECKLIST_BODY,
                ["some/nested/file.json", "another/nested/file.yaml"],
                id="files-not-toplevel",
            ),
            pytest.param(
                "Add com.example.foobar",
                NO_CHECKLIST_BODY,
                VALID_FILES,
                id="checklist-missing",
            ),
        ],
    )
    def test_close_comment_e2ee(self, title, body, files):
        raw_pr = make_fake_raw_pr(title=title, body=body, files=files)
        client = make_client(fetch_pr=raw_pr)
        self._validator(client).validate_pr(7378)

        posted = client.post_comment.call_args[0][1]
        assert SPAM_CLOSE_COMMENT in posted
        assert posted.index(SPAM_CLOSE_COMMENT) < posted.index("Diagnostics:")


class TestLabelApplication:
    @pytest.mark.parametrize("too_new", [True, False])
    def test_too_new_prevents_other_labels(self, too_new):
        pr = MagicMock()
        pr.get_labels.return_value = [FakeLabel("too-new")] if too_new else []
        client = PyGithubClient.__new__(PyGithubClient)
        client.repo = MagicMock()
        client.repo.get_pull.return_value = pr

        assert client.add_labels(7378, LABEL_AWAITING_REVIEW) is True
        if too_new:
            pr.add_to_labels.assert_not_called()
        else:
            pr.add_to_labels.assert_called_once_with(LABEL_AWAITING_REVIEW)


class TestRun:
    def _validator(self, client) -> PRValidator:
        return PRValidator(client, "flathub/flathub")

    def test_draft_prs_get_work_in_progress(self):
        client = MagicMock()
        client.fetch_pr_numbers.side_effect = [[7402, 7405], [7403]]
        client.fetch_pull_request.return_value = None

        self._validator(client).run()
        client.add_labels.assert_any_call(7403, LABEL_WORK_IN_PROGRESS)

    def test_false_when_pr_fetch_fails(self):
        client = MagicMock()
        client.fetch_pr_numbers.return_value = None
        assert self._validator(client).run() is False

    def test_processes_all_non_draft_prs(self):
        raw_pr_a = make_fake_raw_pr(
            number=7402,
            title="Add com.example.alpha",
            body=FULL_CHECKLIST_BODY,
            files=["com.example.alpha.json"],
        )
        raw_pr_b = make_fake_raw_pr(
            number=7405,
            title="Add com.example.beta",
            body=FULL_CHECKLIST_BODY,
            files=["com.example.beta.json"],
        )

        client = MagicMock()
        client.fetch_pr_numbers.side_effect = [[7402, 7405], []]
        client.fetch_pull_request.side_effect = [raw_pr_a, raw_pr_b]
        client.fetch_review_state.return_value = ReviewState(
            unresolved_threads=0, changes_pending=False
        )
        client.add_labels.return_value = True
        client.remove_labels.return_value = True
        client.post_comment.return_value = True

        result = self._validator(client).run()
        assert result is True
        assert client.fetch_pull_request.call_count == 2


HEAD_OID = "aaa111"
OTHER_OID = "bbb222"
REVIEW_TIME = "2026-11-11T20:04:38Z"


def make_review_payload(
    reviews: Iterable[dict[str, Any]] = (),
    comments: Iterable[dict[str, Any]] = (),
    author_login: str = "submitter",
    head_oid: str | None = HEAD_OID,
) -> dict[str, Any]:
    return {
        "headRefOid": head_oid,
        "author": {"login": author_login},
        "reviews": {"nodes": list(reviews)},
        "comments": {"nodes": list(comments)},
    }


def make_review_node(
    login: str = "reviewer",
    state: str = "CHANGES_REQUESTED",
    submitted_at: str = REVIEW_TIME,
    oid: str | None = HEAD_OID,
) -> dict[str, Any]:
    return {
        "state": state,
        "submittedAt": submitted_at,
        "author": {"login": login},
        "commit": {"oid": oid} if oid else None,
    }


def make_comment_node(
    login: str = "submitter",
    created_at: str = "2026-11-11T20:50:56Z",
    body: str = "ok",
) -> dict[str, Any]:
    return {"createdAt": created_at, "body": body, "author": {"login": login}}


class TestHasPendingChanges:
    def test_body_only_change_request_is_pending(self):
        payload = make_review_payload(reviews=[make_review_node()])
        assert has_pending_changes(payload) is True

    def test_no_reviews_is_not_pending(self):
        assert has_pending_changes(make_review_payload()) is False

    def test_approval_clears_pending(self):
        payload = make_review_payload(
            reviews=[make_review_node(state="APPROVED")],
        )
        assert has_pending_changes(payload) is False

    def test_later_approval_supersedes_change_request(self):
        payload = make_review_payload(
            reviews=[
                make_review_node(),
                make_review_node(state="APPROVED", submitted_at="2026-11-12T09:00:00Z"),
            ],
        )
        assert has_pending_changes(payload) is False

    def test_later_change_request_supersedes_approval(self):
        payload = make_review_payload(
            reviews=[
                make_review_node(state="APPROVED", submitted_at="2026-11-10T09:00:00Z"),
                make_review_node(),
            ],
        )
        assert has_pending_changes(payload) is True

    def test_push_after_review_clears_pending(self):
        payload = make_review_payload(
            reviews=[make_review_node(oid=OTHER_OID)],
        )
        assert has_pending_changes(payload) is False

    def test_author_reply_after_review_clears_pending(self):
        payload = make_review_payload(
            reviews=[make_review_node()],
            comments=[make_comment_node(body="Because upstream needs it.")],
        )
        assert has_pending_changes(payload) is False

    def test_author_reply_before_review_does_not_clear(self):
        payload = make_review_payload(
            reviews=[make_review_node()],
            comments=[make_comment_node(created_at="2026-11-11T19:00:00Z")],
        )
        assert has_pending_changes(payload) is True

    def test_bot_command_does_not_clear_pending(self):
        payload = make_review_payload(
            reviews=[make_review_node()],
            comments=[make_comment_node(body="bot, build")],
        )
        assert has_pending_changes(payload) is True

    def test_prefixed_bot_command_does_not_clear_pending(self):
        payload = make_review_payload(
            reviews=[make_review_node()],
            comments=[make_comment_node(body="  Bot, Build")],
        )
        assert has_pending_changes(payload) is True

    def test_other_user_reply_does_not_clear_pending(self):
        payload = make_review_payload(
            reviews=[make_review_node()],
            comments=[make_comment_node(login="someone-else")],
        )
        assert has_pending_changes(payload) is True

    def test_reviewer_own_review_does_not_count_for_author(self):
        payload = make_review_payload(
            reviews=[make_review_node(login="submitter")],
        )
        assert has_pending_changes(payload) is False

    def test_bot_reviews_ignored(self):
        payload = make_review_payload(
            reviews=[make_review_node(login="flathubbot")],
        )
        assert has_pending_changes(payload) is False

    def test_one_pending_reviewer_among_approvals(self):
        payload = make_review_payload(
            reviews=[
                make_review_node(login="approver", state="APPROVED"),
                make_review_node(login="blocker"),
            ],
        )
        assert has_pending_changes(payload) is True

    def test_deleted_comment_author_does_not_clear(self):
        payload = make_review_payload(
            reviews=[make_review_node()],
            comments=[
                {"createdAt": "2026-11-11T20:50:56Z", "body": "ok", "author": None}
            ],
        )
        assert has_pending_changes(payload) is True

    def test_review_without_commit_is_still_pending(self):
        payload = make_review_payload(
            reviews=[make_review_node(oid=None)],
        )
        assert has_pending_changes(payload) is True

    def test_malformed_review_timestamp_fails_safe(self):
        payload = make_review_payload(
            reviews=[make_review_node(submitted_at="not-a-date")],
        )
        assert has_pending_changes(payload) is None

    def test_naive_timestamp_does_not_raise(self):
        payload = make_review_payload(
            reviews=[make_review_node(submitted_at="2026-11-11")],
        )
        assert has_pending_changes(payload) is True

    def test_non_dict_review_fails_safe(self):
        payload = make_review_payload()
        payload["reviews"]["nodes"] = ["junk"]
        assert has_pending_changes(payload) is None

    def test_missing_head_oid_fails_safe(self):
        payload = make_review_payload(reviews=[make_review_node()], head_oid=None)
        assert has_pending_changes(payload) is None

    def test_non_dict_comment_fails_safe(self):
        payload = make_review_payload(reviews=[make_review_node()])
        payload["comments"]["nodes"] = ["junk"]
        assert has_pending_changes(payload) is None

    def test_comment_missing_created_at_fails_safe(self):
        payload = make_review_payload(
            reviews=[make_review_node()],
            comments=[{"body": "reply", "author": {"login": "submitter"}}],
        )
        assert has_pending_changes(payload) is None

    def test_dismissed_change_request_clears_pending(self):
        payload = make_review_payload(
            reviews=[
                make_review_node(),
                make_review_node(
                    state="DISMISSED", submitted_at="2026-11-12T09:00:00Z"
                ),
            ],
        )
        assert has_pending_changes(payload) is False

    def test_timestamp_order_wins_over_list_order(self):
        payload = make_review_payload(
            reviews=[
                make_review_node(state="APPROVED", submitted_at="2026-11-12T09:00:00Z"),
                make_review_node(submitted_at="2026-11-11T20:04:38Z"),
            ],
        )
        assert has_pending_changes(payload) is False

    def test_bot_suffix_reviews_ignored(self):
        payload = make_review_payload(
            reviews=[make_review_node(login="some-app[bot]")],
        )
        assert has_pending_changes(payload) is False


def make_graphql_client(payload: dict[str, Any]) -> PyGithubClient:
    client = PyGithubClient.__new__(PyGithubClient)
    client.owner_login = "flathub"
    client.repo_name = "flathub"
    gh = MagicMock()
    gh.requester.requestJsonAndCheck.return_value = (None, payload)
    client.gh = gh
    return client


def review_state_payload(pr_fields: dict[str, Any]) -> dict[str, Any]:
    return {"data": {"repository": {"pullRequest": pr_fields}}}


class TestFetchReviewState:
    def test_parses_threads_and_pending_changes(self):
        pr = make_review_payload(reviews=[make_review_node()])
        pr["reviewThreads"] = {"nodes": [{"isResolved": False}, {"isResolved": True}]}
        client = make_graphql_client(review_state_payload(pr))

        state = client.fetch_review_state(7378)

        assert state == ReviewState(unresolved_threads=1, changes_pending=True)

    def test_returns_none_when_changes_undeterminable(self):
        pr = make_review_payload(reviews=[make_review_node()], head_oid=None)
        pr["reviewThreads"] = {"nodes": []}
        client = make_graphql_client(review_state_payload(pr))

        assert client.fetch_review_state(7378) is None

    def test_returns_none_on_unexpected_shape(self):
        client = make_graphql_client({"data": {"repository": {}}})

        assert client.fetch_review_state(7378) is None
