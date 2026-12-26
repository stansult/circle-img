"""Check local Markdown links and select lightweight CI for known prose files."""

import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

DOCUMENTS = ("README.md", "CONTRIBUTING.md", "docs/usage.md")


def docs_only(revisions):
    if not revisions:
        return False
    diff = subprocess.run(
        ["git", "diff", "--no-renames", "--name-only", "-z", revisions],
        capture_output=True,
    )
    if diff.returncode or not diff.stdout:
        return False
    paths = os.fsdecode(diff.stdout).rstrip("\0").split("\0")
    return all(path in DOCUMENTS for path in paths)


def prose(path):
    return re.sub(r"^```.*?^```", "", path.read_text(), flags=re.M | re.S)


def check_links():
    for name in DOCUMENTS:
        source = Path(name)
        text = prose(source)
        for target in re.findall(r"\]\(([^)]+)\)", text):
            url = urlsplit(target)
            if url.scheme or url.netloc:
                continue
            dest = source.parent / unquote(url.path) if url.path else source
            if not dest.exists():
                sys.exit(f"{name}: missing local target {target}")
            if url.fragment and dest.suffix == ".md":
                headings = re.findall(r"^#+ +(.+)$", prose(dest), re.M)
                anchors = {
                    re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-")
                    for h in headings
                }
                if unquote(url.fragment) not in anchors:
                    sys.exit(f"{name}: missing heading {target}")
    print("Local documentation links passed")


if __name__ == "__main__":
    if "--ci" in sys.argv:
        revisions = os.environ.get("REVISIONS")
        if not docs_only(revisions):
            print("Running full tests")
            sys.exit(0)
        subprocess.run(["git", "diff", "--check", revisions], check=True)
        check_links()
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print("docs_only=true", file=output)
    else:
        check_links()
