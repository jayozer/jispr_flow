"""Install JiSpr's two local writing models via LM Studio. Does not load either model."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Model:
    label: str
    key: str
    selector: str
    flag: str
    folder: str
    weights: str
    weight_bytes: int


S1 = Model(
    "S1-mini MLX 8-bit (645 MB)",
    "s1-mini-mlx",
    "https://huggingface.co/mlx-community/S1-mini-MLX-8bit",
    "--mlx",
    "mlx-community/S1-mini-MLX-8bit",
    "model.safetensors",
    633_443_038,
)
QWEN = Model(
    "Qwen4 35B A3B Q4_K_M (37 GB)",
    "qwen/qwen4-35b-a3b",
    "qwen/qwen4-35b-a3b@q4_k_m",
    "--gguf",
    "lmstudio-community/Qwen4-35B-A3B-GGUF",
    "Qwen4-35B-A3B-Q4_K_M.gguf",
    36_078_191_840,
)
MODELS = (S1, QWEN)


def find_cli(home: Path) -> Path | None:
    # Finder launches with a minimal PATH. A first launch may not have copied lms yet.
    bundled = Path("LM Studio.app/Contents/Resources/app/.webpack/lms")
    for path in (
        home / ".lmstudio/bin/lms",
        home / ".cache/lm-studio/bin/lms",
        Path("/Applications") / bundled,
        home / "Applications" / bundled,
    ):
        if path.is_file() and os.access(path, os.X_OK):
            return path
    command = shutil.which("lms")
    return Path(command) if command else None


def on_disk(home: Path) -> set[Model]:
    """Fast offline check, including custom model folders. Never trust a cache entry alone."""
    root = home / ".lmstudio"
    try:
        index = json.loads((root / ".internal/model-index-cache.json").read_bytes())
    except (OSError, ValueError):
        index = {}
    rows = index.get("models") if isinstance(index, dict) else None
    if isinstance(rows, list):
        folders = {
            Path(row["concreteModelDirAbsolutePath"])
            for row in rows
            if isinstance(row, dict)
            and not row.get("deviceIdentifier")
            and isinstance(row.get("concreteModelDirAbsolutePath"), str)
        }
    else:
        folders = {
            base / "models" / model.folder
            for base in (root, home / ".cache/lm-studio")
            for model in MODELS
        }
    found = set()
    for folder in folders:
        for model in MODELS:
            if not folder.is_absolute() or not folder.match(model.folder):
                continue
            try:
                # These are the measured files for the known downloads. Let lms
                # decide about newer revisions, other layouts or partial files.
                if (folder / model.weights).stat().st_size != model.weight_bytes:
                    continue
                if model == S1 and not all(
                    (folder / name).is_file() for name in ("config.json", "tokenizer.json")
                ):
                    continue
                if model == QWEN and not (root / "hub/models" / model.key / "model.yaml").is_file():
                    continue
                found.add(model)
            except OSError:
                continue
    return found


def inventory(cli: Path) -> set[Model]:
    """Use installed local variants, independent of the models currently in RAM."""
    try:
        result = subprocess.run(
            [str(cli), "ls", "--llm", "--json"],
            check=True,
            capture_output=True,
            timeout=60,
        )
        rows = json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise RuntimeError("Cannot read the model list. Open LM Studio and retry.") from exc
    if not isinstance(rows, list) or any(
        not isinstance(row, dict)
        or not isinstance(row.get("modelKey"), str)
        or not row["modelKey"]
        or not isinstance(row.get("quantization") or {}, dict)
        or not isinstance(row.get("variants") or [], list)
        for row in rows
    ):
        raise RuntimeError("Unknown LM Studio model list format. Update LM Studio and retry.")
    found = set()
    for row in rows:
        if row.get("deviceIdentifier") or row.get("type", "llm") != "llm":
            continue
        key = row["modelKey"]
        quant = row.get("quantization") or {}
        variant = row.get("variants") or []
        if (
            key == S1.key
            and row.get("format") in ("mlx", "safetensors")
            and (row.get("path") == S1.folder or quant.get("bits") == 8)
        ):
            found.add(S1)
        if key == QWEN.selector or (
            key == QWEN.key
            and (
                QWEN.selector in variant
                or row.get("selectedVariant") == QWEN.selector
                or (row.get("format") == "gguf" and quant.get("name") == "Q4_K_M")
            )
        ):
            found.add(QWEN)
    return found


def ensure(home: Path, dry_run: bool = False) -> None:
    installed = on_disk(home)
    cli = find_cli(home)
    # lms ls can start the local service. Keep dry runs completely passive.
    if not dry_run and len(installed) != len(MODELS):
        if not cli:
            raise RuntimeError("Open LM Studio once to install its lms tool, then retry.")
        installed = inventory(cli)
    for model in MODELS:
        if model in installed:
            print(f"Already installed — {model.label}")
            continue
        if dry_run:
            print(f"Would check LM Studio and download if missing — {model.label}")
            continue
        print(f"Downloading {model.label} with LM Studio…", flush=True)
        try:
            subprocess.run(
                [str(cli), "get", model.selector, model.flag, "--yes"],
                check=True,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f"Download failed for {model.label}. Check disk space.") from exc
        for attempt in range(6):
            if attempt:
                time.sleep(1)
            installed = inventory(cli)
            if model in installed:
                break
        else:
            raise RuntimeError(f"LM Studio could not verify {model.label}. Check My Models.")
        print(f"Verified — {model.label}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Check files without calling lms")
    args = parser.parse_args()
    try:
        ensure(Path.home(), dry_run=args.dry_run)
    except RuntimeError as exc:
        print(f"Writing models — {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
