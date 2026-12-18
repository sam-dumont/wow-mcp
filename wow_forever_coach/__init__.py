"""wow-forever-coach: a WoW Forever leveling log (web UI, ingest, Battle.net exporter)."""

__version__ = "0.16.28"

# Where this program's source lives (GPL-3.0-only). Binary recipients (the
# images, the one-line shipper installers) are pointed at the tag that built
# what they got: source_tag_url(). pyproject's [project.urls] Source matches
# (tests/test_license.py). The repository's name lives in wow_forever_coach/project.py.
from wow_forever_coach.project import SOURCE_URL  # noqa: E402


def source_tag_url(version: str = __version__) -> str:
    """The source of this exact release: the repository at tag v<version>."""
    return f"{SOURCE_URL}/tree/v{version}"
