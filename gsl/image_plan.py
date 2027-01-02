"""Plan raster requests for opted-in image providers, independent of layout review."""
from io import BytesIO
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryFile

from PIL import Image

from .art_direction import RASTER
from .autonomous import IMAGES, fail, frames, local_raster, overlay_eligible, parse_design
from .brand import read_profile
from .campaign import _outputs
from .image_resolution import DEFAULT_PRESS_PPI
from .parser import parse_source

MAX_BYTES = 32 * 1024 * 1024


def image_plan(path, profile=None, *, source=None):
    path = Path(path).resolve()
    try:
        if source is None:
            source = path.read_text(encoding="utf-8")
        module = parse_source(source, str(path))
        brand = read_profile(Path(profile)) if profile else {}
        outputs = (_outputs(module) if module.items and getattr(module.items[-1], "name", None) == "campaign"
                   else [("design", source, None)])
        requests = {}
        for name, design, _ in outputs:
            items, options, _, spec = parse_design(design, str(path))
            ppi = 96 if "pixels" in options and not profile else brand.get("minimum_effective_ppi", DEFAULT_PRESS_PPI)
            boxes = {layout: frames(items, layout, spec) for layout in ("stack", "split", "feature")}
            for item in items:
                if item.role not in IMAGES:
                    continue
                ref = item.value
                if "pixels" in options and Path(ref).as_posix().casefold() == "design.png":
                    fail("Move design.png into an asset subdirectory to avoid replacing it")
                if item.name not in requests:
                    requests[item.name] = _request(path, ref, item, options)
                request = requests[item.name]
                for layout, rects in boxes.items():
                    _target(request, name, layout, *rects[item.name][2:], ppi)
                if overlay_eligible(items, options):
                    _target(request, name, "overlay", spec.width+2*spec.bleed, spec.height+2*spec.bleed, ppi)
            for subject in spec.subjects:
                if subject.reference:
                    local_raster(path, subject.reference)
        return {"requests": list(requests.values()), "ready": all(r["status"] == "available" for r in requests.values())}
    except (OSError, ValueError, RuntimeError) as exc:
        fail(str(exc))


def _request(path, ref, item, options):
    relative = Path(ref)
    target = path.parent / relative
    if (not ref.isprintable() or relative.is_absolute() or ".." in relative.parts or relative.suffix.lower() not in RASTER
            or not target.resolve().is_relative_to(path.parent) or target.is_symlink()):
        fail(f"Expected project-local raster path for {item.name}")
    prompt = options.get("image-prompt", {}).get(item.name)
    if target.exists():
        local_raster(path, ref)
        status = "available"
    else:
        status = "generate" if prompt else "required"
    return dict(image_id=item.name, role=item.role, path=ref, status=status, prompt=prompt,
                fit="contain" if item.role in ("product", "logo") else "cover",
                targets=[], suggested_pixels=[0, 0])


def _target(request, name, layout, width, height, ppi):
    if min(width, height) <= 0:
        fail("Image plan requires positive frame dimensions")
    pixels = [math.ceil(n*ppi/25.4-1e-6) for n in (width, height)]
    request["targets"].append(dict(output=name, layout=layout, pixels=pixels, ppi=ppi))
    request["suggested_pixels"] = list(map(max, request["suggested_pixels"], pixels))


def generate(path, profile, source, provider):
    requests = image_plan(path, profile, source=source)["requests"]
    for request in requests:
        if request["status"] == "required":
            fail(f"Supply the required image for {request['image_id']} before generation")
    generated = {}
    for request in requests:
        if request["status"] != "generate":
            continue
        ref = request.pop("path")
        try:
            data = provider(request)
            if not isinstance(data, bytes) or not 0 < len(data) <= MAX_BYTES:
                fail("Image provider must return PNG bytes up to 32 MiB")
            with Image.open(BytesIO(data), formats=["PNG"]) as png:
                if png.width*png.height > 40_000_000 or png.is_animated:
                    fail("Expected a static PNG up to 40 megapixels")
                png.load()
            generated[ref] = data
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, subprocess.SubprocessError) as exc:
            fail(f"Image provider failed for {ref}: {exc}")
    return generated


def command_provider(executable):
    program = str(Path(executable).resolve())

    def call(request):
        with TemporaryFile() as output:
            subprocess.run([program], input=json.dumps(request).encode(), stdout=output,
                           stderr=subprocess.DEVNULL, timeout=180, check=True)
            output.seek(0)
            return output.read(MAX_BYTES+1)

    return call
