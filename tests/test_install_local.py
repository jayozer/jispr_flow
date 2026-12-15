"""Installer behavior with temporary app bundles. No keychain or live app access."""

from __future__ import annotations

import plistlib
import zipfile
from pathlib import Path
from unittest.mock import Mock

import pytest

from script import install_local as installer


def info(build: int, bundle_id: str = installer.BUNDLE_ID) -> bytes:
    return plistlib.dumps(
        {
            "CFBundleIdentifier": bundle_id,
            "CFBundleExecutable": "JiSpr",
            "CFBundleShortVersionString": f"0.1.{build}",
            "CFBundleVersion": str(build),
        }
    )


def bundle(path: Path, build: int, bundle_id: str = installer.BUNDLE_ID) -> Path:
    (path / "Contents/MacOS").mkdir(parents=True)
    (path / "Contents/Info.plist").write_bytes(info(build, bundle_id))
    (path / "Contents/MacOS/JiSpr").write_bytes(b"--check-permissions")
    return path


@pytest.fixture
def local_apps(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    install = bundle(root / "Applications/JiSpr.app", 3)
    monkeypatch.setattr(installer, "APP", install)
    monkeypatch.setattr(installer, "ROOT", root)
    monkeypatch.setattr(installer, "LIBRARY", root / "Library")
    monkeypatch.setattr(installer, "ROLLBACK", root / "Library/Rollback")
    monkeypatch.setattr(Path, "home", lambda: root)
    return root


def test_only_confirmed_jispr_copies_are_cleanup_candidates(local_apps):
    root = local_apps
    bundle(root / "Applications/JiSpr backup.app", 1, "com.other")
    bundle(root / "Downloads/JiSpr.app", 7)
    old = bundle(root / "Desktop/JiSpr old.app", 1)
    debug = bundle(root / "build/Test/Build/Products/Debug/JiSpr.app", 4)
    (root / "Applications/Alias.app").symlink_to(old)
    (root / "Applications/broken.app").mkdir()
    bundle(root / "Documents/Private/JiSpr.app", 2)
    dist = root / "dist"
    dist.mkdir()
    legacy = dist / "JiSpr-0.1.1-arm64.dmg"
    legacy.touch()
    (dist / "JiSpr-0.1.6-arm64.dmg").touch()
    (dist / "JiSpr-personal-arm64.dmg").touch()
    assert set(installer.old_copies((0, 1, 4, 4))) == {old, debug, legacy}


def test_archive_rotation_verifies_contents_and_preserves_latest(local_apps):
    backups = installer.ROLLBACK
    backups.mkdir(parents=True)
    paths = []
    for number in [1, 3, 7]:
        archive = backups / f"JiSpr-0.1.{number}-build{number}-abc01234.zip"
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("JiSpr.app/Contents/Info.plist", info(number))
        paths.append(archive)
    (backups / "JiSpr-0.1.1-build1-abc05678.zip").write_bytes(b"broken")
    with zipfile.ZipFile(backups / "JiSpr-0.1.1-build1-abc01111.zip", "w") as z:
        z.writestr("JiSpr.app/Contents/Info.plist", info(1, "com.other"))
    assert installer.old_archives(paths[1], (0, 1, 4, 4)) == [paths[0]]


@pytest.fixture
def deployment(local_apps, monkeypatch):
    candidate = bundle(local_apps / "staging/JiSpr.app", 4)
    actions = Mock()
    for name in (
        "register",
        "verify",
        "launch",
        "quit_installed",
        "archive",
        "permissions",
        "requirement",
        "running_apps",
        "exchange",
    ):
        monkeypatch.setattr(installer, name, getattr(actions, name))
    actions.running_apps.return_value = []
    actions.requirement.return_value = "test requirement"
    actions.archive.return_value = local_apps / "verified.zip"
    actions.permissions.return_value = dict.fromkeys(installer.PERMISSIONS, "granted")

    def swap(a, b):
        tmp = local_apps / "swap"
        a.rename(tmp)
        b.rename(a)
        tmp.rename(b)

    actions.exchange.side_effect = swap
    return candidate, actions


def test_update_installs_after_verification_and_keeps_previous_copy(deployment):
    candidate, actions = deployment
    saved = installer.update(candidate, candidate.parent, current=True)
    assert saved == actions.archive.return_value
    assert installer.bundle_version(installer.APP)[-1] == 4
    assert installer.bundle_version(candidate)[-1] == 3
    assert actions.permissions.call_count == 2
    actions.verify.assert_called_once_with(installer.APP)
    actions.launch.assert_called_once()


def test_signing_mismatch_does_not_touch_running_app(deployment):
    candidate, actions = deployment
    actions.requirement.side_effect = ["previous", "different"]
    with pytest.raises(RuntimeError, match="Signing identity"):
        installer.update(candidate, candidate.parent, current=True)
    actions.quit_installed.assert_not_called()
    actions.exchange.assert_not_called()


def test_repeat_install_keeps_previous_distinct_release(deployment):
    candidate, actions = deployment
    (candidate / "Contents/Info.plist").write_bytes(info(3))
    installer.ROLLBACK.mkdir(parents=True)
    earlier = installer.ROLLBACK / "JiSpr-0.1.2-build2-abc01234.zip"
    with zipfile.ZipFile(earlier, "w") as z:
        z.writestr("JiSpr.app/Contents/Info.plist", info(2))
        z.writestr("JiSpr.app/Contents/MacOS/JiSpr", b"binary")
    assert installer.update(candidate, candidate.parent, current=True) == earlier
    actions.archive.assert_not_called()
    assert installer.old_archives(earlier, (0, 1, 3, 3)) == []


@pytest.mark.parametrize("failure", ["verification", "permissions", "launch"])
def test_restore_previous_app_when_post_install_checks_fail(deployment, failure):
    candidate, actions = deployment
    if failure == "permissions":
        actions.permissions.side_effect = [{"Microphone": "granted"}, {"Microphone": "denied"}]
    elif failure == "verification":
        actions.verify.side_effect = RuntimeError("Verification failed")
    else:
        actions.launch.side_effect = RuntimeError("Launch failed")
    with pytest.raises(RuntimeError):
        installer.update(candidate, candidate.parent, current=True)
    assert installer.bundle_version(installer.APP)[-1] == 3
    assert actions.exchange.call_count == 2


def test_failed_backup_leaves_installed_app_open(deployment):
    candidate, actions = deployment
    actions.archive.side_effect = OSError("No space")
    with pytest.raises(OSError):
        installer.update(candidate, candidate.parent, current=True)
    actions.quit_installed.assert_not_called()
    actions.exchange.assert_not_called()


def test_first_install_skips_backup_and_checks_permissions(deployment):
    candidate, actions = deployment
    installer.APP.rename(installer.APP.with_suffix(".old"))
    assert installer.update(candidate, candidate.parent, current=False) is None
    assert installer.bundle_version(installer.APP)[-1] == 4
    actions.archive.assert_not_called()
    actions.permissions.assert_called_once()
    actions.launch.assert_called_once()
