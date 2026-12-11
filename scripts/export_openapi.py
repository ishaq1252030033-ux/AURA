"""Export deterministic OpenAPI schema from FastAPI or verify zero contract drift."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_API_ROOT = _REPO_ROOT / "apps" / "api"
if str(_API_ROOT) not in sys.path:
    sys.path.insert(0, str(_API_ROOT))

from app.main import create_app  # noqa: E402

DEFAULT_SCHEMA_PATH = _REPO_ROOT / "docs" / "openapi.json"


def build_deterministic_openapi_json() -> str:
    app = create_app()
    spec = app.openapi()
    return json.dumps(spec, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Export or verify AURA OpenAPI JSON schema.")
    parser.add_argument("--out", type=Path, default=DEFAULT_SCHEMA_PATH)
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify committed OpenAPI JSON matches FastAPI without modifying files.",
    )
    args = parser.parse_args()

    rendered = build_deterministic_openapi_json()
    if args.check:
        if not args.out.is_file():
            print(f"CONTRACT_DRIFT_MISSING: {args.out} does not exist.", file=sys.stderr)
            return 1
        existing = args.out.read_text(encoding="utf-8")
        if existing != rendered:
            print(
                f"CONTRACT_DRIFT_DETECTED: {args.out} is out of date with FastAPI routes/schemas. "
                "Re-run scripts/export_openapi.py and pnpm run generate:types.",
                file=sys.stderr,
            )
            return 1
        print(f"OPENAPI_CONTRACT_OK ({args.out})")
        return 0

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(rendered, encoding="utf-8")
    print(f"OPENAPI_EXPORTED ({args.out})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
