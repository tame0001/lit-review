"""Deploy the latest GitHub release tag (or explicit ref) into the local service directory."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

SEMVER_TAG_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


def run_cmd(
    cmd: list[str], *, cwd: Path, capture: bool = False
) -> subprocess.CompletedProcess[str]:
    """Run a subprocess command and raise CalledProcessError on non-zero exit."""
    return subprocess.run(
        cmd,
        cwd=cwd,
        check=True,
        text=True,
        capture_output=capture,
    )


def find_latest_semver_tag(deploy_dir: Path) -> str:
    """Return the highest `vX.Y.Z` / `X.Y.Z` tag present in the deploy repository."""
    out = run_cmd(["git", "tag", "-l"], cwd=deploy_dir, capture=True).stdout
    candidates: list[tuple[tuple[int, int, int], int, str]] = []
    for raw in out.splitlines():
        tag = raw.strip()
        match = SEMVER_TAG_RE.match(tag)
        if match:
            version_tuple = (
                int(match.group(1)),
                int(match.group(2)),
                int(match.group(3)),
            )
            prefer_v = 1 if tag.startswith("v") else 0
            candidates.append((version_tuple, prefer_v, tag))

    if not candidates:
        raise RuntimeError(
            "No SemVer release tags (e.g. v0.2.0) found. Create a GitHub release first or pass REF=main."
        )
    return max(candidates, key=lambda item: (item[0], item[1]))[2]


def read_pyproject_version(repo_dir: Path) -> str:
    """Read `[project].version` from `pyproject.toml`."""
    data = tomllib.loads((repo_dir / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def warn_if_dev_dirty(dev_root: Path, deploy_dir: Path) -> None:
    """Warn if the dev workspace has uncommitted changes (not an error, since deploy pulls GitHub)."""
    if dev_root.resolve() == deploy_dir.resolve():
        return
    try:
        status = run_cmd(
            ["git", "status", "--porcelain"], cwd=dev_root, capture=True
        ).stdout.strip()
        if status:
            print(
                "Note: dev workspace has uncommitted changes; deploying pushed GitHub release only."
            )
    except Exception:
        pass


def deploy(
    *,
    deploy_dir: Path,
    ref: str | None = None,
    service: str = "lit-review",
    skip_build: bool = False,
    skip_restart: bool = False,
    dev_root: Path | None = None,
) -> int:
    """Fetch origin, check out the target release tag/ref, build, and restart systemd."""
    deploy_dir = deploy_dir.expanduser().resolve()
    if not (deploy_dir / ".git").exists():
        print(
            f"Error: deploy directory {deploy_dir} is not initialized as a git clone.\n"
            "See deploy/README.md for one-time setup instructions.",
            file=sys.stderr,
        )
        return 1

    if dev_root is not None:
        warn_if_dev_dirty(dev_root, deploy_dir)

    dirty = run_cmd(
        ["git", "status", "--porcelain"], cwd=deploy_dir, capture=True
    ).stdout.strip()
    if dirty:
        print(
            f"Error: deploy directory {deploy_dir} has local modifications:\n{dirty}",
            file=sys.stderr,
        )
        return 1

    old_head = run_cmd(
        ["git", "rev-parse", "HEAD"], cwd=deploy_dir, capture=True
    ).stdout.strip()

    print(f"Fetching origin & tags in {deploy_dir}...")
    run_cmd(["git", "fetch", "--tags", "--prune", "origin"], cwd=deploy_dir)

    target_ref = ref.strip() if ref else find_latest_semver_tag(deploy_dir)
    print(f"Checking out {target_ref}...")

    remote_branch = f"origin/{target_ref}"
    has_remote_branch = (
        subprocess.run(
            ["git", "show-ref", "--verify", "--quiet", f"refs/remotes/{remote_branch}"],
            cwd=deploy_dir,
        ).returncode
        == 0
    )
    checkout_target = remote_branch if has_remote_branch else target_ref
    run_cmd(["git", "checkout", "--detach", checkout_target], cwd=deploy_dir)
    new_head = run_cmd(
        ["git", "rev-parse", "HEAD"], cwd=deploy_dir, capture=True
    ).stdout.strip()

    if not skip_build:
        print("Syncing Python dependencies (uv sync --frozen --no-dev)...")
        run_cmd(["uv", "sync", "--frozen", "--no-dev"], cwd=deploy_dir)

        frontend_dir = deploy_dir / "frontend"
        lock_changed = False
        if old_head != new_head:
            diff_out = run_cmd(
                [
                    "git",
                    "diff",
                    "--name-only",
                    old_head,
                    new_head,
                    "--",
                    "frontend/package-lock.json",
                ],
                cwd=deploy_dir,
                capture=True,
            ).stdout.strip()
            lock_changed = bool(diff_out)

        if lock_changed or not (frontend_dir / "node_modules").exists():
            print("Installing frontend dependencies (npm ci)...")
            run_cmd(["npm", "ci"], cwd=frontend_dir)

        print("Building Angular production bundle (npm run build)...")
        run_cmd(["npm", "run", "build"], cwd=frontend_dir)

    if not skip_restart:
        print(f"Restarting user service '{service}'...")
        run_cmd(["systemctl", "--user", "restart", service], cwd=deploy_dir)

    version = read_pyproject_version(deploy_dir)
    print(f"\nDeployed {target_ref} (v{version}, {new_head[:7]}) to {deploy_dir}")
    print("  Web UI: https://lit-review.localhost")
    print("  API:    https://api.lit-review.localhost")

    if old_head != new_head:
        ext_diff = run_cmd(
            ["git", "diff", "--name-only", old_head, new_head, "--", "extension/"],
            cwd=deploy_dir,
            capture=True,
        ).stdout.strip()
        if ext_diff:
            print(
                "Note: extension/ changed — reload unpacked extension in chrome://extensions."
            )

    return 0


def main(argv: list[str] | None = None) -> int:
    default_deploy_dir = Path(
        os.environ.get(
            "LIT_REVIEW_DEPLOY_DIR",
            str(Path.home() / ".local" / "share" / "local-services" / "lit-review"),
        )
    )
    parser = argparse.ArgumentParser(
        description="Deploy latest GitHub release tag (or explicit ref) to local service directory."
    )
    parser.add_argument("--deploy-dir", type=Path, default=default_deploy_dir)
    parser.add_argument(
        "--ref",
        default=None,
        help="Optional git tag or branch (defaults to latest vX.Y.Z tag)",
    )
    parser.add_argument(
        "--service", default="lit-review", help="systemd --user unit name"
    )
    parser.add_argument(
        "--skip-build", action="store_true", help="Skip uv sync and npm build"
    )
    parser.add_argument(
        "--skip-restart", action="store_true", help="Skip systemctl --user restart"
    )
    args = parser.parse_args(argv)

    dev_root = Path(__file__).resolve().parent.parent
    try:
        return deploy(
            deploy_dir=args.deploy_dir,
            ref=args.ref,
            service=args.service,
            skip_build=args.skip_build,
            skip_restart=args.skip_restart,
            dev_root=dev_root,
        )
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Deploy failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
