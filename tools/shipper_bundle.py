"""Builds shipper/wow_stats.py, the one file players run, from the package
shipper/parts/.

Why one file: every installed shipper updates itself by fetching
wow_stats.py alone (check_update: it compiles that file and swaps it in),
the installers carry it as one heredoc (wow_forever_coach.account), and the server
reads its VERSION line. So the shipper is written as modules and shipped
as their concatenation, in ORDER, with one import block.

The parts are written so the concatenation means what the package means:
- each part imports the other parts' names with `from .<part> import ...`
  (dropped here: the names are module globals in the one file), and only
  parts listed before it in ORDER;
- the run's settings that change after import (common.CONFIG, common.WOW,
  common.DRY...) are read as `common.<NAME>` everywhere but common.py, so
  every part sees the configured value; here `common.` is dropped. A part
  never assigns one: common's setters do (set_dry, set_archive_error);
- no two parts define the same top-level name.
Every rule is checked here; a broken one stops the build.

    uv run python tools/shipper_bundle.py           # write shipper/wow_stats.py
    uv run python tools/shipper_bundle.py --check   # exit 1 when it differs

tests/test_shipper_bundle.py runs --check: a change to a part without the
rebuild fails CI. release.py and shipper_sign.py --pin rewrite the VERSION
and UPDATE_KEY lines in both the part and the built file.
"""

from __future__ import annotations

import argparse
import ast
import io
import re
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PARTS = ROOT / "shipper" / "parts"
OUT = ROOT / "shipper" / "wow_stats.py"
# The parts in the file's order: each after every part it imports.
ORDER = ("common", "migrate", "lua", "cbor", "datanames", "events", "recorder", "polestar", "foreverdb_helper", "gear",
         "roster", "altoholic", "quests", "wowsims", "foreverdb", "auctionator", "combatlog", "fights",
         "combatlog_files", "extract", "ship", "state", "archive", "recorder_install", "preflight", "casc", "ed25519",
         "update", "assets", "itemfacts", "main")
LINE = 120  # pyproject's ruff line-length


class BuildError(Exception):
    pass


def _kind(name: str) -> tuple[int, str]:
    """Ruff's (isort's) order of the names in one `from` import: constants,
    classes, the rest."""
    return (0 if name.isupper() else 1 if name[:1].isupper() else 2, name)


def _import_block(plain: set[str], froms: dict[str, set[str]]) -> str:
    out = [f"import {m}\n" for m in sorted(plain)]
    for mod in sorted(froms):
        names = sorted(froms[mod], key=_kind)
        one = f"from {mod} import {', '.join(names)}\n"
        out.append(one if len(one) <= LINE + 1 else
                   f"from {mod} import (\n" + "".join(f"    {n},\n" for n in names) + ")\n")
    return "".join(out)


COMMON = re.compile(r"(?<![\w.])common\.(?=[A-Za-z_])")


def _drop_common(text: str, part: str) -> str:
    """`common.NAME` -> `NAME`, in the code and inside f-strings' fields;
    the text's comments and plain strings never hold one (checked)."""
    for t in tokenize.generate_tokens(io.StringIO(text).readline):
        plain = t.type == tokenize.STRING and not re.match(r"[rRbBuU]*[fF]", t.string)
        if (t.type == tokenize.COMMENT or plain) and COMMON.search(t.string):
            raise BuildError(f"{part}.py: `common.` in a comment or string (line {t.start[0]})")
        if t.type == getattr(tokenize, "FSTRING_MIDDLE", None) and COMMON.search(t.string):
            raise BuildError(f"{part}.py: `common.` in an f-string's text (line {t.start[0]})")
    return COMMON.sub("", text)


def _part(name: str, defined: dict[str, str], plain: set[str], froms: dict[str, set[str]]) -> str:
    """The part's code for the one file: no docstring, no imports, no
    `common.`, after checking the rules above."""
    src = (PARTS / f"{name}.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    end = 0
    before = set(ORDER[:ORDER.index(name)])
    for st in tree.body:
        if isinstance(st, ast.Expr) and isinstance(st.value, ast.Constant) and st is tree.body[0]:
            end = st.end_lineno
            continue
        if isinstance(st, ast.Import):
            plain.update(a.name for a in st.names if a.asname is None or a.asname == a.name)
            if any(a.asname for a in st.names):
                raise BuildError(f"{name}.py: `import ... as` (line {st.lineno})")
        elif isinstance(st, ast.ImportFrom):
            if st.level:
                mods = [st.module] if st.module else [a.name for a in st.names]
                if st.level != 1 or any(m not in before for m in mods):
                    raise BuildError(f"{name}.py: imports {mods}: only parts before it in ORDER")
                if st.module is None and mods != ["common"]:
                    raise BuildError(f"{name}.py: `from . import` is for common alone")
            elif st.module != "__future__":
                if any(a.asname for a in st.names):
                    raise BuildError(f"{name}.py: `from {st.module} import ... as` (line {st.lineno})")
                froms.setdefault(st.module, set()).update(a.name for a in st.names)
        else:
            break
        end = st.end_lineno
    attrs = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "common" and id(node) not in attrs:
            raise BuildError(f"{name}.py: `common` used other than as common.<NAME> (line {node.lineno})")
        if isinstance(node, ast.ImportFrom) and node.level and node.lineno > end:
            raise BuildError(f"{name}.py: a relative import below the imports (line {node.lineno})")
        if (isinstance(node, ast.Attribute) and isinstance(node.ctx, (ast.Store, ast.Del))
                and isinstance(node.value, ast.Name) and node.value.id == "common"):
            raise BuildError(f"{name}.py: assigns common.{node.attr} (line {node.lineno}): use a setter in common")
    for st in tree.body:
        targets = ([st.name] if isinstance(st, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) else
                   [n.id for t in (st.targets if isinstance(st, ast.Assign) else [st.target])
                    for n in ast.walk(t) if isinstance(n, ast.Name)]
                   if isinstance(st, ast.Assign | ast.AnnAssign) else [])
        for t in targets:
            if defined.setdefault(t, name) != name:
                raise BuildError(f"{t} is defined in both {defined[t]}.py and {name}.py")
    body = "".join(src.splitlines(keepends=True)[end:]).strip("\n") + "\n"
    return _drop_common(body, name) if name != "common" else body


def build() -> str:
    have = {p.stem for p in PARTS.glob("*.py")} - {"__init__"}
    if have != set(ORDER):
        raise BuildError(f"ORDER and shipper/parts/ differ: {sorted(have ^ set(ORDER))}")
    defined: dict[str, str] = {}
    plain: set[str] = set()
    froms: dict[str, set[str]] = {}
    bodies = [_part(n, defined, plain, froms) for n in ORDER]
    if "common" in defined:
        raise BuildError(f"{defined['common']}.py defines `common`, the name the parts read the settings by")
    head = (PARTS / "__init__.py").read_text(encoding="utf-8").rstrip("\n") + "\n"
    return (head + "\nfrom __future__ import annotations\n\n" + _import_block(plain, froms) + "\n"
            + "\n\n".join(bodies))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="exit 1 when shipper/wow_stats.py isn't the build")
    a = ap.parse_args(argv)
    try:
        text = build()
    except BuildError as e:
        print(f"shipper_bundle: {e}", file=sys.stderr)
        return 2
    if a.check:
        if OUT.read_text(encoding="utf-8") != text:
            print("shipper/wow_stats.py isn't the build of shipper/parts/: "
                  "uv run python tools/shipper_bundle.py", file=sys.stderr)
            return 1
        return 0
    OUT.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
