r"""Acquire the machine-learning models at build time.

Both recognition libraries fetch their models from the internet on first use. That is
incompatible with an application that makes no network connections, so this script acquires every
model once, on the build machine, records its SHA-256 and places it under ``resources/models/``.
The application then loads models from those paths and never reaches the download code.

This script is the only part of the project permitted to use the network. It is never shipped,
and it does not import the engine, whose egress guard would correctly block it.

Run from the project root, in the build environment::

    python tools\fetch_models.py
    python tools\fetch_models.py --verify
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
MANIFEST = MODELS_DIR / "MANIFEST.json"

#: Bytes read at a time when hashing, to bound memory on large model files.
_HASH_CHUNK_BYTES = 1024 * 1024


def sha256(path: Path) -> str:
    """Return the uppercase SHA-256 digest of a file.

    Args:
        path: File to hash.

    Returns:
        The digest as uppercase hexadecimal.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def collect_ocr_models() -> list[Path]:
    """Locate the recognition models in the installed library.

    Returns:
        The model files found, sorted by name.

    Raises:
        SystemExit: If the library's model directory does not exist.
    """
    import rapidocr  # noqa: PLC0415  (build-time only; never imported by the application)

    source_dir = Path(rapidocr.__file__).parent / "models"
    if not source_dir.is_dir():
        message = "RapidOCR model directory not found; is rapidocr installed?"
        raise SystemExit(message)
    return sorted(source_dir.glob("*.onnx"))


def collect_table_model() -> Path:
    """Acquire the table-structure model and locate the resulting file.

    Constructing the recogniser downloads the model if it is absent. That is done here, on the
    build machine, so that it never happens at runtime.

    Returns:
        The largest model file found, which is the table model.

    Raises:
        SystemExit: If no model file can be located after the download.
    """
    import rapid_table  # noqa: PLC0415  (build-time only; never imported by the application)
    from rapid_table import (  # noqa: PLC0415  (build-time only)
        ModelType,
        RapidTable,
        RapidTableInput,
    )

    RapidTable(RapidTableInput(model_type=ModelType.SLANETPLUS, use_ocr=False))

    package_dir = Path(rapid_table.__file__).parent
    candidates = sorted(package_dir.rglob("*.onnx"))
    if not candidates:
        # Some versions cache outside the package directory.
        for root in (Path.home() / ".rapid_table", Path.home() / ".cache" / "rapid_table"):
            if root.is_dir():
                candidates = sorted(root.rglob("*.onnx"))
                if candidates:
                    break
    if not candidates:
        message = "SLANet+ table model could not be located after download."
        raise SystemExit(message)
    return max(candidates, key=lambda path: path.stat().st_size)


def fetch() -> int:
    """Acquire every model, copy it into the project and record its digest.

    Returns:
        0 on success.
    """
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, dict[str, object]] = {}

    print("Acquiring recognition models...")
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
    total = sum(int(str(entry["bytes"])) for entry in manifest.values())
    print(f"\n{len(manifest)} model(s), {total / 1e6:.1f} MB total")
    print(f"Manifest: {MANIFEST}")
    return 0


def verify() -> int:
    """Confirm every bundled model matches its recorded digest.

    Returns:
        0 if every model matches, 1 otherwise.
    """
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
        elif sha256(path) != entry["sha256"]:
            print(f"  MISMATCH {name}")
            failures += 1
        else:
            print(f"  OK       {name}")
    print(f"\n{len(manifest) - failures}/{len(manifest)} model(s) verified")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    """Parse arguments and run the requested action.

    Args:
        argv: Arguments, excluding the program name. Defaults to the command line, so the
            release build can call this directly rather than launching it as a program.

    Returns:
        The process exit code.
    """
    parser = argparse.ArgumentParser(description="Acquire or verify the bundled models.")
    parser.add_argument(
        "--verify",
        action="store_true",
        help="check bundled models against the manifest without downloading",
    )
    args = parser.parse_args(argv)
    return verify() if args.verify else fetch()


if __name__ == "__main__":
    sys.exit(main())
