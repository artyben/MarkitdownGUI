"""Build-time model acquisition — Requirement A1, control 4.

Both RapidOCR and RapidTable fetch their models from the internet on first use. That is
incompatible with an offline product, so this script acquires every model **once, on the build
machine**, records its SHA-256, and places it under ``resources/models/``. The application then
loads models from those local paths and never reaches the download code path.

This script is the ONLY part of the project permitted to touch the network, it is never shipped,
and it does not import the engine (whose egress guard would, correctly, block it).

Run from the project root, in the build environment:

    python tools\\fetch_models.py

Verify without downloading:

    python tools\\fetch_models.py --verify
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = PROJECT_ROOT / "resources" / "models"
MANIFEST = PROJECT_ROOT / "resources" / "models" / "MANIFEST.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def collect_ocr_models() -> list[Path]:
    """RapidOCR ships or caches its models inside its own package directory."""
    import rapidocr

    source_dir = Path(rapidocr.__file__).parent / "models"
    if not source_dir.is_dir():
        raise SystemExit("RapidOCR model directory not found; is rapidocr installed?")
    return sorted(source_dir.glob("*.onnx"))


def collect_table_model() -> Path:
    """Trigger RapidTable's own acquisition, then locate the resulting file.

    Constructing RapidTable downloads the SLANet+ model if absent. We deliberately do this here,
    on the build machine, so it never happens at runtime.
    """
    from rapid_table import ModelType, RapidTable, RapidTableInput

    RapidTable(RapidTableInput(model_type=ModelType.SLANETPLUS, use_ocr=False))

    import rapid_table

    package_dir = Path(rapid_table.__file__).parent
    candidates = sorted(package_dir.rglob("*.onnx"))
    if not candidates:
        # Some versions cache outside the package.
        for root in (Path.home() / ".rapid_table", Path.home() / ".cache" / "rapid_table"):
            if root.is_dir():
                candidates = sorted(root.rglob("*.onnx"))
                if candidates:
                    break
    if not candidates:
        raise SystemExit("SLANet+ table model could not be located after download.")
    return max(candidates, key=lambda p: p.stat().st_size)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--verify",
        action="store_true",
        help="check bundled models against the manifest without downloading",
    )
    args = parser.parse_args()

    if args.verify:
        return verify()

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, dict[str, object]] = {}

    print("Acquiring OCR models...")
    sources = collect_ocr_models()

    print("Acquiring table-structure model...")
    try:
        sources.append(collect_table_model())
    except SystemExit as exc:
        print(f"  WARNING: {exc}")
        print("  Table recognition will be unavailable in this build.")

    for source in sources:
        target = MODELS_DIR / source.name
        if not target.exists() or sha256(source) != sha256(target):
            shutil.copy2(source, target)
        digest = sha256(target)
        manifest[source.name] = {"sha256": digest, "bytes": target.stat().st_size}
        print(f"  {source.name:44s} {target.stat().st_size / 1e6:6.1f} MB  {digest[:16]}...")

    MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    total = sum(int(entry["bytes"]) for entry in manifest.values())
    print(f"\n{len(manifest)} model(s), {total / 1e6:.1f} MB total")
    print(f"Manifest: {MANIFEST}")
    return 0


def verify() -> int:
    """Confirm every bundled model matches its recorded hash. Run as a build gate."""
    if not MANIFEST.exists():
        print("No manifest. Run without --verify first.")
        return 1
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    failures = 0
    for name, entry in manifest.items():
        path = MODELS_DIR / name
        if not path.is_file():
            print(f"  MISSING  {name}")
            failures += 1
            continue
        actual = sha256(path)
        if actual != entry["sha256"]:
            print(f"  MISMATCH {name}")
            failures += 1
        else:
            print(f"  OK       {name}")
    print(f"\n{len(manifest) - failures}/{len(manifest)} model(s) verified")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
