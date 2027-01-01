"""Cross-platform system font discovery and resolution for GSL v0.5."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import platform
import subprocess
from typing import List, Optional, Tuple


@dataclass(frozen=True)
class ResolvedFont:
    requested_family: str
    requested_weight: int
    resolved_family: str
    path: Optional[str]
    is_fallback: bool


_FONT_INDEX: Optional[List[Tuple[str, str, str]]] = None  # (family_lower, style_lower, path)


def get_system_font_dirs(system_name: Optional[str] = None) -> List[Path]:
    """Return platform-appropriate font directories for Linux, Windows, and macOS."""
    sys_name = (system_name or platform.system()).lower()
    dirs: List[Path] = []
    if sys_name == "windows":
        win_dir = Path(os.environ.get("WINDIR", r"C:\Windows"))
        dirs.append(win_dir / "Fonts")
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            dirs.append(Path(local_app) / "Microsoft" / "Windows" / "Fonts")
    elif sys_name == "darwin":
        dirs.extend([
            Path("/System/Library/Fonts"),
            Path("/Library/Fonts"),
            Path.home() / "Library" / "Fonts",
        ])
    else:
        dirs.extend([
            Path("/usr/share/fonts"),
            Path("/usr/local/share/fonts"),
            Path.home() / ".local" / "share" / "fonts",
            Path.home() / ".fonts",
        ])
    return dirs


def _infer_style_from_stem(stem: str) -> str:
    low = stem.lower()
    parts = []
    if "bold" in low or low.endswith("-bd") or low.endswith("bd"):
        parts.append("bold")
    if "italic" in low or "oblique" in low:
        parts.append("italic")
    return " ".join(parts) if parts else "regular"


def _build_font_index() -> List[Tuple[str, str, str]]:
    global _FONT_INDEX
    if _FONT_INDEX is not None:
        return _FONT_INDEX

    entries: List[Tuple[str, str, str]] = []
    try:
        proc = subprocess.run(
            ["fc-list", "--format=%{family}|%{style}|%{file}\n"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines():
                parts = line.split("|")
                if len(parts) == 3:
                    fams, style, fpath = parts
                    if not fpath.lower().endswith((".ttf", ".otf")):
                        continue
                    for fam in fams.split(","):
                        entries.append((fam.strip().lower(), style.strip().lower(), fpath.strip()))
    except Exception:
        pass

    # Cross-platform directory fallback (Windows, macOS, Linux without fontconfig)
    if not entries:
        for base in get_system_font_dirs():
            if base.exists():
                for ext in ("*.ttf", "*.otf"):
                    for fp in base.rglob(ext):
                        fam = fp.stem.replace("-", " ").replace("_", " ").lower()
                        entries.append((fam, _infer_style_from_stem(fp.stem), str(fp)))

    _FONT_INDEX = entries
    return entries


def resolve_font(family: str, weight: int = 400, extra_dirs: Optional[List[Path]] = None) -> ResolvedFont:
    fam_clean = family.strip().strip('"').strip("'").lower()
    want_bold = weight >= 600

    # 1. Check local project font directories first
    if extra_dirs:
        for d in extra_dirs:
            if d.exists():
                for ext in ("*.ttf", "*.otf"):
                    for fp in d.rglob(ext):
                        stem = fp.stem.lower()
                        if fam_clean.replace(" ", "") in stem.replace(" ", "").replace("-", ""):
                            return ResolvedFont(family, weight, family, str(fp), False)

    index = _build_font_index()

    def pick(candidates: List[Tuple[str, str, str]]) -> Optional[Tuple[str, str, str]]:
        if not candidates:
            return None
        if want_bold:
            for c in candidates:
                if "bold" in c[1] and "italic" not in c[1]:
                    return c
        for c in candidates:
            if "regular" in c[1] or c[1] == "" or ("bold" not in c[1] and "italic" not in c[1]):
                return c
        return candidates[0]

    exact = [e for e in index if e[0] == fam_clean]
    if exact:
        chosen = pick(exact)
        if chosen:
            return ResolvedFont(family, weight, chosen[0], chosen[2], False)

    partial = [e for e in index if fam_clean in e[0]]
    if partial:
        chosen = pick(partial)
        if chosen:
            return ResolvedFont(family, weight, chosen[0], chosen[2], False)

    for fb in ("noto sans", "dejavu sans", "liberation sans", "arial", "helvetica", "sans"):
        cands = [e for e in index if fb in e[0]]
        if cands:
            chosen = pick(cands)
            if chosen:
                return ResolvedFont(family, weight, chosen[0], chosen[2], True)

    return ResolvedFont(family, weight, "default", None, True)
