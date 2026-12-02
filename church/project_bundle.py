"""Export a native FilmCraft project and its referenced media as one movable ZIP."""

from collections import Counter
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import tempfile
import unicodedata
import zipfile

from . import native
from .project import validate


_FOLDER = "자료"
_PROJECT = "프로젝트.fcproj"
_MARKER = "church.editor.v1.bundle"


def expand_bundle_paths(project, location):
    """Resolve relative editor state only within the extracted bundle's media folder."""
    base = Path(location).resolve().parent
    result = deepcopy(project)
    for entry in native._media_assets(result):
        value = entry.get("path")
        if not isinstance(value, str):
            raise ValueError("묶음에 저장된 원본 파일 경로를 읽을 수 없습니다.")
        parts = PurePosixPath(value).parts
        if (len(parts) != 2 or parts[0] != _FOLDER or value != "/".join(parts) or
            "\\" in value or ":" in value or "\x00" in value or parts[1] in (".", "..") or
            PureWindowsPath(parts[1]).is_reserved()):
            raise ValueError("묶음 안의 자료 폴더에서 원본을 찾아야 합니다.")
        path = base.joinpath(*parts).resolve()
        if not path.is_relative_to(base / _FOLDER):
            raise ValueError("묶음의 자료 폴더를 벗어난 경로입니다.")
        entry["path"] = str(path)
    return result


def _stat_key(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _existing(path):
    try:
        return _stat_key(path.stat())
    except FileNotFoundError:
        return None


def _name(original, used):
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", original).rstrip(" .") or "자료"
    if PureWindowsPath(cleaned).is_reserved():
        cleaned = "_" + cleaned
    suffix = Path(cleaned).suffix
    stem = Path(cleaned).stem
    # Leave room for a collision suffix on Windows filesystems that limit one
    # component to 255 UTF-16 code units. Existing short Korean names stay intact.
    stem = stem.encode("utf-16-le")[:360].decode("utf-16-le", "ignore")
    suffix = suffix.encode("utf-16-le")[:60].decode("utf-16-le", "ignore")
    number = 1
    while True:
        name = stem + (f" ({number})" if number > 1 else "") + suffix
        key = unicodedata.normalize("NFC", name).casefold()
        if key not in used:
            used.add(key)
            return f"{_FOLDER}/{name}"
        number += 1


def _catalog(paths):
    stats = {}
    for path in paths:
        if not path.is_file():
            raise ValueError(f"원본 파일을 찾을 수 없습니다.\n{path}")
        stats[path] = _stat_key(path.stat())
    sizes = Counter(snapshot[2] for snapshot in stats.values())
    identities, content, names = {}, {}, set()
    lookup, members = {}, {}
    for path, info in stats.items():
        dev, inode, size = info[:3]
        identity = (dev, inode) if inode else path
        name = identities.get(identity)
        if name is None and sizes[size] > 1:
            with path.open("rb") as source:
                digest = (size, hashlib.file_digest(source, "sha256").digest())
            name = content.get(digest)
            if name is None:
                name = content[digest] = _name(path.name, names)
        if name is None:
            name = _name(path.name, names)
        identities[identity] = name
        members.setdefault(name, path)
        lookup[path] = name
    return lookup, members, stats


def _native_graph(project, native_file, stage):
    if native_file is not None:
        file = Path(native_file).resolve()
        raw = native.relocate_bytes(file, file)
        doc = json.loads(raw)
        if json.loads(native._metadata(doc)[native._STATE]) == project:
            return doc, file
    # A caller without a current native revision still receives a fully editable
    # FilmCraft graph for exactly the supplied state.
    file = native.write_project(project, stage / _PROJECT)
    return json.loads(file.read_bytes()), file


def _rewrite(doc, project, source_file, lookup):
    state = deepcopy(project)
    for asset in native._media_assets(state):
        asset["path"] = lookup[Path(asset["path"]).resolve()]
    meta = native._metadata(doc)
    for item in doc["project"]["items"].values():
        media = item["kind"].get("Media", {}).get("media", {}).get("File")
        if media:
            relative = lookup[(source_file.parent / media["path"]).resolve()]
            media["path"] = relative
            item.setdefault("metadata", {})[native._SOURCE] = relative
    meta[native._STATE] = native._json(state)
    meta[_MARKER] = "1"
    root = doc["project"]
    root["name"] = root["root"]["name"] = Path(_PROJECT).stem
    active = doc.get("view", {}).get("active_sequence")
    if active is not None:
        root["items"][str(active)]["name"] = root["name"]
    meta.pop(native._DIGEST, None)
    meta[native._DIGEST] = native._digest(doc)
    return native._json(doc).encode("utf-8")


def _protected(output, sources):
    for src in sources:
        if output.resolve() == src.resolve() or (output.exists() and src.exists() and output.samefile(src)):
            raise ValueError("원본과 다른 이름으로 프로젝트 묶음을 저장해 주세요.")


def write_bundle(project, output_path, *, native_file=None):
    """Write an atomic ZIP with one .fcproj and de-duplicated media. Return the ZIP path."""
    validate(project)
    target = Path(output_path).absolute()
    paths = list(dict.fromkeys(Path(a["path"]).resolve() for a in native._media_assets(project)))
    _protected(target, [*paths, *([Path(native_file)] if native_file is not None else [])])
    if target.suffix.lower() != ".zip" or not target.parent.is_dir():
        raise ValueError(".zip 파일 이름과 저장할 폴더를 선택해 주세요.")
    original = _existing(target)
    for path in paths:
        if not path.is_file():
            raise ValueError(f"원본 파일을 찾을 수 없습니다.\n{path}")
    with tempfile.TemporaryDirectory(prefix=".church-bundle-", dir=target.parent) as temp:
        base = Path(temp)
        doc, source_file = _native_graph(project, native_file, base)
        for item in doc["project"]["items"].values():
            media = item["kind"].get("Media", {}).get("media", {}).get("File")
            if media:
                paths.append((source_file.parent / media["path"]).resolve())
        paths = list(dict.fromkeys(paths))
        _protected(target, paths)
        lookup, members, stats = _catalog(paths)
        raw = _rewrite(doc, project, source_file, lookup)
        archive_path = base / "bundle.zip"
        # Camera streams and photos are usually compressed. Store them directly so
        # copying a long sermon does not spend CPU recompressing H.264 video.
        with zipfile.ZipFile(archive_path, "w", allowZip64=True) as archive:
            archive.writestr(_PROJECT, raw, compress_type=zipfile.ZIP_DEFLATED)
            for name, path in members.items():
                entry = zipfile.ZipInfo(name)
                entry.file_size = stats[path][2]
                entry.compress_type = (zipfile.ZIP_DEFLATED if path.suffix.lower() in
                                       {".wav", ".aif", ".aiff", ".bmp"} else zipfile.ZIP_STORED)
                with path.open("rb") as source, archive.open(entry, "w") as dest:
                    shutil.copyfileobj(source, dest, 1024 * 1024)
        for src, before in stats.items():
            if _existing(src) != before:
                raise ValueError(f"묶음을 만드는 동안 원본이 바뀌었습니다.\n{src}")
        with zipfile.ZipFile(archive_path) as archive:
            if (archive.read(_PROJECT) != raw or len(archive.infolist()) != len(members) + 1
                or any(archive.getinfo(name).file_size != stats[path][2] for name, path in members.items())):
                raise ValueError("저장한 묶음에서 프로젝트와 원본 크기를 확인할 수 없습니다.")
        if _existing(target) != original:
            raise ValueError("묶음을 만드는 동안 저장 대상이 바뀌었습니다. 다른 파일 이름을 선택해 주세요.")
        with archive_path.open("rb+") as finished:
            os.fsync(finished.fileno())
        if original is None and os.name == "nt":
            archive_path.rename(target)  # Windows refuses to replace a newly appeared file.
        else:
            os.replace(archive_path, target)
    return target
