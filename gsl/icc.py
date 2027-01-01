"""Shared profile selection for proofing, preflight and PDF output."""
from pathlib import Path
from PIL import ImageCms
from .diagnostics import Diagnostic, ExitCode, GSLError

DEFAULT_CMYK_ICC = Path(__file__).parent / "profiles" / "default_cmyk.icc"


def profile(path, cmyk=True):
    try:
        parsed = ImageCms.getOpenProfile(str(path))
        if cmyk and parsed.profile.xcolor_space.strip() != "CMYK":
            raise ValueError("Expected CMYK output profile")
        return ImageCms.getProfileDescription(parsed).strip() or path.name
    except (ImageCms.PyCMSError, OSError, ValueError) as exc:
        raise GSLError([Diagnostic("GSL-ICC-001", "error", f"Invalid ICC profile '{path}': {exc}")],
                       ExitCode.RESOURCE_ERROR) from exc


def project_asset(gir, name):
    base = Path(gir.base_dir).resolve()
    path = (base / name).resolve()
    if not path.is_relative_to(base):
        raise GSLError([Diagnostic("GSL-ICC-002", "error", f"Profile outside project: {name}")],
                       ExitCode.IO_OR_SECURITY_ERROR)
    return path


def output_profile(gir, override=None):
    press = gir.outputs.get("press") or next(iter(gir.outputs.values()), None)
    path = DEFAULT_CMYK_ICC
    if override is not None:
        path = Path(override)
    elif press and press.output_intent:
        path = project_asset(gir, press.output_intent)
        if not path.exists() and press.missing_profile == "allow-fallback":
            path = DEFAULT_CMYK_ICC
    return path, profile(path)
