"""Portable .gpack ZIP packager and hardened extractor for GSL v0.1.

Security invariants (Section 3 & 13):
  - Manifest records format version, entry point, SHA-256 hashes, media types, and bounds
  - Extraction rejects path traversal ('..', absolute paths), symlinks, duplicate paths,
    and excessive unpacked size (ZIP bomb protection)
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import stat
from pathlib import Path
from typing import Dict, List, Set
import zipfile

from .diagnostics import Diagnostic, ExitCode, GSLError
from .gir import GIRDocument

MAX_UNPACKED_BYTES = 256 * 1024 * 1024  # 256 MB default safety cap


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _collect_assets(gir: GIRDocument) -> Set[str]:
    assets: Set[str] = set()
    if gir.working_profile:
        assets.add(gir.working_profile)
    for prof in gir.outputs.values():
        if prof.output_intent:
            assets.add(prof.output_intent)

    def walk(nodes):
        for n in nodes:
            if n.src:
                assets.add(n.src)
            walk(n.children)

    for page in gir.pages:
        for layer in page.layers:
            walk(layer.nodes)
    return assets


def pack_gpack(entry_gsl_path: str | Path, gir: GIRDocument, out_gpack_path: str | Path) -> Path:
    entry = Path(entry_gsl_path).resolve()
    base_dir = entry.parent
    out = Path(out_gpack_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    asset_entries: List[Dict[str, object]] = []
    files_to_pack: List[tuple[Path, str]] = [(entry, entry.name)]

    from .parser import parse_file
    imports = set()
    parse_file(entry, dependencies=imports, project_root=base_dir)
    assets = _collect_assets(gir)
    for dependency in imports:
        assets.add(dependency.relative_to(base_dir).as_posix())
    for rel in sorted(assets):
        p = (base_dir / rel).resolve()
        if not p.is_relative_to(base_dir):
            raise GSLError(
                [Diagnostic("GSL-GPACK-003", "error", f"Asset path escapes project directory: '{rel}'")],
                ExitCode.IO_OR_SECURITY_ERROR,
            )
        if p.exists() and p.is_file():
            files_to_pack.append((p, rel))
            mime, _ = mimetypes.guess_type(str(p))
            asset_entries.append(
                {
                    "path": rel,
                    "media_type": mime or "application/octet-stream",
                    "size_bytes": p.stat().st_size,
                    "sha256": _sha256_file(p),
                }
            )

    manifest = {
        "gpack_version": "0.1",
        "gsl_version": gir.gsl_version,
        "entry_point": entry.name,
        "document_id": gir.id,
        "dimensions_mm": list(gir.size_mm),
        "bleed_mm": gir.bleed_mm,
        "source_sha256": _sha256_file(entry),
        "assets": asset_entries,
        "max_unpacked_bytes": MAX_UNPACKED_BYTES,
    }

    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False))
        for abs_p, arcname in files_to_pack:
            zf.write(abs_p, arcname=arcname)

    return out


def unpack_gpack(
    gpack_path: str | Path,
    dest_dir: str | Path,
    max_unpacked_bytes: int = MAX_UNPACKED_BYTES,
) -> Dict[str, object]:
    """Securely unpack a .gpack archive, rejecting traversal, symlinks, duplicates, and ZIP bombs."""
    dest = Path(dest_dir).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    seen: Set[str] = set()
    total_bytes = 0

    with zipfile.ZipFile(gpack_path, "r") as zf:
        infos = zf.infolist()
        for info in infos:
            name = info.filename
            # Reject duplicate paths
            if name in seen:
                raise GSLError(
                    [Diagnostic("GSL-GPACK-001", "error", f"Duplicate conflicting path in .gpack: '{name}'")],
                    ExitCode.IO_OR_SECURITY_ERROR,
                )
            seen.add(name)

            # Reject symlinks (Unix mode bits in external_attr >> 16)
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                raise GSLError(
                    [Diagnostic("GSL-GPACK-002", "error", f"Symlink entry forbidden in .gpack: '{name}'")],
                    ExitCode.IO_OR_SECURITY_ERROR,
                )

            # Reject absolute paths or traversal
            p = Path(name)
            if p.is_absolute() or ".." in p.parts or name.startswith(("/", "\\")):
                raise GSLError(
                    [Diagnostic("GSL-GPACK-003", "error", f"Path traversal forbidden in .gpack: '{name}'")],
                    ExitCode.IO_OR_SECURITY_ERROR,
                )

            target = (dest / p).resolve()
            if not target.is_relative_to(dest):
                raise GSLError(
                    [Diagnostic("GSL-GPACK-003", "error", f"Resolved path escapes target directory: '{name}'")],
                    ExitCode.IO_OR_SECURITY_ERROR,
                )

            # Bounded unpacked size (ZIP bomb defense)
            total_bytes += info.file_size
            if total_bytes > max_unpacked_bytes:
                raise GSLError(
                    [
                        Diagnostic(
                            "GSL-GPACK-004",
                            "error",
                            f"Archive exceeds unpacked size limit ({max_unpacked_bytes} bytes)",
                        )
                    ],
                    ExitCode.IO_OR_SECURITY_ERROR,
                )

        # Safe streaming extraction verifying actual decompressed bytes
        written_bytes = 0
        for info in infos:
            if info.is_dir():
                continue
            target = (dest / info.filename).resolve()
            if not target.is_relative_to(dest):
                raise GSLError(
                    [Diagnostic("GSL-GPACK-003", "error", f"Resolved path escapes target directory: '{info.filename}'")],
                    ExitCode.IO_OR_SECURITY_ERROR,
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as dst:
                while True:
                    chunk = src.read(65536)
                    if not chunk:
                        break
                    written_bytes += len(chunk)
                    if written_bytes > max_unpacked_bytes:
                        raise GSLError(
                            [Diagnostic("GSL-GPACK-004", "error", "Decompressed stream exceeded safety size bound")],
                            ExitCode.IO_OR_SECURITY_ERROR,
                        )
                    dst.write(chunk)

    manifest_path = dest / "manifest.json"
    if not manifest_path.exists():
        raise GSLError(
            [Diagnostic("GSL-GPACK-005", "error", "Missing manifest.json in .gpack archive")],
            ExitCode.RESOURCE_ERROR,
        )
    return json.loads(manifest_path.read_text(encoding="utf-8"))
