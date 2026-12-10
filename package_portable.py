"""Build the self-contained Windows x64 folder, then make its portable ZIP.

python package_portable.py stage --require-filmcraft
python package_portable.py package --require-filmcraft
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import uuid
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
APP = "예향Studio"
MANIFEST = "bundle-manifest.json"
FILMCRAFT_ZIP_SHA = "59aa7c7f8e4ad2bb14ce58622b4d22d7ed0142172c5597a6a3f81f6eb20862da"
FILMCRAFT_CLI_SHA = "81153ca9bd75829863222f1212ea66b8a267d1933eaf479b04c7789d1ea346fa"
FFMPEG_SHAS = {
    "ffmpeg.exe": "09948d4cdd0650da6ff5a87577469f2a218dc2615ae379f8f734d24c49de0f73",
    "ffprobe.exe": "a6618e99bb58869ded3c6f37b53aa1a8d701c3591dbb7b5b317d47369c112be2",
}
WHISPER_FILES = ("whisper-cli.exe", "whisper.dll", "ggml.dll", "ggml-base.dll", "ggml-cpu.dll",
                 "ggml-model.bin", "ORIGIN.txt", "LICENSE-ggml.txt", "LICENSE-Whisper.txt")
MODEL_SHA = "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb"
QWEN_FILES = {
    "Qwen3.5-4B-Q4_K_M.gguf": "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4",
    "mmproj-F16.gguf": "cd88edcf8d031894960bb0c9c5b9b7e1fea6ebee02b9f7ce925a00d12891f864",
}
LLAMA_ZIP = "llama-b12868-bin-win-cpu-x64.zip"
LLAMA_SHA = "0e3b26770cf2268a0d4b85f7bf2cbaf66f7604be912f2f61c593e1ec7573121f"


class BuildError(Exception):
    pass


def file_sha(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def checked_copy(source, target, expected=None):
    if not source.is_file():
        raise BuildError(f"Missing required file: {source}")
    if expected and file_sha(source) != expected:
        raise BuildError(f"SHA-256 mismatch: {source}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def plain(path):
    flags = path.lstat().st_file_attributes
    if flags & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise BuildError(f"Unexpected link or junction: {path}")


def under_dist(path):
    if DIST.resolve() != ROOT / "dist" or path.resolve().parent != DIST.resolve():
        raise BuildError(f"Expected an immediate child of this workspace's dist folder: {path}")
    if path.exists():
        plain(path)


def tree(folder):
    plain(folder)
    result = {}
    for base, directories, files in os.walk(folder):
        for name in directories + files:
            plain(Path(base) / name)
        for name in files:
            path = Path(base) / name
            result[path.relative_to(folder).as_posix()] = path
    return result


def write_zip_entry(archive, filename, path):
    entry = zipfile.ZipInfo(filename, date_time=(1980, 1, 1, 0, 0, 0))
    # Keeping large GGUF weights uncompressed also permits fast, portable ZIP64 extraction.
    entry.compress_type = zipfile.ZIP_STORED if path.suffix == ".gguf" else zipfile.ZIP_DEFLATED
    entry.external_attr = 0o100644 << 16
    entry.create_system = 3
    entry.file_size = path.stat().st_size
    with path.open("rb") as source, archive.open(entry, "w") as dest:
        shutil.copyfileobj(source, dest, 1024 * 1024)


def package_runtime(staged, python_root):
    exe = python_root / "python.exe"
    facts = subprocess.check_output([str(exe), "-I", "-B", "-S", "-c",
                                     "import struct,sys; print(sys.version.split()[0],struct.calcsize('P'))"],
                                    text=True).strip()
    if facts != "3.11.11 8":
        raise BuildError(f"Expected tested CPython 3.11.11 x64 at {python_root}. Got {facts}")
    target = staged / "runtime"
    for name in ("python.exe", "pythonw.exe", "python3.dll", "python311.dll",
                 "vcruntime140.dll", "vcruntime140_1.dll"):
        checked_copy(python_root / name, target / name)
    checked_copy(python_root / "LICENSE.txt", staged / "licenses" / "Python-LICENSE.txt")
    for path in sorted((python_root / "DLLs").iterdir()):
        if path.suffix.lower() not in (".pyd", ".dll") or path.name.startswith(
            ("_test", "_ctypes_test", "_tkinter", "tcl", "tk86")
        ):
            continue
        checked_copy(path, target / "DLLs" / path.name)
    # Zip the standard library from the clean standalone interpreter. No user packages,
    # .pth hooks, GUI toolkit, installers or interpreter test suite enter the bundle.
    lib = python_root / "Lib"
    excluded = {"__pycache__", "site-packages", "test", "tests", "idlelib", "tkinter",
                "turtledemo", "ensurepip", "venv", "lib2to3", "distutils", "__phello__"}
    sources = []
    for base, dirs, files in os.walk(lib):
        dirs[:] = [d for d in dirs if d not in excluded]
        sources.extend(Path(base) / name for name in files if name.endswith(".py") and
                       name not in {"sitecustomize.py", "usercustomize.py"})
    with zipfile.ZipFile(target / "python311.zip", "w") as archive:
        for path in sorted(sources):
            write_zip_entry(archive, path.relative_to(lib).as_posix(), path)
    (target / "python311._pth").write_text("python311.zip\nDLLs\n.\n..\n", encoding="ascii")


def package_engines(staged, ff_dir, required):
    for name, sha in FFMPEG_SHAS.items():
        checked_copy(ff_dir / name, staged / "vendor" / "ffmpeg" / name, sha)
    checked_copy(ff_dir.parent / "LICENSE", staged / "licenses" / "FFmpeg-GPL-3.txt")
    checked_copy(ff_dir.parent / "README.txt", staged / "licenses" / "FFmpeg-build-and-source.txt")
    whisper = ROOT / "vendor" / "whisper"
    for name in WHISPER_FILES:
        source = ROOT / "release/WHISPER-ORIGIN.txt" if name == "ORIGIN.txt" else whisper / name
        checked_copy(source, staged / "vendor" / "whisper" / name,
                     MODEL_SHA if name == "ggml-model.bin" else None)
    fc = ROOT / "vendor" / "filmcraft"
    if not (fc / "filmcraft-cli.exe").is_file():
        if required:
            raise BuildError("Required FilmCraft 0.21.0 CLI is missing from vendor/filmcraft.")
        return False
    provenance = json.loads((fc / "UPSTREAM.json").read_text(encoding="utf-8-sig"))
    if (provenance.get("version") != "0.21.0" or provenance.get("source_sha256") != FILMCRAFT_ZIP_SHA
        or provenance.get("files", {}).get("filmcraft-cli.exe") != FILMCRAFT_CLI_SHA):
        raise BuildError("The FilmCraft provenance does not match the verified v0.21.0 x64 release.")
    dest = staged / "vendor" / "filmcraft"
    for name, sha in provenance["files"].items():
        if name != Path(name).name or name in {".", ".."}:
            raise BuildError(f"Unexpected name in UPSTREAM.json: {name}")
        checked_copy(fc / name, dest / name, sha)
    checked_copy(fc / "UPSTREAM.json", dest / "UPSTREAM.json")
    return True


def package_qwen(staged, downloads, redist):
    dest = staged / "vendor" / "qwen"
    for name, sha in QWEN_FILES.items():
        checked_copy(downloads / name, dest / name, sha)
    archive = downloads / LLAMA_ZIP
    if not archive.is_file() or file_sha(archive) != LLAMA_SHA:
        raise BuildError(f"Missing or unverified local runtime: {archive}")
    files = {"ggml.dll", "ggml-base.dll", "llama.dll", "llama-common.dll", "libomp.dll", "mtmd.dll",
             "llama-completion.exe", "llama-completion-impl.dll", "llama-mtmd-cli.exe", "LICENSE-LLVM-OpenMP"}
    with zipfile.ZipFile(archive) as src:
        files.update(n for n in src.namelist() if n.startswith("ggml-cpu-") and n.endswith(".dll"))
        for name in files:
            if Path(name).name != name:
                raise BuildError(f"Unexpected runtime path: {name}")
            with src.open(name) as data, (dest / name).open("wb") as out:
                shutil.copyfileobj(data, out)
    checked_copy(ROOT / "licenses/llama-cpp.txt", dest / "LICENSE-llama.cpp.txt")
    checked_copy(ROOT / "licenses/Qwen-4B-LICENSE.txt", dest / "LICENSE-Qwen.txt")
    if not redist:
        vs = Path(os.environ["ProgramFiles"]) / "Microsoft Visual Studio"
        roots = sorted(vs.glob("*/*/VC/Redist/MSVC/*/x64/Microsoft.VC*.CRT"))
        redist = roots[-1].parent if roots else None
    if not redist:
        raise BuildError("Specify the Visual C++ x64 redistributable folder using --vc-redist.")
    crt = next(redist.glob("Microsoft.VC*.CRT"), None)
    omp = next(redist.glob("Microsoft.VC*.OpenMP"), None)
    if not crt or not omp:
        raise BuildError(f"Missing x64 CRT or OpenMP redistributables in {redist}")
    for name in ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        checked_copy(crt / name, dest / name)
        checked_copy(crt / name, staged / "vendor/whisper" / name)
    checked_copy(omp / "vcomp140.dll", staged / "vendor/whisper/vcomp140.dll")
    (dest / "ORIGIN.txt").write_text(
        "Qwen3.5-4B — Copyright 2026 Alibaba Cloud, Apache-2.0\n"
        "https://huggingface.co/Qwen/Qwen3.5-4B\nhttps://huggingface.co/unsloth/Qwen3.5-4B-GGUF\n"
        "https://github.com/ggml-org/llama.cpp/releases/tag/b12868\n"
        "Microsoft Visual C++ redistributable (x64), Microsoft Corporation, app-local CRT and OpenMP.\n" +
        "\n".join(f"{sha}  {n}" for n, sha in {**QWEN_FILES, LLAMA_ZIP: LLAMA_SHA}.items()), encoding="utf-8")


def smoke(staged, has_fc):
    code = ("import csv,ctypes,encodings,json,os,socket,ssl,sys,unicodedata,xml.etree.ElementTree,zipfile;"
            "from church import analysis,chat,layers,lyrics,native,project,project_bundle,render,service;"
            "assert sys.flags.isolated and not any('site-packages' in p for p in sys.path);"
            "assert project.duration(project.empty_project()) == 0;print('PASS  Isolated bundled Python imports')")
    env = dict(os.environ, PYTHONNOUSERSITE="1")
    subprocess.run([str(staged / "runtime" / "python.exe"), "-B", "-X", "utf8", "-c", code],
                   cwd=staged, check=True, env=env)
    for name in ("ffmpeg", "ffprobe"):
        exe = staged / "vendor" / "ffmpeg" / (name + ".exe")
        line = subprocess.check_output([str(exe), "-version"], stderr=subprocess.STDOUT).splitlines()[0]
        if b"8.1.1-full_build-www.gyan.dev" not in line:
            raise BuildError(f"Unexpected bundled {name} version: {line!r}")
    if has_fc:
        line = subprocess.check_output([str(staged / "vendor/filmcraft/filmcraft-cli.exe"), "--version"])
        if line.strip() != b"filmcraft-cli 0.21.0":
            raise BuildError(f"Unexpected FilmCraft CLI version: {line!r}")
    print("PASS  Bundled Windows executables and source versions", flush=True)


def manifest_data(staged, has_fc):
    return {"format": 1, "app": APP, "platform": "Windows-x64",
            "filmcraft": "0.21.0" if has_fc else None,
            "files": {name: file_sha(path) for name, path in sorted(tree(staged).items()) if name != MANIFEST}}


def verify_folder(staged, required):
    if not (staged / MANIFEST).is_file():
        raise BuildError(f"Unrecognized folder without {MANIFEST}: {staged}")
    record = json.loads((staged / MANIFEST).read_text(encoding="utf-8"))
    if record.get("app") != APP or record.get("format") != 1:
        raise BuildError(f"Unrecognized build manifest: {staged}")
    if required and record.get("filmcraft") != "0.21.0":
        raise BuildError("This stage does not include the required FilmCraft 0.21.0 CLI.")
    actual = manifest_data(staged, bool(record.get("filmcraft")))
    if record != actual:
        bad = sorted(name for name in record["files"].keys() | actual["files"].keys()
                     if record["files"].get(name) != actual["files"].get(name))
        raise BuildError(f"Stage files differ from the build manifest: {', '.join(bad)}")
    return record


def _install_file(source, target, *, new):
    target.parent.mkdir(parents=True, exist_ok=True)
    if new:
        with target.open("xb") as dest:
            try:
                with source.open("rb") as src:
                    shutil.copyfileobj(src, dest, 1024 * 1024)
            except BaseException:
                dest.close()
                target.unlink()
                raise
        return
    # The old file is still usable if copying the new bytes fails, including disk-full errors.
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".studio-file-", delete=False) as dest:
        temp = Path(dest.name)
    try:
        shutil.copyfile(source, temp)
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def _copy_stage(staged, final, record):
    under_dist(final)
    existed = final.exists()
    final.mkdir(exist_ok=True)
    old = verify_folder(final, False)["files"].copy() if any(final.iterdir()) else {}
    new = record["files"].copy()
    if old:
        old[MANIFEST] = file_sha(final / MANIFEST)
    new[MANIFEST] = file_sha(staged / MANIFEST)
    changes = sorted(name for name in old.keys() | new.keys() if old.get(name) != new.get(name))
    # Write the manifest last. Only files that this process actually changed enter the undo list.
    changes.sort(key=lambda name: name == MANIFEST)
    undo = DIST / (".studio-recovery-" + uuid.uuid4().hex)
    under_dist(undo)
    undo.mkdir()
    applied = []
    keep_backup = False
    try:
        for name in changes:
            dest = final / name
            if not dest.resolve().is_relative_to(final.resolve()):
                raise BuildError(f"Unexpected stage path: {dest}")
            if name in old:
                checked_copy(dest, undo / name, old[name])
            if name in new:
                _install_file(staged / name, dest, new=name not in old)
            else:
                dest.unlink()
            applied.append(name)
        if verify_folder(final, bool(record["filmcraft"])) != record:
            raise BuildError("The installed copy differs from the verified source manifest.")
    except BaseException as error:
        try:
            for name in reversed(applied):
                dest = final / name
                if name in new and (not dest.is_file() or file_sha(dest) != new[name]):
                    raise BuildError(f"File changed during restoration: {dest}")
                if name in old:
                    _install_file(undo / name, dest, new=not dest.exists())
                else:
                    dest.unlink(missing_ok=True)
            if old:
                verify_folder(final, False)
            elif not existed:
                for base, _, _ in os.walk(final, topdown=False):
                    directory = Path(base)
                    if directory.resolve().is_relative_to(final.resolve()) and not any(directory.iterdir()):
                        directory.rmdir()
        except BaseException as rollback:
            keep_backup = True
            raise BuildError(f"Stage failed ({error}); restore was incomplete ({rollback}). Backup: {undo}") from error
        raise
    finally:
        if not keep_backup:
            under_dist(undo)
            shutil.rmtree(undo)


def install_stage(staged, final, record):
    under_dist(final)
    if not final.exists():
        try:
            staged.rename(final)
            return
        except PermissionError as error:
            print(f"Directory rename unavailable ({error}); copying and verifying the stage.", flush=True)
    _copy_stage(staged, final, record)


def stage(args):
    desktop_src = ROOT / "desktop" / "build.ps1"
    for source in (desktop_src, ROOT / "church/service.py", ROOT / "release/사용안내.txt"):
        if not source.is_file():
            raise BuildError(f"Missing required file: {source}")
    featured = ROOT / "vendor/filmcraft/filmcraft-cli.exe"
    if args.require_filmcraft and not featured.is_file():
        raise BuildError(f"Required FilmCraft 0.21.0 CLI is missing: {featured}")
    system_ff = shutil.which("ffmpeg.exe")
    ff_dir = args.ffmpeg_dir or (Path(system_ff).parent if system_ff else None)
    if not ff_dir:
        raise BuildError("Find the tested Gyan FFmpeg 8.1.1 bin folder with --ffmpeg-dir.")
    python_root = args.python_root or (Path(os.environ["APPDATA"]) / "uv/python/cpython-3.11.11-windows-x86_64-none")
    final = DIST / (APP + "-로컬AI" if args.with_local_ai else APP)
    under_dist(final)
    if final.exists() and any(final.iterdir()):
        verify_folder(final, False)
    with tempfile.TemporaryDirectory(prefix=".studio-stage-", dir=DIST) as temp:
        tmp_root = Path(temp)
        under_dist(tmp_root)
        staged = tmp_root / APP
        staged.mkdir()
        host = shutil.which("pwsh.exe") or shutil.which("powershell.exe")
        subprocess.run([host, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                        str(desktop_src), "-Output", str(staged / (APP + ".exe"))], check=True)
        for module in sorted((ROOT / "church").glob("*.py")):
            checked_copy(module, staged / "church" / module.name)
        checked_copy(ROOT / "release/사용안내.txt", staged / "사용안내.txt")
        checked_copy(ROOT / "release/OPEN-SOURCE.txt", staged / "licenses/OPEN-SOURCE.txt")
        checked_copy(ROOT / "licenses/WebView2-SDK-LICENSE.txt", staged / "licenses/WebView2-SDK-LICENSE.txt")
        checked_copy(ROOT / "licenses/WebView2-SDK-NOTICE.txt", staged / "licenses/WebView2-SDK-NOTICE.txt")
        package_runtime(staged, python_root)
        has_fc = package_engines(staged, ff_dir, args.require_filmcraft)
        if args.with_local_ai:
            package_qwen(staged, args.qwen_dir, args.vc_redist)
        smoke(staged, has_fc)
        record = manifest_data(staged, has_fc)
        (staged / MANIFEST).write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        install_stage(staged, final, record)
    print(f"PASS  Staged {len(record['files'])} files in {final}", flush=True)


def package(args):
    staged = DIST / (APP + "-로컬AI" if args.with_local_ai else APP)
    under_dist(staged)
    record = verify_folder(staged, args.require_filmcraft)
    if args.with_local_ai and any("vendor/qwen/" + name not in record["files"] for name in QWEN_FILES):
        raise BuildError("The local AI build must contain both verified model files.")
    output = DIST / (staged.name + "-Windows-x64.zip")
    under_dist(output)
    if output.exists():
        with zipfile.ZipFile(output) as prior:
            if json.loads(prior.read(f"{APP}/{MANIFEST}")).get("app") != APP:
                raise BuildError(f"Unrecognized existing ZIP: {output}")
    with tempfile.TemporaryDirectory(prefix=".studio-zip-", dir=DIST) as temp:
        tmp_root = Path(temp)
        under_dist(tmp_root)
        candidate = tmp_root / output.name
        with zipfile.ZipFile(candidate, "w") as archive:
            for name, path in sorted(tree(staged).items()):
                write_zip_entry(archive, f"{APP}/{name}", path)
        # Verify the contents of the deliverable itself, including compressed binaries.
        with zipfile.ZipFile(candidate) as archive:
            expected = {f"{APP}/{n}": h for n, h in record["files"].items()}
            expected[f"{APP}/{MANIFEST}"] = file_sha(staged / MANIFEST)
            if set(archive.namelist()) != set(expected):
                raise BuildError("ZIP file list differs from the stage.")
            for name, sha in expected.items():
                with archive.open(name) as source:
                    if hashlib.file_digest(source, "sha256").hexdigest() != sha:
                        raise BuildError(f"ZIP content mismatch: {name}")
        os.replace(candidate, output)
    print(f"PASS  Verified ZIP {output} ({output.stat().st_size:,} bytes)\nSHA-256  {file_sha(output)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["stage", "package"])
    parser.add_argument("--require-filmcraft", action="store_true", help="Require the verified official Windows CLI.")
    parser.add_argument("--python-root", type=Path, help="Standalone x64 CPython 3.11.11 directory for staging.")
    parser.add_argument("--ffmpeg-dir", type=Path, help="Tested Gyan 8.1.1 x64 bin directory for staging.")
    parser.add_argument("--with-local-ai", action="store_true", help="Build the offline Qwen4B edition.")
    parser.add_argument("--qwen-dir", type=Path, default=Path.home() / "Downloads/Yehyang-model-test")
    parser.add_argument("--vc-redist", type=Path, help="Visual C++ Redist/MSVC/version/x64 folder.")
    args = parser.parse_args()
    if os.name != "nt":
        parser.error("Build this Windows x64 application on Windows.")
    DIST.mkdir(exist_ok=True)
    plain(DIST)
    (stage if args.step == "stage" else package)(args)


if __name__ == "__main__":
    try:
        main()
    except (BuildError, OSError, subprocess.SubprocessError, zipfile.BadZipFile, KeyError, ValueError) as exc:
        sys.exit(f"BUILD FAILED: {exc}")
