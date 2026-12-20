"""Follow the Overkiz integration of Home Assistant Core.

The ``core`` branch holds the Overkiz integration exactly as a Home Assistant
Core release ships it, one commit per release. ``main`` merges ``core``, so Git
can combine the changes of a new release with the changes of this repository.

    python tools/sync_core.py update 2027.1.0
        Commit the Overkiz integration of Core release 2027.1.0 to ``core``.
        Then run ``git merge core`` on ``main`` and resolve any conflicts.

    python tools/sync_core.py translations 2027.1.0
        Regenerate ``translations/en.json`` from ``strings.json`` of ``main``,
        with the shared strings of Core release 2027.1.0.

Both read Home Assistant Core from a local checkout (``--core-repo``, by
default ``../ha-core``) and fetch the release tag from GitHub when it is
missing. ``translations`` also needs the Python environment of that checkout
(``.venv``), as set up by ``script/setup``.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

CORE_URL = "https://github.com/home-assistant/core.git"
CORE_PATH = "homeassistant/components/overkiz"
CUSTOM_PATH = "custom_components/overkiz"
BRANCH = "core"
# Files of the Core integration that a custom integration does not use.
SKIPPED_FILES = {"quality_scale.yaml"}

REPO = Path(__file__).resolve().parent.parent


def git(*args: str, cwd: Path = REPO, env: dict[str, str] | None = None) -> str:
    """Run git and return its output."""
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def git_ok(*args: str, cwd: Path = REPO) -> bool:
    """Run git and return whether it succeeded."""
    return (
        subprocess.run(["git", *args], cwd=cwd, capture_output=True).returncode == 0
    )


def ensure_tag(core_repo: Path, tag: str) -> str:
    """Return the commit of a Core release, fetching the tag when missing."""
    if not git_ok("rev-parse", "--verify", "--quiet", f"refs/tags/{tag}", cwd=core_repo):
        print(f"Fetching tag {tag} from {CORE_URL}")
        git("fetch", "--no-tags", CORE_URL, f"refs/tags/{tag}:refs/tags/{tag}", cwd=core_repo)
    return git("rev-parse", f"refs/tags/{tag}^{{commit}}", cwd=core_repo)


def export_integration(core_repo: Path, tag: str, target: Path) -> None:
    """Write the Overkiz integration of a Core release to target."""
    listing = git("ls-tree", "-r", "-z", f"{tag}:{CORE_PATH}", cwd=core_repo)
    for entry in filter(None, listing.split("\0")):
        info, name = entry.split("\t", 1)
        _, kind, blob = info.split()
        if kind != "blob" or name in SKIPPED_FILES:
            continue
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(
            subprocess.run(
                ["git", "cat-file", "blob", blob],
                cwd=core_repo,
                check=True,
                capture_output=True,
            ).stdout
        )


def update(core_repo: Path, tag: str) -> int:
    """Commit the Overkiz integration of a Core release to the core branch."""
    commit = ensure_tag(core_repo, tag)
    if not git_ok("rev-parse", "--verify", "--quiet", f"refs/heads/{BRANCH}"):
        # A first commit without parent would share no history with main, and
        # ``git merge core`` would then refuse or conflict on every file.
        print(f"There is no local {BRANCH} branch. Create it at the commit of the")
        print("Core release that main is based on, then run this again:")
        print(f"  git branch {BRANCH} <that commit>")
        print(f"  (or: git branch {BRANCH} origin/{BRANCH})")
        return 1
    parent = git("rev-parse", f"refs/heads/{BRANCH}")

    with tempfile.TemporaryDirectory() as tmp:
        work_tree = Path(tmp) / "tree"
        export_integration(core_repo, tag, work_tree / CUSTOM_PATH)

        # Build the commit with a separate index, so the checkout is untouched.
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
        git_dir = git("rev-parse", "--absolute-git-dir")
        git(
            "--git-dir", git_dir, "--work-tree", str(work_tree), "add", "--all", "--force", ".",
            cwd=work_tree,
            env=env,
        )
        tree = git("write-tree", env=env)

    if git("rev-parse", f"{parent}^{{tree}}") == tree:
        print(f"{BRANCH} already holds the Overkiz integration of {tag}")
        return 0

    message = f"Home Assistant Core {tag}\n\nhome-assistant/core@{commit}"
    new = git("commit-tree", tree, "-p", parent, "-m", message)
    git("update-ref", f"refs/heads/{BRANCH}", new, parent)
    print(f"{BRANCH} now holds the Overkiz integration of {tag} ({new[:10]})")
    print()
    print("Next, on main:")
    print(f"  git merge {BRANCH}")
    print(f"  python tools/sync_core.py translations {tag}")
    print("  then bump version in manifest.json and homeassistant in hacs.json")
    return 0


def translations(core_repo: Path, tag: str) -> int:
    """Regenerate translations/en.json from strings.json of this checkout."""
    ensure_tag(core_repo, tag)
    python = core_repo / ".venv" / "bin" / "python"
    if not python.exists():
        print(f"No Python environment at {python}; run script/setup there first")
        return 1

    with tempfile.TemporaryDirectory() as tmp:
        worktree = Path(tmp) / "core"
        git("worktree", "add", "--detach", str(worktree), tag, cwd=core_repo)
        try:
            integration = worktree / CORE_PATH
            shutil.copy(REPO / CUSTOM_PATH / "strings.json", integration / "strings.json")
            subprocess.run(
                [str(python), "-m", "script.translations", "develop", "--integration", "overkiz"],
                cwd=worktree,
                check=True,
            )
            target = REPO / CUSTOM_PATH / "translations"
            target.mkdir(exist_ok=True)
            # Keep the two-space indentation of the stored file.
            generated = json.loads(
                (integration / "translations" / "en.json").read_text(encoding="utf-8")
            )
            (target / "en.json").write_text(
                json.dumps(generated, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        finally:
            git("worktree", "remove", "--force", str(worktree), cwd=core_repo)

    print(f"Regenerated {CUSTOM_PATH}/translations/en.json")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("update", "translations"))
    parser.add_argument("tag", help="Home Assistant Core release, e.g. 2027.1.0")
    parser.add_argument(
        "--core-repo",
        type=Path,
        default=REPO.parent / "ha-core",
        help="local Home Assistant Core checkout (default: ../ha-core)",
    )
    args = parser.parse_args(argv)
    core_repo = args.core_repo.resolve()

    if args.command == "update":
        return update(core_repo, args.tag)
    return translations(core_repo, args.tag)


if __name__ == "__main__":
    sys.exit(main())
