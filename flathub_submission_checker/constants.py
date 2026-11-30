import re
from datetime import UTC, datetime

GITHUB_BASE_URL = "https://github.com"
FLATHUB_REPO_SLUG = "flathub/flathub"
FLATHUB_DOCS_BASE_URL = "https://docs.flathub.org/docs/for-app-authors"

REQUIREMENTS_URL = f"{FLATHUB_DOCS_BASE_URL}/requirements"
SUBMISSION_URL = f"{FLATHUB_DOCS_BASE_URL}/submission"
VERIFICATION_URL = f"{FLATHUB_DOCS_BASE_URL}/verification"
MASTER_BRANCH_URL = f"{GITHUB_BASE_URL}/{FLATHUB_REPO_SLUG}/commits/master/"
PR_TEMPLATE_URL = (
    f"{GITHUB_BASE_URL}/{FLATHUB_REPO_SLUG}/blob/master/"
    ".github/pull_request_template.md?plain=1"
)


LABEL_WORK_IN_PROGRESS = "work-in-progress"
LABEL_PR_CHECK_BLOCKED = "pr-check-blocked"
LABEL_BLOCKED = "blocked"
LABEL_AWAITING_REVIEW = "awaiting-review"
LABEL_AWAITING_CHANGES = "awaiting-changes"
LABEL_AWAITING_UPSTREAM = "awaiting-upstream"
LABEL_REVIEWED_WAITING = "reviewed-waiting"
LABEL_STALE = "Stale"
LABEL_LEAVE_OPEN = "leave-open"
LABEL_TOO_NEW = "too-new"
LABEL_MIGRATE = "migrate-app-id"


BOT_LOGINS = frozenset({"flathubbot", "github-actions", "github-actions[bot]"})

ADD_PREFIX_RE = re.compile(r"^add\s+", re.IGNORECASE)
APPID_COMPONENT_RE = re.compile(r"^[A-Za-z_][\w\-]*$")
FLATHUB_JSON_RE = re.compile(r".*/flathub\.json$")
TOPLEVEL_MANIFEST_RE = re.compile(r"^[^/]+\.(ya?ml|json)$")
GITLAB_HOSTS = frozenset(
    {
        "gitlab.com",
        "gitlab.gnome.org",
        "invent.kde.org",
        "gitlab.freedesktop.org",
        "salsa.debian.org",
    }
)
FORGEJO_HOSTS = frozenset({"codeberg.org"})
JSON_COMMENT_RE = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', re.DOTALL)

UPSTREAM_COMMITS_PER_PAGE = 100
FORGEJO_COMMITS_PER_PAGE = 50
UPSTREAM_COMMIT_LIMIT = 500
HISTORY_MIN_DAYS = 50
HISTORY_RECENT_DAYS = 30
HISTORY_RECENT_SHARE = 0.7
HISTORY_QUIET_WINDOW_DAYS = (14, 90)
HISTORY_MIN_QUIET_WEEKS = 2

CHECKLIST_LINE_RE = re.compile(
    r"^[ \t]*[-+*][ \t]+\[([ xX])\][ \t]*(.+?)\s*$",
    re.MULTILINE,
)

VIDEO_LINK_RE = re.compile(r"https?://\S+")
VIDEO_NA_RE = re.compile(r"\b(n/?a|no\s+video(?:\s+available)?)\b", re.IGNORECASE)
MARKDOWN_LINK_LABEL_RE = re.compile(r"\[([^\]]+)\]")
MARKDOWN_LINK_DEFINITION_RE = re.compile(
    r"^[ \t]{0,3}\[([^\]]+)\]:[ \t]*(\S+)", re.MULTILINE
)

ROLE_CHECKLIST_RE = re.compile(
    r"I am (?:an?|the)\s+"
    r"(?:\([^)]*\)\s+)?"
    r"(?:[\w-]+\s+)*?"
    r"(?:author|developer|contributor|maintainer)"
    r"(?:\s*/\s*(?:[\w-]+\s+)*?(?:author|developer|contributor|maintainer))*"
    r"\s+(?:to|of|in)\s+(?:the|this)\s+"
    r"(?:project|application|app|codebase)\b"
    r"|"
    r"I contacted upstream developers about this submission\b",
    re.IGNORECASE,
)

VIDEO_CHECKLIST_ITEM = (
    "Please attach a video showcasing the application on Linux using the Flatpak."
)

CHECKLIST_ITEMS = (
    ("Please describe the application briefly.", None),
    (
        "Please attach a video showcasing the application on Linux using the Flatpak.",
        None,
    ),
    ("The Flatpak ID follows all the rules listed in the", None),
    ("I have read and followed all the", None),
    (
        "The application has a meaningful development history, evidence of real-world "
        "use, and a clear commitment to ongoing maintenance, as required by the",
        datetime(2026, 9, 9, tzinfo=UTC),
    ),
    (
        "I have disclosed any AI-generated material included in the application or "
        "its Flathub packaging, as required by the",
        datetime(2026, 9, 9, tzinfo=UTC),
    ),
    (
        "I have not used AI tools or agents to generate or automate this submission "
        "pull request or its review interactions.",
        datetime(2026, 9, 9, tzinfo=UTC),
    ),
)
MAX_UNCHECKED_ITEMS_ALLOWED = 1


MASTER_COMMIT_AUTHOR_EMAIL = "mclasen@redhat.com"
MASTER_COMMIT_MESSAGE = "Add some instructions"

EXCLUDED_ID_PREFIXES = (
    "com.github.",
    "com.gitlab.",
    "io.github.",
    "io.gitlab.",
    "org.gnome.gitlab.",
    "org.gnome.World.",
    "org.gnome.design",
    "org.kde.",
    "org.gnome.",
)

RUNTIME_PREFIXES = (
    "org.freedesktop.Platform.",
    "org.freedesktop.Sdk.",
    "org.gnome.Platform.",
    "org.gnome.Sdk.",
    "org.gtk.Gtk3theme.",
    "org.kde.KStyle.",
    "org.kde.Platform.",
    "org.kde.PlatformInputContexts.",
    "org.kde.PlatformTheme.",
    "org.kde.Sdk.",
    "org.kde.WaylandDecoration.",
    "org.freedesktop.LinuxAudio.",
)

CODE_HOST_PREFIXES = (
    "io.frama.",
    "page.codeberg.",
    "io.sourceforge.",
    "net.sourceforge.",
)

ADDON_COMPONENTS = frozenset(
    {"addon", "addons", "extension", "extensions", "plugin", "plugins"}
)

BUILD_SUCCESS_COMMENT = "[Test build succeeded]"
BUILD_STARTED_COMMENT_PARTIAL = "Started [test build]"

BUILD_START_COMMENT = (
    "Starting a test build of the submission. Please fix any\n"
    "issues reported in the build log. You can restart the build\n"
    "once the issue is fixed by commenting the phrase below.\n\n"
    "bot, build"
)
BUILD_START_COMMENT_PARTIAL = "Starting a test build of the submission"

BASE_REVIEW_COMMENT = (
    "This pull request is temporarily marked as blocked as some\n"
    "automated checks failed on it. Please make sure the\n"
    "following items are done:"
)
REVIEW_COMMENT_PARTIAL = "This pull request is temporarily marked as blocked as some"

DOMAIN_COMMENT_PARTIAL = "The domain to be used for verification is"

SPAM_CLOSE_COMMENT = (
    "This pull request does not follow the submission guidelines "
    "and has been closed automatically. If this was done in error, please "
    "post a comment below instead of opening or reopening (new) PRs."
)

HISTORY_COMMENT_MARKER = "<!-- flathub-submission-checker:history-proof -->"
HISTORY_COMMENT = (
    "Flathub requires a meaningful history of development or existence, evidence of "
    "real-world use, and a clear commitment to ongoing maintenance. The public "
    "history of {repo} does not show this yet: {details}.\n\n"
    "Please reply with links that show continued development over at least two "
    "months, for example:\n\n"
    "- an earlier repository, if the history was moved, squashed or imported\n"
    "- releases or tags with dates spread over that period\n"
    "- a store or download page with dated updates over that period, such as "
    "itch.io devlogs\n\n"
    "A recently created page, a single release, or an old prototype without recent "
    "work does not show continued development. Do not rewrite or force-push the "
    "repository history.\n\n"
    "See the [development history requirements]"
    f"({REQUIREMENTS_URL}#insufficient-development-history)."
)

COMMENT_FOOTER = (
    "\n\n---\n"
    "<sub>🤖 Generated by the <strong>submission-checker</strong> action. "
    "I run hourly to manage submission PRs If you would like me to never close a PR, "
    "please add the <code>leave-open</code> label to it.</sub>"
)
