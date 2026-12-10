"""Plan an SFS release from the changes since the last successful release."""

import argparse
import json
import subprocess

SHARED_BUILD_FILES = {"Dockerfile", "pyproject.toml"}
HELP_INPUTS = {
    "app/db.py",
    "app/ingest.py",
    "app/models.py",
    "app/publish_help.py",
    "app/rag/chunking.py",
    "app/rag/embeddings.py",
    "app/rag/index.py",
    "app/settings.py",
}


def make_plan(
    paths: set[str], *, deploy_all: bool = False, bootstrap: bool = False
) -> dict:
    app = sorted(
        path
        for path in paths
        if path in SHARED_BUILD_FILES
        or (path.startswith("app/") and path != "app/publish_help.py")
    )
    help_articles = sorted(
        path
        for path in paths
        if path in SHARED_BUILD_FILES | HELP_INPUTS or path.startswith("seed/")
    )
    return {
        "reason": "deploy_all" if deploy_all else "bootstrap" if bootstrap else "diff",
        "app": {"deploy": deploy_all or bootstrap or bool(app), "inputs": app},
        "help": {
            "publish": deploy_all or bootstrap or bool(help_articles),
            "inputs": help_articles,
        },
        "infra": sorted(path for path in paths if path.startswith("infra/")),
    }


def changed_paths(base: str, head: str) -> set[str]:
    files = subprocess.check_output(
        ["git", "diff", "--name-only", "--no-renames", "-z", base, head, "--"]
    )
    return {part.decode(errors="replace") for part in files.split(b"\0") if part}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="", help="Empty on the first release")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--deploy-all", action="store_true")
    args = parser.parse_args()
    paths = changed_paths(args.base, args.head) if args.base else set()
    print(
        json.dumps(
            make_plan(paths, deploy_all=args.deploy_all, bootstrap=not args.base)
        )
    )


if __name__ == "__main__":
    main()
