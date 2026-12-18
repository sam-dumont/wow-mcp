"""What the KB refresh tools share: fetching a page as normalised text, its
hash, and the GitHub calls (through `gh`) that keep one issue per change.

Pages are untrusted data: their text is hashed, or handed to the model as
data (tools/kb/refresh.py); nothing in it is run or followed. Their invisible
characters (wow_forever_coach.text.invisible: the Tags block, bidi controls,
zero-width ones) are stripped here, before any hash or model sees the text.
Stdlib only, so the watcher runs without the project's dependencies.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from wow_forever_coach import project  # noqa: E402 - stdlib only, like this file
from wow_forever_coach.text import invisible  # noqa: E402 - stdlib only, like this file

UA = f"wow-forever-coach-kb-watch (+{project.SOURCE_URL})"
TIMEOUT = 30


# Wowhead's terms (the ZAM EULA, corp.fanbyte.com/legal/terms, 14 May 2025)
# forbid crawlers and data mining and claim the site's compilation and data
# (owner, 2026-12-07: no Wowhead data). No KB job fetches a page there: a
# record may still cite one, and it counts for nothing, like a refused page.
REFUSED_HOSTS = ("wowhead.com",)


def refused(url: str) -> bool:
    """Whether `url` is on a host no script may fetch (REFUSED_HOSTS)."""
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in REFUSED_HOSTS)


class Fetcher:
    """GET with a short timeout and one polite pause per call. `get` returns
    (status, body); a network error, or a refused host (REFUSED_HOSTS,
    never asked), is status 0."""

    def __init__(self, pause: float = 0.5):
        self.pause = pause

    def get(self, url: str) -> tuple[int, bytes]:
        if refused(url):
            return 0, b""
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
        time.sleep(self.pause)
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # noqa: S310 - https URLs from our own lists
                return r.status, r.read(5_000_000)
        except urllib.error.HTTPError as e:
            return e.code, b""
        except (urllib.error.URLError, TimeoutError, OSError):
            return 0, b""


def _plain(fragment: str) -> str:
    b = re.sub(r"<(script|style|noscript|svg)\b.*?</\1>", " ", fragment, flags=re.S | re.I)
    b = re.sub(r"<[^>]+>", " ", b)
    return re.sub(r"\s+", " ", html.unescape(b)).strip()


def visible(text: str, where: str = "") -> str:
    """`text` without its invisible characters; a removal is logged with its
    count (stderr, the job's log): someone hid text in a page."""
    t, n = invisible.clean(text)
    if n:
        print(f"kb: removed {n} invisible character(s) from {where or 'a fetched text'}", file=sys.stderr)
    return t


def text_of(body: bytes, where: str = "") -> str:
    """A page's readable text: its main <article> (else <main>, else the
    whole page) without scripts, styles and tags, whitespace collapsed. The
    main article is the one with the most text: a page can open with
    sidebar or teaser <article>s (JudgeHype's guides do), and the first one
    is then a neighbour's headline. Stable across fetches of an unchanged
    page (checked on Blizzard's hotfix page). Cleaned of invisible
    characters after the entities are decoded (`&#x200B;` is one too)."""
    t = body.decode("utf-8", "replace")
    arts = [_plain(a) for a in re.findall(r"<article\b[^>]*>(.*?)</article>", t, re.S | re.I)]
    if arts:
        return visible(max(arts, key=len), where)
    m = re.search(r"<main\b[^>]*>(.*?)</main>", t, re.S | re.I)
    return visible(_plain(m.group(1) if m else t), where)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# A post or topic Discourse answers 404/410 for was deleted: a definite
# answer (nothing to read), unlike a 5xx, a 429 or a network error (0).
GONE = (404, 410)


def official_version(kind: str, body: bytes) -> str | None:
    """What the KB's watch.json records of an official page, from one fetched
    body (HTTP 200): a forum thread's post count and last post (Discourse's
    topic JSON), another page's normalised text hash. None when the body
    can't be read that way. The watcher compares it with `known`; the model
    pass hands the one it read to the accept step (tools/kb/refresh.py), so
    the checkpoint is the version processed, never a later fetch."""
    if kind == "discourse":
        try:
            d = json.loads(body)
            staff = staff_numbers(d)
            # A thread whose JSON lists its staff posts moves with them only: the players' replies under a
            # blue post don't make it changed (a topic's posts_count can also sit below its post numbers:
            # 7 posts, a staff reply at 537).
            if staff:
                return f"{staff[-1]} posts, staff"
            return f"{int(d['posts_count'])} posts, last {d['last_posted_at']}"
        except (ValueError, KeyError, TypeError, AttributeError):
            return None
    text = text_of(body)
    return digest(text) if len(text) > 200 else None


# A discourse thread the watch found but no official pass has read yet: none of its staff posts read, in
# the format official_version gives a thread with staff posts (refresh.read_posts reads it as 0, so every
# staff post is read). 2026-12-08 (sam-dumont/wow-mcp#694): an empty `known` broke every reader that parses the format.
UNREAD = "0 posts, staff"


def staff_group(group) -> bool:
    """A Discourse tracked group of Blizzard staff. The forum also tracks its MVPs ("cs-mvp"), players who
    answer for support: 2026-12-08, an MVP's reply made a name-change thread look like a blue post."""
    return "mvp" not in str(group or "").lower()


def staff_numbers(topic: dict) -> list[int] | None:
    """A topic's staff post numbers, sorted, from Discourse's `tracked_posts` (the posts of the forum's
    tracked groups, MVPs left out: staff_group); None when the topic JSON doesn't list them."""
    tracked = topic.get("tracked_posts") if isinstance(topic, dict) else None
    if not isinstance(tracked, list):
        return None
    return sorted({int(t["post_number"]) for t in tracked
                   if isinstance(t, dict) and isinstance(t.get("post_number"), int) and t["post_number"] > 0
                   and staff_group(t.get("group"))})


def staff_text(post: dict) -> str:
    """A staff reply's own text, without the other posts it quotes."""
    cooked = re.sub(r'<aside class="quote.*?</aside>', "", post.get("cooked") or "", flags=re.S)
    return text_of(f"<article>{cooked}</article>".encode())


def remember(url: str, text: str, lines: bool = False) -> None:
    """Keep the text a model pass read for `url` (one JSON line in the file
    KB_SOURCES names, a temp path in the workflow), so the gates
    (tools/kb/gates.py) check the KB's new wording against the very text it
    came from. `lines`: an official post the official pass read line by line
    (tools/kb/refresh.py), one line per row, which the coverage gate checks;
    the other passes' reads (a cited page re-read, a blue post in the meta
    pass) are not. No KB_SOURCES: nothing kept."""
    path = os.environ.get("KB_SOURCES")
    if path and url and text:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"url": url, "text": text, **({"lines": True} if lines else {})},
                               ensure_ascii=False) + "\n")


def line_reads(path: str | None) -> dict[str, str]:
    """{url: text} of the posts the official pass read line by line (remember(lines=True)) in a KB_SOURCES
    file."""
    out: dict[str, str] = {}
    if not path or not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("lines") is True:
                out[r["url"]] = r["text"]
    return out


def remembered(path: str | None) -> dict[str, str]:
    """{url: every text read for it, joined} from a KB_SOURCES file."""
    out: dict[str, str] = {}
    if not path or not os.path.exists(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            out[r["url"]] = (out.get(r["url"], "") + "\n\n" + r["text"]).strip()
    return out


def repo() -> str | None:
    """The repository the job's branch, PRs and issues go to: KB_REPO when the
    job runs in the KB jobs' repository (.github/workflows/kb-refresh.yaml), else the
    one it runs in."""
    return os.environ.get("KB_REPO") or os.environ.get("GITHUB_REPOSITORY")


class GitHub:
    """The few calls the tools make, through the gh CLI (GH_TOKEN in the
    environment). One issue per change kind, found by its marker."""

    def __init__(self, repo: str | None = None):
        self.repo = repo

    def _gh(self, *args: str, stdin: str | None = None) -> str:
        cmd = ["gh", *args] + (["--repo", self.repo] if self.repo and args[0] in ("issue", "pr") else [])
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True, check=True).stdout

    def find_issue(self, marker: str, label: str) -> int | None:
        out = json.loads(self._gh("issue", "list", "--state", "open", "--label", label, "--limit", "100",
                                  "--json", "number,body") or "[]")
        return next((i["number"] for i in out if marker in (i.get("body") or "")), None)

    def create_issue(self, title: str, body: str, labels: list[str]) -> None:
        args = ["issue", "create", "--title", title, "--body-file", "-"]
        for lb in labels:
            args += ["--label", lb]
        self._gh(*args, stdin=body)

    def edit_issue(self, number: int, title: str, body: str) -> None:
        self._gh("issue", "edit", str(number), "--title", title, "--body-file", "-", stdin=body)

    def close_issue(self, number: int, comment: str) -> None:
        self._gh("issue", "close", str(number), "--comment", comment)

    def latest_release(self, repo: str) -> str | None:
        try:
            return self._gh("api", f"repos/{repo}/releases/latest", "--jq", ".tag_name").strip() or None
        except subprocess.CalledProcessError:
            return None

    def release_gone(self, repo: str, tag: str) -> bool:
        """True only when GitHub says `tag` has no release (404: deleted, or
        back to a draft, which a read token can't see). Any other failure is
        False: an unreadable answer never moves a version back."""
        try:
            self._gh("api", f"repos/{repo}/releases/tags/{urllib.parse.quote(tag, safe='')}", "--jq", ".id")
            return False
        except subprocess.CalledProcessError as e:
            return "HTTP 404" in (e.stderr or "")

    def list_releases(self, repo: str) -> list[dict]:
        """The newest 30 releases, newest first: tag_name, draft, prerelease."""
        try:
            out = self._gh("api", f"repos/{repo}/releases?per_page=30", "--jq",
                           "[.[] | {tag_name, draft, prerelease}]")
            return json.loads(out or "[]")
        except (subprocess.CalledProcessError, ValueError):
            return []


def keep_issue(gh, kind: str, label: str, title: str, body: str | None,
               closing: str = "Back to what the KB knows (the KB's watch.json): nothing to review.") -> str:
    """Open, edit or close the one issue of a change kind: body None means
    nothing changed (close it if open). Returns what it did.

    With KB_ISSUES_OUT set (the refresh job's `run`, which holds no write
    token), the call is written there as a JSON line instead, and `land`
    replays it with the App's token: `web.py --replay-issues FILE`."""
    out = os.environ.get("KB_ISSUES_OUT")
    if out:
        rec = {"kind": kind, "label": label, "title": title, "body": body, "closing": closing}
        with open(out, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
        return "deferred"
    marker = f"<!-- kb-watch:{kind} -->"
    existing = gh.find_issue(marker, label)
    if body is None:
        if existing:
            gh.close_issue(existing, closing)
            return "closed"
        return "none"
    body = f"{marker}\n{body}"
    if existing:
        gh.edit_issue(existing, title, body)
        return "edited"
    gh.create_issue(title, body, [label])
    return "opened"


def kb_cli(*args: str) -> str:
    """`python -m wow_forever_coach.kb ARGS` (the commands that move the KB file itself: the tools reach the file only
    through wow_forever_coach.kb.api); its standard output."""
    root = Path(__file__).resolve().parents[2]
    r = subprocess.run([sys.executable, "-m", "wow_forever_coach.kb", *args], cwd=root, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"python -m wow_forever_coach.kb {args[0]}: {(r.stderr or r.stdout).strip()[-300:]}")
    return r.stdout


class kb_at:  # noqa: N801 - a context manager, used like a function
    """The KB as it was at a git ref (its data/kb.lock and data/kb-changes/), in use for the block
    (wow_forever_coach.kb.api.use): the gates' and the summaries' base.

        with web.kb_at("origin/main"):
            api.document("watch.json")   # main's
    """

    def __init__(self, ref: str):
        self.ref = ref

    def __enter__(self) -> Path:
        import tempfile

        from wow_forever_coach.kb import api

        self._tmp = tempfile.TemporaryDirectory(prefix="kb-at-")
        p = Path(self._tmp.name) / "base.db"
        kb_cli("materialize", "--at", self.ref, "--out", str(p))
        self._use = api.use(p)
        return self._use.__enter__()

    def __exit__(self, *exc) -> None:
        try:
            self._use.__exit__(*exc)
        finally:
            self._tmp.cleanup()


def replay_issues(path: str, gh) -> list[str]:
    """The issue calls a run deferred (KB_ISSUES_OUT), made for real."""
    done = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            done.append(f"{r['kind']}: " + keep_issue(gh, r["kind"], r["label"], r["title"], r["body"], r["closing"]))
    return done


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Replay the issue calls a refresh run deferred (GH_TOKEN).")
    ap.add_argument("--replay-issues", required=True, metavar="FILE")
    args = ap.parse_args()
    os.environ.pop("KB_ISSUES_OUT", None)
    print("\n".join(replay_issues(args.replay_issues, GitHub(repo()))))
