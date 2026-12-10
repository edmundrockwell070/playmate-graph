"""Refresh the installed WSL application from the workspace source tree."""

import shutil
import sys
from pathlib import Path


def sync(source: Path, target: Path) -> int:
    if not (source / "backend/app.py").is_file() or not (target / "backend/app.py").is_file():
        raise SystemExit("Expected an existing PlayMate Graph project in both locations.")

    def copy(relative: Path, *, if_newer: bool = False) -> int:
        original = source / relative
        if not original.is_file():
            return 0
        destination = target / relative
        if destination.is_file():
            old, new = destination.stat(), original.stat()
            if if_newer and old.st_mtime_ns > new.st_mtime_ns:
                return 0
            if old.st_size == new.st_size and destination.read_bytes() == original.read_bytes():
                return 0
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".sync-tmp")
        shutil.copy2(original, temporary)
        if relative.suffix == ".sh":
            contents = temporary.read_bytes()
            if b"\r\n" in contents:
                temporary.write_bytes(contents.replace(b"\r\n", b"\n"))
            temporary.chmod(0o755)
        temporary.replace(destination)
        return 1

    changed = copy(Path("start-full.sh"))
    for name in ("backend", "frontend", "hadoop", "hbase", "hive", "spark", "tests"):
        for item in (source / name).rglob("*"):
            relative = item.relative_to(source)
            if item.is_file() and not any(
                part.startswith(".") or part in {"__pycache__", "target", "build", "lib", "node_modules"}
                for part in relative.parts
            ):
                changed += copy(relative)

    for pattern in ("raw/kg_*", "out/*.tsv", "out/review_analysis/summary.json",
                    "out/review_nlp/*.json", "out/review_spark/summary.json", "out/review_spark/topics.json"):
        for item in (source / "data").glob(pattern):
            changed += copy(item.relative_to(source), if_newer=True)
    for item in (source / "data/out").glob("*.metrics.txt"):
        relative = item.relative_to(source)
        if not (target / relative).is_file():
            changed += copy(relative)
    for pattern in ("als_*_dir", "graph_analysis/*"):
        for parts in (source / "data/out").glob(pattern):
            relative = parts.relative_to(source)
            if parts.is_dir() and not any((target / relative).glob("part-*")):
                for item in parts.iterdir():
                    changed += copy(item.relative_to(source))
    return changed


if __name__ == "__main__":
    updated = sync(Path(sys.argv[1]).resolve(), Path("/home/lab/playmate"))
    print(f"PlayMate Graph synchronized: {updated} files updated.")
