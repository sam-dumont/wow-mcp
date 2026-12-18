"""Where this project lives: its repository and its registry namespace, in one place.

Everything that names the repository (source links, release assets, raw files) or a package on the registry (the
images, the KB file) builds it from these two constants. Moving the project means changing them, and the few
places that can't import Python and say so in a comment pointing here: the workflows (repository variables),
the Dockerfile's SOURCE_URL default, pyproject's [project.urls] (tests/test_license.py checks it) and the
load test's shell defaults (tools/loadtest/k8s/launch.sh).
"""

from __future__ import annotations

REPO = "sam-dumont/wow-forever-coach-mcp"  # owner/name on GitHub
ARCHIVE_REPO = "sam-dumont/wow-mcp"  # the repository before 1.0.0: its issues, PRs and older release assets
REGISTRY = "ghcr.io/sam-dumont"  # the registry namespace the images and the KB file are pushed to

SOURCE_URL = f"https://github.com/{REPO}"
IMAGE = f"{REGISTRY}/wow-forever-coach-mcp"
RENDER_IMAGE = f"{REGISTRY}/wow-forever-coach-mcp-render"
KB_PACKAGE = f"{REGISTRY}/wow-forever-coach-mcp-kb"


def release_asset(tag: str, name: str, repo: str = REPO) -> str:
    """The download URL of a file attached to one of the repository's releases."""
    return f"https://github.com/{repo}/releases/download/{tag}/{name}"
