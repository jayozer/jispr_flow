"""Build, sign and atomically update this Mac's bundled copy of JiSpr."""

from __future__ import annotations

import argparse
import ctypes
import fcntl
import hashlib
import os
import plistlib
import re
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = Path("/Applications/JiSpr.app")
BUNDLE_ID = "com.acrobat.jispr"
LIBRARY = Path.home() / "Library"
ROLLBACK = LIBRARY / "Application Support/JiSpr/Rollback"
REGISTER = Path(
    "/System/Library/Frameworks/CoreServices.framework/Frameworks/"
    "LaunchServices.framework/Support/lsregister"
)
MACHO = {
    bytes.fromhex(magic)
    for magic in (
        "cffaedfe",
        "cefaedfe",
        "feedface",
        "feedfacf",
        "cafebabe",
        "cafebabf",
        "bebafeca",
        "bfbafeca",
    )
}
PERMISSIONS = {"Microphone", "Accessibility", "Input Monitoring"}


def output(*args, **kwargs) -> str:
    return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT, **kwargs).strip()


def run(*args, **kwargs) -> None:
    subprocess.run(args, check=True, **kwargs)


def version(info: dict) -> tuple[int, ...]:
    if not isinstance(info, dict):
        raise ValueError("Missing app metadata.")
    if info.get("CFBundleIdentifier") != BUNDLE_ID or info.get("CFBundleExecutable") != "JiSpr":
        raise ValueError("This bundle is not JiSpr.")
    number = str(info.get("CFBundleShortVersionString", ""))
    build = str(info.get("CFBundleVersion", ""))
    if not re.fullmatch(r"\d+\.\d+\.\d+", number) or not build.isdigit():
        raise ValueError("Unrecognized JiSpr version.")
    return (*map(int, number.split(".")), int(build))


def bundle_version(app: Path) -> tuple[int, ...]:
    if app.resolve() != app or not app.is_dir():
        raise ValueError(f"Refusing to replace a link or invalid app at {app}.")
    return version(plistlib.loads((app / "Contents/Info.plist").read_bytes()))


def display(number: tuple[int, ...]) -> str:
    return ".".join(map(str, number[:3])) + f" (build {number[3]})"


def project_version() -> tuple[int, ...]:
    spec = (ROOT / "macos/JiSpr/project.yml").read_text()
    fields = dict(
        re.findall(r"^    (MARKETING_VERSION|CURRENT_PROJECT_VERSION): (\S+)$", spec, re.MULTILINE)
    )
    return version(
        {
            "CFBundleIdentifier": BUNDLE_ID,
            "CFBundleExecutable": "JiSpr",
            "CFBundleShortVersionString": fields["MARKETING_VERSION"],
            "CFBundleVersion": fields["CURRENT_PROJECT_VERSION"],
        }
    )


def verify(app: Path) -> None:
    run("/usr/bin/codesign", "--verify", "--deep", "--strict", app)


def requirement(app: Path) -> str:
    details = output("/usr/bin/codesign", "-dr-", app)
    for line in details.splitlines():
        if line.startswith("designated => "):
            return line
    raise RuntimeError("JiSpr has no verifiable signing requirement.")


def signing_identity(current: Path | None) -> str:
    listing = output("/usr/bin/security", "find-identity", "-v", "-p", "codesigning")
    identities = re.findall(
        r'\) ([0-9A-Fa-f]{40}) "(?:Apple Development|Developer ID Application):', listing
    )
    if current:
        verify(current)
        with tempfile.TemporaryDirectory() as folder:
            output("/usr/bin/codesign", "-d", "--extract-certificates", current, cwd=folder)
            leaf = Path(folder) / "codesign0"
            if leaf.is_file():
                # Keychain identifies signing certificates by their SHA-1 fingerprint.
                key = hashlib.sha1(leaf.read_bytes(), usedforsecurity=False).hexdigest().upper()
                if key in identities:
                    return key
        raise RuntimeError(
            "The current JiSpr signing identity is unavailable. To preserve permissions, "
            "the installer left the app alone. Check the original certificate in Keychain."
        )
    if not identities:
        raise RuntimeError(
            "Create an Apple Development signing certificate in Xcode → Settings → Accounts "
            "so JiSpr can keep its identity on future updates."
        )
    return identities[0]


def sign_release(app: Path, identity: str) -> None:
    resources = ROOT / "script/resources"
    engine = app / "Contents/Resources/engine"

    def sign(path: Path, entitlements: str = "") -> None:
        if not path.resolve().is_relative_to(app) or path.is_symlink():
            raise RuntimeError(f"Unexpected signing target {path}")
        options = ["--entitlements", resources / entitlements] if entitlements else []
        output(
            "/usr/bin/codesign",
            "--force",
            "--sign",
            identity,
            "--options",
            "runtime",
            "--timestamp=none",
            *options,
            path,
        )

    for path in engine.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        with path.open("rb") as binary:
            if binary.read(4) not in MACHO:
                continue
        interpreter = path.parent == engine / "python/bin" and path.name.startswith("python")
        sign(path, "python-runtime.entitlements" if interpreter else "")
    sign(app / "Contents/MacOS/jispr-apple-speech")
    sign(app, "jispr-app.entitlements")
    verify(app)


def build(folder: Path, identity: str) -> Path:
    print("Building the bundled Apple Silicon release…")
    run("xcodegen", "generate", "--spec", ROOT / "macos/JiSpr/project.yml")
    run(
        "xcodebuild",
        "-quiet",
        "-project",
        ROOT / "macos/JiSpr/JiSpr.xcodeproj",
        "-scheme",
        "JiSpr",
        "-configuration",
        "Release",
        "-derivedDataPath",
        folder,
        "-arch",
        "arm64",
        "CODE_SIGNING_ALLOWED=NO",
        "JISPR_ENGINE_PATH=",
        "JISPR_WORKING_DIRECTORY=",
        "build",
    )
    app = folder / "Build/Products/Release/JiSpr.app"
    if bundle_version(app) != project_version():
        raise RuntimeError("Unexpected version in the built application.")
    run(ROOT / "script/stage_engine.sh", app, sys.prefix)
    print("Signing the engine and app, then checking the package…")
    sign_release(app, identity)
    engine = app / "Contents/Resources/engine"
    # Run outside the checkout so source imports cannot mask a packaging failure.
    home = folder / "check"
    home.mkdir()
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "LOCAL_FLOW_DATA_DIR": str(home)}
    output(engine / "local-flow", "demo", cwd=home, env=env)
    verify(app)
    return app


def archive(app: Path, folder: Path) -> Path:
    number = bundle_version(app)
    release = ".".join(map(str, number[:3]))
    details = output("/usr/bin/codesign", "-dvvv", app)
    match = re.search(r"^CDHash=([a-f0-9]{8})", details, re.MULTILINE)
    if not match:
        raise RuntimeError("Could not identify the installed build for rollback.")
    name = f"JiSpr-{release}-build{number[3]}-{match[1]}.zip"
    target = ROLLBACK / name
    print(f"Saving a rollback copy of JiSpr {display(number)}…")
    temp = folder / name
    run(
        "/usr/bin/ditto",
        "-c",
        "-k",
        "--sequesterRsrc",
        "--keepParent",
        "--zlibCompressionLevel",
        "1",
        app,
        temp,
    )
    temp.chmod(0o600)
    with zipfile.ZipFile(temp) as saved:
        if (
            saved.testzip()
            or version(plistlib.loads(saved.read("JiSpr.app/Contents/Info.plist"))) != number
        ):
            raise RuntimeError("The rollback archive did not pass verification.")
    ROLLBACK.mkdir(parents=True, exist_ok=True)
    if ROLLBACK.resolve() != ROLLBACK or target.is_symlink():
        raise RuntimeError("Unexpected link at the rollback destination.")
    temp.replace(target)
    return target


def old_copies(latest: tuple[int, ...]) -> list[Path]:
    # Avoid recursive scans of personal folders, mounted backups and the Trash.
    candidates = set()
    for directory in (
        APP.parent,
        *(Path.home() / n for n in ("Applications", "Downloads", "Desktop")),
    ):
        candidates.update(directory.glob("*.app"))
    for directory in (ROOT / "build", LIBRARY / "Developer/Xcode/DerivedData"):
        candidates.update(directory.glob("*/Build/Products/*/JiSpr.app"))
    candidates.update((ROOT / "build").glob("*/DerivedData/Build/Products/*/JiSpr.app"))
    candidates.update((ROOT / "build").glob("*/dmg-root/JiSpr.app"))
    older = []
    for item in sorted(candidates - {APP}):
        try:
            if APP.exists() and item.samefile(APP):
                continue
            if bundle_version(item) <= latest:
                older.append(item)
        except (ValueError, OSError, plistlib.InvalidFileException):
            continue
    # Only JiSpr's own packaging output is eligible for installer cleanup.
    for path in (ROOT / "dist").glob("JiSpr-*-arm64.dmg"):
        match = re.fullmatch(r"JiSpr-(\d+)\.(\d+)\.(\d+)-arm64\.dmg", path.name)
        if match and path.resolve() == path and path.is_file():
            if tuple(map(int, match.groups())) < latest[:3]:
                older.append(path)
    return older


def managed_archives() -> dict[Path, tuple[int, ...]]:
    versions = {}
    for path in ROLLBACK.glob("JiSpr-*-build*-*.zip"):
        if path.resolve() != path or not re.fullmatch(
            r"JiSpr-\d+\.\d+\.\d+-build\d+-[0-9a-f]{8}\.zip", path.name
        ):
            continue
        try:
            with zipfile.ZipFile(path) as z:
                previous = version(plistlib.loads(z.read("JiSpr.app/Contents/Info.plist")))
            versions[path] = previous
        except (KeyError, ValueError, OSError, zipfile.BadZipFile, plistlib.InvalidFileException):
            continue
    return versions


def old_archives(keep: Path, latest: tuple[int, ...]) -> list[Path]:
    return [
        path
        for path, number in managed_archives().items()
        if number <= latest and path != keep and not path.samefile(keep)
    ]


def previous_release(latest: tuple[int, ...]) -> Path | None:
    # Reinstalling a build should never rotate away the last distinct version.
    archives = sorted((number, path) for path, number in managed_archives().items())
    for number, path in reversed(archives):
        if number >= latest:
            continue
        try:
            with zipfile.ZipFile(path) as saved:
                if "JiSpr.app/Contents/MacOS/JiSpr" in saved.namelist() and not saved.testzip():
                    return path
        except (OSError, zipfile.BadZipFile):
            continue
    return None


def register(app: Path, flag: str) -> None:
    if REGISTER.is_file():
        subprocess.run([REGISTER, flag, app], capture_output=True, check=False)


def trash(paths: list[Path]) -> None:
    from Foundation import NSURL, NSFileManager

    for path in paths:
        if not path.exists() or path == APP or path.resolve() != path or path.samefile(APP):
            continue
        if path.suffix == ".app":
            register(path, "-u")
        ok, moved, error = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(
            NSURL.fileURLWithPath_(str(path)), None, None
        )
        if ok:
            # Launch Services can follow the old bundle by its filesystem ID.
            if path.suffix == ".app" and moved:
                register(Path(moved.path()), "-u")
            print(f"Moved to Trash: {path}")
        else:
            print(f"Could not move {path} to Trash: {error}", file=sys.stderr)


def running_apps():
    from AppKit import NSRunningApplication

    return NSRunningApplication.runningApplicationsWithBundleIdentifier_(BUNDLE_ID)


def wait_for(condition, message: str, seconds: int = 15) -> None:
    from Foundation import NSDate, NSRunLoop

    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() >= deadline:
            raise RuntimeError(message)
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.15))


def engine_running() -> bool:
    prefix = str(APP / "Contents/Resources/engine") + "/"
    return any(
        line.strip().startswith(prefix)
        for line in output("/bin/ps", "-ax", "-o", "comm=").splitlines()
    )


def quit_installed() -> None:
    for process in running_apps():
        if not process.bundleURL() or Path(process.bundleURL().path()) != APP:
            raise RuntimeError("Quit the other copy of JiSpr before updating.")
        if not process.terminate():
            raise RuntimeError("JiSpr could not close. Finish dictating and quit JiSpr.")
    wait_for(
        lambda: not running_apps() and not engine_running(),
        "JiSpr is still closing. Quit JiSpr and try again.",
    )


def permissions(folder: Path) -> dict[str, str]:
    # Launch Services attributes the preflight results to JiSpr itself.
    if running_apps():
        raise RuntimeError("JiSpr reopened during the permission check.")
    with tempfile.NamedTemporaryFile(dir=folder) as report:
        # open -W may return a nonzero exit when the reporting process exits very quickly.
        subprocess.run(
            [
                "/usr/bin/open",
                "-g",
                "-W",
                "--stdout",
                report.name,
                APP,
                "--args",
                "--check-permissions",
            ],
            timeout=20,
            capture_output=True,
            check=False,
        )
        lines = Path(report.name).read_text().splitlines()
    access = dict(line.split(": ", 1) for line in lines if ": " in line)
    valid = {"granted", "not granted", "denied", "restricted", "not requested"}
    if access.keys() != PERMISSIONS or not set(access.values()) <= valid:
        raise RuntimeError("Could not verify JiSpr's privacy permissions.")
    wait_for(lambda: not running_apps(), "The permission check is still running.")
    print("  " + " · ".join(lines))
    return access


def check_grants(before: dict[str, str], after: dict[str, str]) -> None:
    lost = [
        key for key, value in before.items() if value == "granted" and after.get(key) != "granted"
    ]
    if lost:
        raise RuntimeError("Permissions changed for " + ", ".join(lost))


def exchange(source: Path, destination: Path) -> None:
    """Swap two bundles in one filesystem operation, without a missing-app window."""
    swap = ctypes.CDLL(None, use_errno=True).renamex_np
    swap.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    swap.restype = ctypes.c_int
    if swap(os.fsencode(source), os.fsencode(destination), 0x02):  # RENAME_SWAP
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def launch() -> None:
    register(APP, "-f")
    run("/usr/bin/open", APP)
    wait_for(
        lambda: (
            any(
                p.isFinishedLaunching() and p.bundleURL() and Path(p.bundleURL().path()) == APP
                for p in running_apps()
            )
            and engine_running()
        ),
        "The installed app or its bundled engine failed to start.",
        seconds=25,
    )


def update(candidate: Path, folder: Path, current: bool) -> Path | None:
    saved = None
    if current:
        if requirement(candidate) != requirement(APP):
            raise RuntimeError("Signing identity changed. The installed app was left intact.")
        number = bundle_version(APP)
        if bundle_version(candidate) == number:
            saved = previous_release(number)
        if saved is None:
            saved = archive(APP, folder)
    register(candidate, "-u")
    was_running = bool(running_apps())
    quit_installed()
    swapped = False
    try:
        before = {}
        if current:
            if b"--check-permissions" in (APP / "Contents/MacOS/JiSpr").read_bytes():
                print("Checking permissions before the update…")
                before = permissions(folder)
            exchange(candidate, APP)
        else:
            if APP.exists() or APP.is_symlink():
                raise RuntimeError("A JiSpr installation appeared during the build.")
            candidate.rename(APP)
        swapped = True
        verify(APP)
        register(APP, "-f")
        print("Checking permissions on the installed app…")
        check_grants(before, permissions(folder))
        launch()
    except BaseException:
        if swapped:
            print("Update failed. Restoring the previous state…", file=sys.stderr)
            try:
                quit_installed()
            finally:
                if current:
                    exchange(candidate, APP)
                    register(APP, "-f")
                else:
                    APP.rename(candidate)
        if was_running and current and not running_apps():
            launch()
        raise
    return saved


def install(dry_run: bool) -> None:
    latest = project_version()
    current = APP.exists() or APP.is_symlink()
    installed_version = bundle_version(APP) if current else None
    if installed_version and installed_version > latest:
        raise RuntimeError("This checkout is older than the installed JiSpr. Skipping downgrade.")
    print(f"JiSpr {display(latest)} → {APP}")
    if not os.access(APP.parent, os.W_OK):
        raise RuntimeError("The current account needs write access to Applications.")
    identity = signing_identity(APP if current else None)
    print("Signing identity available. The installer never resets macOS permissions.")
    run(
        sys.executable,
        "-IB",
        ROOT / "script/ensure_writing_models.py",
        *(["--dry-run"] if dry_run else []),
    )
    if dry_run:
        for path in old_copies(latest):
            print(f"Would move to Trash after a successful update: {path}")
        print("Preview only. No builds, downloads or app changes.")
        return

    # Private staging on the same volume makes the swap reversible, even for paths
    # containing spaces. Keep both the old app and its archive until launch succeeds.
    with tempfile.TemporaryDirectory(prefix="JiSpr-", dir=LIBRARY / "Caches") as temp:
        folder = Path(temp).resolve()
        if folder.stat().st_dev != APP.parent.stat().st_dev:
            raise RuntimeError("Applications and the staging folder must be on the same volume.")
        candidate = build(folder, identity)
        if current and bundle_version(APP) != installed_version:
            raise RuntimeError("The installed version changed during the build. Retry the update.")
        saved = update(candidate, folder, current)
        print(f"JiSpr {display(latest)} is running from Applications.")
        if saved:
            print(f"Previous version saved at {saved}")
        stale = old_copies(latest)
        if saved:
            stale.extend(old_archives(saved, latest))
        trash(stale)
        register(APP, "-f")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        if sys.platform != "darwin" or os.geteuid() == 0:
            raise RuntimeError("Run Install JiSpr.command as your usual Mac user.")
        os.chdir(ROOT)
        # An advisory lock on this file leaves no state on disk and is released on exit.
        with Path(__file__).open() as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("A JiSpr installation is already running.") from exc
            install(args.dry_run)
    except (
        RuntimeError,
        OSError,
        subprocess.SubprocessError,
        ValueError,
        zipfile.BadZipFile,
        plistlib.InvalidFileException,
    ) as error:
        if isinstance(error, subprocess.CalledProcessError) and error.output:
            print(error.output, file=sys.stderr)
        print(f"JiSpr installer: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
