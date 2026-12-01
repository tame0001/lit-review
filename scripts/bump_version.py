"""Bump the unified MAJOR.MINOR.PATCH version across pyproject.toml, frontend, and extension."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
PYPROJECT_VERSION_RE = re.compile(r'^(\s*version\s*=\s*)(["\'])([^"\']*)(["\'])(.*)$')
SECTION_HEADER_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")


def bump_pyproject(
    path: Path, new_version: str, *, dry_run: bool = False
) -> tuple[str, str]:
    """Update `version` inside the `[project]` section of pyproject.toml."""
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    in_project = False
    old_version: str | None = None
    updated_lines: list[str] = []

    for line in lines:
        section_match = SECTION_HEADER_RE.match(line)
        if section_match:
            in_project = section_match.group(1).strip() == "project"
            updated_lines.append(line)
            continue

        if in_project and old_version is None:
            ver_match = PYPROJECT_VERSION_RE.match(line.rstrip("\r\n"))
            if ver_match:
                prefix, q1, old_version, q2, suffix = ver_match.groups()
                line_ending = (
                    "\r\n"
                    if line.endswith("\r\n")
                    else ("\n" if line.endswith("\n") else "")
                )
                updated_lines.append(
                    f"{prefix}{q1}{new_version}{q2}{suffix}{line_ending}"
                )
                continue

        updated_lines.append(line)

    if old_version is None:
        raise ValueError(f"Could not find [project].version in {path}")

    if not dry_run:
        path.write_text("".join(updated_lines), encoding="utf-8")
    return old_version, new_version


def bump_json_manifest(
    path: Path, new_version: str, *, dry_run: bool = False
) -> tuple[str, str]:
    """Update top-level `version` in a JSON file while preserving formatting."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if "version" not in data:
        raise ValueError(f"Could not find top-level 'version' in {path}")
    old_version = str(data["version"])
    data["version"] = new_version
    if not dry_run:
        path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return old_version, new_version


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Bump unified project version (MAJOR.MINOR.PATCH)."
    )
    parser.add_argument(
        "version", help="New version in MAJOR.MINOR.PATCH format (e.g. 0.2.0)"
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path(__file__).resolve().parent.parent,
        help="Repository root directory",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Print changes without writing files"
    )
    args = parser.parse_args(argv)

    if not SEMVER_RE.match(args.version):
        print(
            f"Error: '{args.version}' is invalid. Use MAJOR.MINOR.PATCH (e.g. 0.2.0); "
            "Chrome manifest.json does not allow prerelease suffixes.",
            file=sys.stderr,
        )
        return 1

    root: Path = args.root.resolve()
    pyproject = root / "pyproject.toml"
    package_json = root / "frontend" / "package.json"
    manifest_json = root / "extension" / "manifest.json"

    for required in (pyproject, package_json, manifest_json):
        if not required.exists():
            print(f"Error: missing manifest file {required}", file=sys.stderr)
            return 1

    results = [
        (
            "pyproject.toml",
            *bump_pyproject(pyproject, args.version, dry_run=args.dry_run),
        ),
        (
            "frontend/package.json",
            *bump_json_manifest(package_json, args.version, dry_run=args.dry_run),
        ),
        (
            "extension/manifest.json",
            *bump_json_manifest(manifest_json, args.version, dry_run=args.dry_run),
        ),
    ]

    mode = " (dry run)" if args.dry_run else ""
    print(f"Version bump{mode}:")
    for rel, old, new in results:
        print(f"  {rel}: {old} -> {new}")
    print(
        f"Next: update CHANGELOG.md, commit/tag v{args.version}, and reload extension in chrome://extensions."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
