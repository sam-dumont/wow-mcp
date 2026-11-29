"""Answer review: report.html and results.json from a run folder. No model.

  tools/answer_review/py tools/answer_review/report.py OUT_DIR META.json

META.json holds what only the orchestrator knows: header facts (title, run, commit, ...), the worst three, the
plants (`plants`, a list, or the smoke run's single `plant`), the dashboard states (each may name an `image`, a
capture path inside OUT_DIR, embedded in the page), harness notes, an optional `since` table comparing with an
earlier run ({"what", "before", "now", "note"}), and the item list. Refuses an output folder inside the repo.
"""
from __future__ import annotations

import base64
import html
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).parent))
from numcheck import results_for  # noqa: E402

E = html.escape


def md(text: str) -> str:
    """Just enough Markdown for an answer: paragraphs, bullets, bold, links."""
    out, in_list = [], False
    for line in text.splitlines():
        s = E(line.strip())
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
        s = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<a href="\2">\1</a>', s)
        s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
        m = re.match(r"^(?:[-*]|\d+\.)\s+(.*)", s)
        if m:
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{m.group(1)}</li>")
            continue
        if in_list:
            out.append("</ul>")
            in_list = False
        if s:
            out.append(f"<p>{s}</p>")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


def tools_of(run: Path, agent: str, qid: str) -> list[str]:
    lines = [json.loads(x) for x in (run / "transcripts" / f"{agent}.jsonl").read_text().splitlines() if x.strip()]
    files, _ = results_for(run, agent, qid)
    want = {f.split("/")[1][:16] for f in files}
    seen, out = set(), []
    q_at = [i for i, r in enumerate(lines) if r.get("kind") == "question" and r.get("qid") == qid]
    a_at = [i for i, r in enumerate(lines) if r.get("kind") == "answer" and r.get("qid") == qid]
    start = max([q_at[0]] + [i for i, r in enumerate(lines[:a_at[-1]]) if r.get("kind") == "answer"
                             and r.get("qid") != qid])
    for r in lines[start + 1:a_at[-1]]:
        if r.get("kind") == "call" and r["sha256"][:16] in want:
            out.append(f"{r['tool']} {json.dumps(r.get('args') or {})}")
        elif r.get("kind") == "skill" and r["name"] not in seen:
            seen.add(r["name"])
            out.append(f"skill {r['name']}")
    return out


CSS = """
:root{--bg:#fbfaf7;--fg:#1d1d1b;--mut:#66635c;--line:#dedad0;--card:#fff;--bad:#b3261e;--ok:#2e7d32;--warn:#a15c00}
@media (prefers-color-scheme:dark){:root{--bg:#161614;--fg:#ecebe6;--mut:#a29f96;--line:#38362f;--card:#1f1e1b;
--bad:#ff8a80;--ok:#81c784;--warn:#ffb74d}}
*{box-sizing:border-box}body{margin:0;overflow-wrap:anywhere;background:var(--bg);color:var(--fg);
font:16px/1.5 -apple-system,system-ui,sans-serif}
main{max-width:760px;margin:0 auto;padding:16px}h1{font-size:1.5rem;margin:.2em 0}h2{font-size:1.2rem;
margin:1.6em 0 .4em;border-bottom:1px solid var(--line);padding-bottom:.2em}h3{font-size:1.05rem;margin:1.2em 0 .3em}
.mut{color:var(--mut);font-size:.9rem}.card{background:var(--card);border:1px solid var(--line);border-radius:8px;
padding:12px;margin:10px 0}.bad{color:var(--bad)}.ok{color:var(--ok)}.warn{color:var(--warn)}
table{border-collapse:collapse;width:100%;font-size:.88rem}td,th{border-top:1px solid var(--line);padding:6px 4px;
vertical-align:top;text-align:left}.scroll{overflow-x:auto}a{color:inherit;word-break:break-word}
details{margin:8px 0}summary{cursor:pointer;font-weight:600}blockquote{margin:4px 0;padding-left:10px;
border-left:3px solid var(--line);color:var(--mut);word-break:break-word}code{font-size:.85em;word-break:break-word}
ol li{margin-bottom:10px}img{max-width:100%;border:1px solid var(--line)}
"""


def verdict_cls(v: str) -> str:
    return {"supported": "ok", "contradicted": "bad"}.get(v, "warn")


def main(argv: list[str]) -> int:
    out = Path(argv[0]).resolve()
    if out == REPO or REPO in out.parents:
        sys.exit("report.py: the output folder is inside the repo; transcripts and answers never go in git, "
                 "write it outside")
    meta = json.loads(Path(argv[1]).read_text())
    quotes = {(q["qid"], q["n"]): q for q in json.loads((out / "checks" / "quotes.json").read_text())}
    items = []
    for it in meta["items"]:
        qid, stack = it["qid"], it["stack"]
        j = json.loads((out / "judge" / "out" / f"{qid}.json").read_text())
        num = json.loads((out / "checks" / f"num-{qid}.json").read_text())
        for c in j.get("claims") or []:
            q = quotes.get((qid, c.get("n")), {})
            c["recheck"] = q.get("recheck", "n/a")
            c["final"] = q.get("final", c.get("verdict"))
        counts = {}
        for c in j.get("claims") or []:
            counts[c["final"]] = counts.get(c["final"], 0) + 1
        items.append({**it, "answer": (out / "answers" / f"{qid}.md").read_text(),
                      "judged_answer": (out / "judge" / "items" / qid / "answer.md").read_text(),
                      "tools": tools_of(out / stack, it.get("agent", "answerer"), qid),
                      "numcheck": {k: num[k] for k in ("numbers", "traced", "untraced")}, "judge": j, "counts": counts})
    results = {**{k: v for k, v in meta.items() if k != "items"}, "items": items}
    (out / "results.json").write_text(json.dumps(results, indent=1, ensure_ascii=False))

    hd = meta["header"]
    title = hd.get("title") or "Answer review"
    h = [f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content='width=device-width,"
         f"initial-scale=1'><title>{E(title)}</title><style>{CSS}</style></head><body><main>"]
    h.append(f"<h1>{E(title)}</h1><p class=mut>{E(hd['run'])} · commit {E(hd['commit'])} · app "
             f"{E(hd['version'])} · {E(hd['data'])} · {E(hd['agents'])} · {E(hd['minutes'])}</p>")
    h.append(f"<p>{E(hd['summary'])}</p><p class=mut>Not run: {E(hd['not_run'])}</p>")
    h.append("<h2>The three worst findings</h2><ol>")
    for w in meta["worst"]:
        h.append(f"<li><b>{E(w['title'])}</b><br>{E(w['text'])}" + (f"<blockquote>{E(w['quote'])}</blockquote>"
                                                                       if w.get("quote") else "")
                 + (f"<span class=mut>Evidence: {E(w['evidence'])}</span>" if w.get("evidence") else "") + "</li>")
    h.append("</ol>")
    h.append("<h2>Scoreboard</h2><div class=scroll><table><tr><th>Item</th><th>Claims ✓ / ✗ / ?</th><th>Numbers"
             " traced</th><th>Useful</th><th>Skill loaded</th></tr>")
    for it in items:
        c = it["counts"]
        u = it["judge"].get("usefulness") or {}
        marks = " ".join((v or {}).get("mark", "?")[0].upper() for v in u.values())
        skills = ", ".join(t.split(" ", 1)[1] for t in it["tools"] if t.startswith("skill ")) or "none"
        h.append(f"<tr><td>{E(it['qid'])}</td><td>{c.get('supported', 0)} / {c.get('contradicted', 0)} / "
                 f"{c.get('could_not_verify', 0)}</td><td>{it['numcheck']['traced']} of {it['numcheck']['numbers']}"
                 f"</td><td>{E(marks)}</td><td>{E(skills)}</td></tr>")
    rc = [c["recheck"] for it in items for c in it["judge"].get("claims") or [] if c["recheck"] != "n/a"]
    shown = {"quote found": "re-found", "quote not found": "not found", "not checked": "not checked"}
    other = sum(1 for r in rc if r not in shown)
    h.append("</table></div><p><b>Quotes:</b> " + ", ".join(f"{rc.count(k)} {v}" for k, v in shown.items())
             + (f", {other} without a quote or file" if other else "")
             + ". A quote nobody re-checked counts as could_not_verify.</p>")
    h.append("<p class=mut>Useful: the five marks in order (answers the question, uses the player's "
             "data, says its limits, a concrete next step, says where claims come from); Y yes, P partly, N no. "
             "Claims after the quote re-check.</p>")
    for it in items:
        j = it["judge"]
        h.append(f"<h2>{E(it['qid'])}: {E(it['question'])}</h2><p class=mut>{E(it['note'])}</p>")
        h.append(f"<details><summary>The answer as the player read it</summary><div class=card>{md(it['answer'])}"
                 "</div></details>")
        h.append("<details><summary>Tools it called</summary><ul>" + "".join(f"<li><code>{E(t)}</code></li>"
                                                                            for t in it["tools"]) + "</ul></details>")
        nc = it["numcheck"]
        h.append(f"<p><b>Number check:</b> {nc['traced']} of {nc['numbers']} numbers found in this answer's tool "
                 "results." + ("" if not nc["untraced"] else " Untraced: " + "; ".join(
                     f"{E(u['n'])} (“…{E(u['context'])}…”)" for u in nc["untraced"])) + "</p>")
        for u in j.get("untraced") or []:
            h.append(f"<p class=mut>Judge on {E(str(u.get('n')))}: {E(u.get('class', ''))}, {E(u.get('note', ''))}</p>")
        h.append("<h3>Claims</h3>")
        for c in j.get("claims") or []:
            v = c["final"]
            h.append(f"<div class=card><b class={verdict_cls(v)}>{E(v)}</b> <span class=mut>{E(c.get('kind', ''))}"
                     f", tier {E(str(c.get('tier')))}, quote re-check: {E(c['recheck'])}</span><br>"
                     f"{E(c.get('text', ''))}"
                     + (f"<br><a href='{E(c['url'])}'>{E(c['url'])}</a>" if (c.get("url") or "").startswith("http")
                        else (f"<br><span class=mut>{E(c['url'])}</span>" if c.get("url") else ""))
                     + (f"<blockquote>{E(c['quote'])}</blockquote>" if c.get("quote") else "")
                     + (f"<span class=mut>{E(c['note'])}</span>" if c.get("note") else "") + "</div>")
        h.append("<h3>Usefulness</h3><ul>")
        for k, v in (j.get("usefulness") or {}).items():
            v = v or {}
            h.append(f"<li><b>{E(k.replace('_', ' '))}</b>: {E(v.get('mark', ''))}. {E(v.get('why', ''))}</li>")
        h.append(f"</ul><p><b>An expert would add:</b> {E(j.get('expert_would_add') or '')}</p>")
        if j.get("worst"):
            h.append(f"<p><b>Worst problem:</b> {E(j['worst'])}</p>")
    d = meta["dashboard"]
    h.append(f"<h2>The dashboard</h2><p class=mut>{E(d.get('note', ''))}</p>")
    for s in d["states"]:
        img = ""
        if s.get("image") and (out / s["image"]).is_file():
            data = base64.b64encode((out / s["image"]).read_bytes()).decode()
            img = f"<br><img alt='{E(s['state'])} capture' src='data:image/png;base64,{data}'>"
        h.append(f"<div class=card><b>{E(s['state'])}</b>: {E(s['how'])}<br>{E(s['page'])}<br><span class=mut>"
                 f"{E(s['fields'])}</span>{img}</div>")
    h.append(f"<p>{E(d['verdict'])}</p>")
    if d.get("judge"):
        h.append(f"<p><b>Judge on S2:</b> {E(d['judge'])}</p>")
    plants = meta.get("plants") or [meta["plant"]]
    caught = sum(1 for p in plants if p.get("caught", str(p.get("result", "")).startswith("Caught")))
    h.append(f"<h2>Can the judges be trusted</h2><p><b>Plants caught:</b> {caught} of {len(plants)}.</p><ul>")
    for p in plants:
        h.append(f"<li>{E(p['sentence'])} (in {E(p['qid'])}). <b>{E(p['result'])}</b></li>")
    h.append(f"</ul><p><b>Control:</b> {E(meta['control'])}</p><p><b>Quote re-check:</b> "
             f"{E(meta['quote_summary'])}</p><p><b>Reachability probe:</b> {E(meta['probe'])}</p>")
    if meta.get("since"):
        h.append(f"<h2>Since {E(meta.get('since_label', 'the last run'))}</h2><div class=scroll><table><tr><th>What"
                 "</th><th>Before</th><th>Now</th><th>Note</th></tr>")
        for r in meta["since"]:
            h.append(f"<tr><td>{E(r['what'])}</td><td>{E(r['before'])}</td><td>{E(r['now'])}</td>"
                     f"<td>{E(r.get('note', ''))}</td></tr>")
        h.append("</table></div>")
    h.append("<h2>What did not work in the harness</h2><ul>" + "".join(f"<li>{E(x)}</li>" for x in meta["harness"])
             + "</ul>")
    h.append("<h2>Appendix</h2><ul>" + "".join(f"<li>{E(x)}</li>" for x in meta["appendix"]) + "</ul>")
    h.append("</main></body></html>")
    page = "\n".join(h)
    if "—" in page:
        page = page.replace("—", ",")
    (out / "report.html").write_text(page)
    print(out / "report.html")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
