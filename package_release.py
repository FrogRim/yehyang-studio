"""Build versioned download assets from a verified portable stage.

The editor and installer must be rebuilt before this command. Large models are
separate, hash-pinned downloads, so an editor update can reuse the model cache.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import zipfile
from pathlib import Path

import package_portable as portable


ROOT = Path(__file__).resolve().parent
VERSION = "0.4.0"
REPOSITORY = "FrogRim/yehyang-studio"
MAX_ASSET_SIZE = 2 * 1024**3
WEBVIEW2_FILES = {
    "Microsoft.Web.WebView2.Core.dll": "43319abb99f77a74cc7e05c987e8e3dc9029bfd95bb2bbb9eef61c4976998313",
    "Microsoft.Web.WebView2.Wpf.dll": "bacbc2252b260d20329b8bedc09390e61df21b7e8aef3fc1411862d86ddbae03",
    "WebView2Loader.dll": "37996d81f0f3a13e93549f74f722fce25d70b00e93e4a470c34b75d7231bfd1d",
}
MODEL_ASSETS = (
    {
        "id": "qwen", "kind": "file",
        "url": "https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/b0bd07786f94b700012140fd9263b2de83d4f97b/Qwen3.5-4B-Q4_K_M.gguf",
        "sha256": "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4",
        "size": 2740937888, "target": "vendor/qwen/Qwen3.5-4B-Q4_K_M.gguf",
    },
    {
        "id": "mmproj", "kind": "file",
        "url": "https://huggingface.co/unsloth/Qwen3.5-4B-GGUF/resolve/b0bd07786f94b700012140fd9263b2de83d4f97b/mmproj-F16.gguf",
        "sha256": "cd88edcf8d031894960bb0c9c5b9b7e1fea6ebee02b9f7ce925a00d12891f864",
        "size": 672423616, "target": "vendor/qwen/mmproj-F16.gguf",
    },
)
FFMPEG_ASSET = {
    "id": "ffmpeg", "kind": "zip",
    "url": "https://github.com/GyanD/codexffmpeg/releases/download/8.1.1/ffmpeg-8.1.1-full_build.zip",
    "sha256": "49b28c5f16addd40239a66949973458769b7056fb7752c30ac0d53389d09a552",
    "size": 252194496,
    "files": {
        "ffmpeg-8.1.1-full_build/bin/ffmpeg.exe": "vendor/ffmpeg/ffmpeg.exe",
        "ffmpeg-8.1.1-full_build/bin/ffprobe.exe": "vendor/ffmpeg/ffprobe.exe",
        "ffmpeg-8.1.1-full_build/LICENSE": "licenses/FFmpeg-GPL-3.txt",
        "ffmpeg-8.1.1-full_build/README.txt": "licenses/FFmpeg-build-and-source.txt",
    },
}
WHISPER_ASSET = {
    "id": "whisper", "kind": "file",
    "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/0b364b566045a405be7225ee1e415a073e04da77/ggml-small-q5_1.bin",
    "sha256": "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb",
    "size": 190085487, "target": "vendor/whisper/ggml-model.bin",
}


class ReleaseError(ValueError):
    pass


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def check_plain(path):
    """Do not follow links or junctions into private or unrelated directories."""
    flags = path.lstat()
    if path.is_symlink() or getattr(flags, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ReleaseError(f"A release input must not be a link or junction: {path}")


def safe_name(name):
    parts = name.split("/")
    if not name or "\\" in name or ":" in name or any(p in {"", ".", ".."} for p in parts):
        raise ReleaseError(f"Unsafe archive path: {name!r}")
    if any(part.rstrip(" .") != part for part in parts):
        raise ReleaseError(f"Ambiguous Windows archive path: {name!r}")
    if any(re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", p) for p in parts):
        raise ReleaseError(f"Reserved Windows archive path: {name!r}")
    return name


def verify_zip(path, expected):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(n.casefold() for n in names)) or set(names) != set(expected):
            raise ReleaseError("The core ZIP file list differs from the release inputs.")
        for name in names:
            safe_name(name)
            with archive.open(name) as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected[name]:
                    raise ReleaseError(f"Core ZIP checksum mismatch: {name}")


def write_core(path, inputs, generated):
    """Use fixed ZIP metadata and validate the bytes that will be uploaded."""
    names = sorted(set(inputs) | set(generated))
    if len(names) != len(set(n.casefold() for n in names)) or set(inputs) & set(generated):
        raise ReleaseError("The core ZIP has conflicting filenames.")
    expected = {}
    with zipfile.ZipFile(path, "w") as archive:
        for name in names:
            safe_name(name)
            if name in inputs:
                source = inputs[name]
                check_plain(source)
                expected[name] = digest(source)
                portable.write_zip_entry(archive, name, source)
            else:
                data = generated[name]
                entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                entry.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(entry, data)
                expected[name] = hashlib.sha256(data).hexdigest()
    verify_zip(path, expected)
    return expected


def core_inputs(stage, app_exe, installer):
    """Only known runtime directories enter the public application archive."""
    check_plain(stage)
    record = portable.verify_folder(stage, True)
    inputs = {}
    for name in record["files"]:
        safe_name(name)
        if name.startswith(("runtime/", "vendor/filmcraft/", "vendor/qwen/", "vendor/whisper/")):
            if name.endswith(".gguf") or name in {"vendor/whisper/ggml-model.bin", "vendor/whisper/ORIGIN.txt"}:
                continue
            inputs[name] = stage / name
        elif name == "licenses/Python-LICENSE.txt":
            inputs[name] = stage / name
    for source in sorted((ROOT / "church").glob("*.py")):
        inputs["church/" + source.name] = source
    inputs.update({
        "예향Studio.exe": app_exe,
        "YehyangStudio-Setup.exe": installer,
        "LICENSE": ROOT / "LICENSE",
        "THIRD_PARTY.md": ROOT / "THIRD_PARTY.md",
        "사용안내.txt": ROOT / "release/사용안내.txt",
        "licenses/OPEN-SOURCE.txt": ROOT / "release/OPEN-SOURCE.txt",
        "vendor/whisper/ORIGIN.txt": ROOT / "release/WHISPER-ORIGIN.txt",
        "licenses/WebView2-SDK-LICENSE.txt": ROOT / "licenses/WebView2-SDK-LICENSE.txt",
        "licenses/WebView2-SDK-NOTICE.txt": ROOT / "licenses/WebView2-SDK-NOTICE.txt",
    })
    for name, expected in WEBVIEW2_FILES.items():
        source = ROOT / "vendor/webview2" / name
        if not source.is_file() or digest(source) != expected:
            raise ReleaseError(f"Run scripts/Get-TestDependencies.ps1: {source} is missing or is not the pinned WebView2 SDK file.")
        inputs[name] = source
    required = {"runtime/python.exe", "runtime/python311.zip", "vendor/filmcraft/filmcraft-cli.exe",
                "vendor/qwen/llama-completion.exe", "vendor/qwen/llama-mtmd-cli.exe",
                "vendor/whisper/whisper-cli.exe", "church/service.py", *WEBVIEW2_FILES}
    if not required <= inputs.keys():
        raise ReleaseError(f"The stage is missing required runtime files: {sorted(required - inputs.keys())}")
    for source in inputs.values():
        if not source.is_file():
            raise ReleaseError(f"Missing release input: {source}")
        check_plain(source)
    return inputs


def file_asset(path, version, **extra):
    return {
        "url": f"https://github.com/{REPOSITORY}/releases/download/v{version}/{path.name}",
        "size": path.stat().st_size, "sha256": digest(path), **extra,
    }


def copy_verified(source, target, expected, size):
    if source.stat().st_size != size or digest(source) != expected:
        raise ReleaseError(f"The release asset has an unexpected size or SHA-256: {source}")
    shutil.copyfile(source, target)
    if target.stat().st_size != size or digest(target) != expected:
        raise ReleaseError(f"Release asset copy failed verification: {target}")


def build(stage, installer, app_exe, version, output):
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ReleaseError("Use a release version with three numbers, for example 0.1.0.")
    if not output.resolve().is_relative_to(ROOT / "dist"):
        raise ReleaseError("Release output must be inside this workspace's dist directory.")
    current = output
    while current != ROOT:
        if current.exists():
            check_plain(current)
        current = current.parent
    inputs = core_inputs(stage, app_exe, installer)
    generated = {"release.json": json_bytes({"version": version, "repository": REPOSITORY})}
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".release-stage-", dir=output.parent) as folder:
        candidate = Path(folder)
        core = candidate / f"YehyangStudio-Core-{version}.zip"
        expected = write_core(core, inputs, generated)
        print(f"PASS  Core ZIP verified: {len(expected)} files, {core.stat().st_size:,} bytes", flush=True)
        setup = candidate / f"YehyangStudio-Setup-{version}.exe"
        copy_verified(installer, setup, digest(installer), installer.stat().st_size)
        manifest = {
            "schema": 1, "version": version, "entry": "예향Studio.exe", "repository": REPOSITORY,
            "assets": [
                file_asset(core, version, id="core", kind="zip"),
                *MODEL_ASSETS,
                WHISPER_ASSET,
                FFMPEG_ASSET,
            ],
        }
        (candidate / "install-manifest.json").write_bytes(json_bytes(manifest))
        paths = sorted(candidate.iterdir())
        for path in paths:
            if path.stat().st_size >= MAX_ASSET_SIZE:
                raise ReleaseError(f"GitHub release asset must be smaller than 2 GiB: {path.name}")
        checksums = "".join(f"{digest(path)}  {path.name}\n" for path in paths)
        (candidate / "SHA256SUMS").write_text(checksums, encoding="ascii", newline="\n")
        # The manifest is installed last, after all payloads have been verified.
        for path in sorted(candidate.iterdir(), key=lambda p: (p.name == "install-manifest.json", p.name)):
            destination = output / path.name
            if destination.exists():
                check_plain(destination)
            os.replace(path, destination)
    print(f"PASS  Release assets ready: {output}", flush=True)
    print(checksums, end="", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, default=ROOT / "dist/예향Studio-로컬AI")
    parser.add_argument("--installer", required=True, type=Path)
    parser.add_argument("--app-exe", required=True, type=Path)
    parser.add_argument("--version", default=VERSION)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    build(args.stage.resolve(), args.installer.resolve(), args.app_exe.resolve(), args.version,
          (args.output or ROOT / "dist/releases" / ("v" + args.version)).resolve())


if __name__ == "__main__":
    try:
        main()
    except (ReleaseError, portable.BuildError, OSError, ValueError, zipfile.BadZipFile) as exc:
        sys.exit(f"RELEASE BUILD FAILED: {exc}")
