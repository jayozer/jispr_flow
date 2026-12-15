"""The installer must never load models, contact a real server or download in tests."""

import json
import subprocess
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from script import ensure_writing_models as installer

S1 = {
    "modelKey": "s1-mini-mlx",
    "format": "safetensors",
    "path": "mlx-community/S1-mini-MLX-8bit",
    "quantization": {"bits": 8, "name": "8bit"},
}
QWEN = {
    "modelKey": "qwen/qwen4-35b-a3b",
    "format": "gguf",
    "variants": ["qwen/qwen4-35b-a3b@q4_k_m"],
    "quantization": {"bits": 4, "name": "Q4_K_M"},
}


@pytest.fixture
def run(monkeypatch):
    fake = Mock()
    monkeypatch.setattr(installer, "find_cli", lambda home: Path("/fake/lms"))
    monkeypatch.setattr(subprocess, "run", fake)
    monkeypatch.setattr(installer.time, "sleep", lambda _: None)
    return fake


def listed(*models):
    return subprocess.CompletedProcess([], 0, json.dumps(models))


def test_offline_custom_model_folder_is_checked_without_launching_lm_studio(
    tmp_path,
    monkeypatch,
    run,
):
    studio = tmp_path / ".lmstudio"
    manifest = studio / "hub/models" / installer.QWEN.key / "model.yaml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("model: qwen/qwen4-35b-a3b")
    cache = studio / ".internal/model-index-cache.json"
    cache.parent.mkdir()
    entries = []
    for name in ("S1", "QWEN"):
        model = replace(getattr(installer, name), weight_bytes=1)
        monkeypatch.setattr(installer, name, model)
        folder = tmp_path / "External Drive" / model.folder
        folder.mkdir(parents=True)
        (folder / model.weights).write_bytes(b"x")
        (folder / "config.json").write_text("{}")
        (folder / "tokenizer.json").write_text("{}")
        entries.append({"concreteModelDirAbsolutePath": str(folder)})
    monkeypatch.setattr(installer, "MODELS", (installer.S1, installer.QWEN))
    cache.write_text(json.dumps({"models": entries}))
    installer.ensure(tmp_path)
    run.assert_not_called()
    (folder / model.weights).write_bytes(b"")
    assert installer.on_disk(tmp_path) == {installer.S1}


def test_dry_run_does_not_start_cli_or_create_folders(tmp_path, run):
    installer.ensure(tmp_path, dry_run=True)
    run.assert_not_called()
    assert not list(tmp_path.iterdir())


def test_downloads_only_missing_nonremote_variant_and_verifies_it(tmp_path, run):
    remote = {**QWEN, "deviceIdentifier": "another-mac"}
    wrong = {**QWEN, "variants": [], "quantization": {"name": "Q4_0"}}
    run.side_effect = [listed(S1, remote, wrong), None, listed(S1, QWEN)]
    installer.ensure(tmp_path)
    assert run.call_count == 3
    assert run.call_args_list[1] == call(
        ["/fake/lms", "get", "qwen/qwen4-35b-a3b@q4_k_m", "--gguf", "--yes"],
        check=True,
        stdin=subprocess.DEVNULL,
    )


def test_uses_the_full_mlx_repository_and_waits_for_index(tmp_path, run):
    run.side_effect = [listed(QWEN), None, listed(QWEN), listed(S1, QWEN)]
    installer.ensure(tmp_path)
    assert run.call_count == 4
    assert run.call_args_list[1].args[0] == [
        "/fake/lms",
        "get",
        "https://huggingface.co/mlx-community/S1-mini-MLX-8bit",
        "--mlx",
        "--yes",
    ]


def test_failed_inventory_cannot_trigger_downloads(tmp_path, run):
    run.return_value = listed({"unknown": 1})
    with pytest.raises(RuntimeError, match="format"):
        installer.ensure(tmp_path)
    run.assert_called_once()


def test_cli_success_requires_verification_of_exact_variant(tmp_path, run):
    run.return_value = listed(S1)
    with pytest.raises(RuntimeError, match="could not verify Qwen4"):
        installer.ensure(tmp_path)
    assert sum(entry.args[0][1] == "get" for entry in run.call_args_list) == 1


def test_unavailable_lms_is_actionable(tmp_path, run, monkeypatch):
    monkeypatch.setattr(installer, "find_cli", lambda home: None)
    with pytest.raises(RuntimeError, match="Open LM Studio"):
        installer.ensure(tmp_path)
    run.assert_not_called()
