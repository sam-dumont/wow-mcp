import re
from pathlib import Path

from wowstats.analysis import prep, semantic
from wowstats.mcp import tools


def test_no_text_says_the_score_is_foreverdbs_alone():
    catalog = semantic.catalogue()
    texts = [(tool.name, tool.description) for tool in tools.TOOLS]
    texts.extend((row["name"], row.get("description") or "") for kind in ("metrics", "dimensions")
                 for row in catalog[kind])
    for table, (description, columns) in prep.DICTIONARY.items():
        texts.append((table, description))
        texts.extend(columns.items())
    skills = Path(tools.__file__).parent / "skills"
    texts.extend((str(path), line) for path in skills.glob("*/SKILL.md") for line in path.read_text().splitlines())
    for source, text in texts:
        if re.search(r"ForeverDB(?:\.net)?'s (?:stat )?weights", text):
            assert "levelling weights" in text or "below 60" in text, (source, text)
