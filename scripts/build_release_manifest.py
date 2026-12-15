"""Build AURA clean local release manifest (docs/RELEASE_MANIFEST.json) & optional clean export zip."""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(r"d:\AURA")
DEFAULT_MANIFEST_PATH = REPO_ROOT / "docs" / "RELEASE_MANIFEST.json"

INCLUDED_ROOT_FILES = (
    "AGENTS.md",
    "README.md",
    ".dockerignore",
    ".gitignore",
)

INCLUDED_DIRS = (
    ".github/workflows",
    "apps/api/app",
    "apps/api/tests",
    "apps/api/pyproject.toml",
    "apps/api/uv.lock",
    "apps/api/alembic.ini",
    "apps/api/Dockerfile",
    "apps/api/README.md",
    "apps/web/src",
    "apps/web/index.html",
    "apps/web/package.json",
    "apps/web/pnpm-lock.yaml",
    "apps/web/tsconfig.json",
    "apps/web/tsconfig.app.json",
    "apps/web/tsconfig.node.json",
    "apps/web/vite.config.ts",
    "apps/web/components.json",
    "apps/web/scripts",
    "apps/web/Dockerfile",
    "datasets/benchmark_v1",
    "datasets/fixtures",
    "datasets/reviews",
    "datasets/results",
    "docs",
    "infra",
    "scripts",
)

EXCLUDED_DIR_NAMES = {
    "node_modules",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    "dist",
    "uploads",
    "backups",
    ".git",
    ".mypy_cache",
    ".ruff_cache",
}

EXCLUDED_FILE_GLOBS = (
    ".env",
    ".env.deploy",
    ".env.https",
    ".env.local",
    ".env.*",
    "*.pyc",
    "*.pyo",
    "*.pem",
    "*.key",
    "*.crt",
    "*.sql",
    "*.bak",
    "*.zip",
    "*.tar.gz",
    "RELEASE_MANIFEST.json",
    "SHA256SUMS.txt",
)

ALLOWED_ENV_NAMES = {
    ".env.example",
    ".env.deploy.example",
    ".env.https.example",
}


def _should_exclude_file(path: Path) -> bool:
    name = path.name
    if name in ALLOWED_ENV_NAMES:
        return False
    for pattern in EXCLUDED_FILE_GLOBS:
        if fnmatch.fnmatch(name, pattern):
            return True
    return False


def _iter_clean_files() -> list[Path]:
    files: list[Path] = []
    for rel in INCLUDED_ROOT_FILES:
        p = REPO_ROOT / rel
        if p.is_file() and not _should_exclude_file(p):
            files.append(p)

    for rel in INCLUDED_DIRS:
        p = REPO_ROOT / rel
        if p.is_file():
            if not _should_exclude_file(p):
                files.append(p)
        elif p.is_dir():
            for root, dirnames, filenames in os.walk(p):
                dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIR_NAMES)
                for fn in sorted(filenames):
                    fp = Path(root) / fn
                    if not _should_exclude_file(fp):
                        files.append(fp)

    # Deduplicate & sort deterministically
    unique = sorted({f.resolve(): f for f in files}.values(), key=lambda x: x.relative_to(REPO_ROOT).as_posix())
    return unique


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_manifest(
    *,
    release_version: str = "aura-v1.0.0-m15-local",
    api_image_id: str | None = None,
    web_image_id: str | None = None,
) -> tuple[dict[str, Any], list[tuple[Path, str, str, int]]]:
    clean_files = _iter_clean_files()
    entries: list[dict[str, Any]] = []
    tuples: list[tuple[Path, str, str, int]] = []
    for fp in clean_files:
        rel_posix = fp.relative_to(REPO_ROOT).as_posix()
        digest = _sha256_file(fp)
        size = fp.stat().st_size
        entries.append({"path": rel_posix, "sha256": digest, "bytes": size})
        tuples.append((fp, rel_posix, digest, size))

    manifest: dict[str, Any] = {
        "manifest_schema_version": "aura-release-manifest-v1.0.0",
        "release_version": release_version,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "vcs_status": {
            "git_available": False,
            "commit": None,
            "note": "Workspace is distributed outside Git; integrity verified via per-file SHA-256 manifest.",
        },
        "database_migration_head": "0013_module15_ablation_variants",
        "dataset": {
            "candidate_version": "aura-benchmark-v1.0.0-candidate",
            "human_reviewed": False,
            "sealed_release": None,
            "note": "Held-out evaluation remains gated pending human dual review and seal-release.",
        },
        "models_and_embeddings": {
            "dev_model": "qwen2.5:1.5b",
            "experiment_model": "qwen2.5:3b",
            "embedding_model": "sentence-transformers/all-MiniLM-L6-v2",
            "embedding_revision": "1110a243fdf4706b3f48f1d95db1a4f5529b4d41",
            "chunking_version": "chunk-v1.0.0",
        },
        "container_pins": {
            "python_base": "python:3.13.1-slim-bookworm@sha256:031ebf3cde9f3719d2db385233bcb18df5162038e9cda20e64e08f49f4b47a2f",
            "node_build": "node:24.24.0-alpine@sha256:0b019592717d952c939500c73f855a8441f7b6d0b9ad4b4cdcaf086c7de477c4",
            "caddy_gateway": "caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0",
            "postgres_pgvector": "pgvector/pgvector:0.8.7-pg16@sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f",
            "portable_ollama_unverified": "ollama/ollama:0.40.21@sha256:8079c3b9ed3c128e1eb2f5f59157f5ad895b7050eb8a9fcd4c06f496b282c3fd",
            "local_api_image_tag": "aura-api:module15",
            "local_api_image_id": api_image_id,
            "local_web_image_tag": "aura-web:module15",
            "local_web_image_id": web_image_id,
        },
        "completion_tracks": {
            "A_application_functionality": "verified",
            "B_supported_local_deployment": "verified_with_host_ollama",
            "C_dataset_review_and_release": "pending_human_review",
            "D_final_experiments_and_ablations": "pending_research_execution",
            "E_generated_answer_review": "workflow_verified_research_reviews_pending",
            "F_public_hosting": "out_of_scope_not_performed",
            "portable_containerized_ollama": "unverified_host_disk_io_limit",
        },
        "file_count": len(entries),
        "total_bytes": sum(e["bytes"] for e in entries),
        "files": entries,
    }
    return manifest, tuples


def main() -> int:
    parser = argparse.ArgumentParser(description="Build AURA clean local release manifest & zip archive.")
    parser.add_argument("--release-version", default="aura-v1.0.0-m15-local")
    parser.add_argument("--manifest-out", type=Path, default=DEFAULT_MANIFEST_PATH)
    parser.add_argument("--zip-out", type=Path, default=None)
    parser.add_argument("--api-image-id", default="sha256:33c8c55b0760")
    parser.add_argument("--web-image-id", default="sha256:0f763fdf6a96")
    args = parser.parse_args()

    manifest, tuples = build_manifest(
        release_version=args.release_version,
        api_image_id=args.api_image_id,
        web_image_id=args.web_image_id,
    )
    args.manifest_out.parent.mkdir(parents=True, exist_ok=True)
    args.manifest_out.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    if args.zip_out is not None:
        args.zip_out.parent.mkdir(parents=True, exist_ok=True)
        sums_lines = [f"{digest}  {rel_posix}" for _, rel_posix, digest, _ in tuples]
        with zipfile.ZipFile(args.zip_out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for fp, rel_posix, _, _ in tuples:
                zf.write(fp, arcname=f"{args.release_version}/{rel_posix}")
            zf.writestr(
                f"{args.release_version}/docs/RELEASE_MANIFEST.json",
                json.dumps(manifest, indent=2) + "\n",
            )
            zf.writestr(
                f"{args.release_version}/SHA256SUMS.txt",
                "\n".join(sums_lines) + "\n",
            )

    print(
        json.dumps(
            {
                "ok": True,
                "release_version": args.release_version,
                "manifest_out": str(args.manifest_out),
                "zip_out": str(args.zip_out) if args.zip_out else None,
                "file_count": manifest["file_count"],
                "total_bytes": manifest["total_bytes"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
