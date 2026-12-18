import re
from pathlib import Path

from wow_forever_coach.analysis import prep, semantic
from wow_forever_coach.mcp import tools


def test_scoring_provenance_never_names_the_retired_weights():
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
        assert not re.search(r"ForeverDB(?:\.net)?'s (?:stat )?weights", text), (source, text)


def test_homepage_describes_the_current_gear_model():
    home = (Path(__file__).resolve().parents[1] / "site/pages/index.md").read_text()
    text = re.sub("<[^>]+>", "", home)
    assert "Gear scores follow your spec and level through 59" in text
    assert "At 60, choose PvE or PvP" in text
    assert "ForeverDB.net supplies additional item sources" in text
