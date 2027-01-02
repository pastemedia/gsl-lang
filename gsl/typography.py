"""Shared Pango/HarfBuzz shaping and Cairo outlines in typographic points."""
from .diagnostics import Diagnostic, GSLError


def rtl_language(language):
    parts = language.lower().split("-")
    script = next((part for part in parts[1:] if len(part) == 4 and part.isalpha()), None)
    if script:
        return script in {"arab", "hebr", "thaa", "syrc", "nkoo", "adlm", "rohg"}
    return parts[0] in {"ar", "he", "fa", "ur", "ps", "yi", "dv", "sd", "ug", "ckb"}


def is_rtl(direction, text):
    import unicodedata
    if direction != "auto":
        return direction == "rtl"
    depth = 0
    for ch in text:
        kind = unicodedata.bidirectional(ch)
        if kind in ("LRI", "RLI", "FSI"):
            depth += 1
        elif kind == "PDI":
            depth = max(0, depth - 1)
        elif kind == "B":
            depth = 0
        elif not depth and kind in ("R", "AL", "L"):
            return kind != "L"
    return False


def elongate(word):
    """Insert a single tatweel at an existing join, outside combining clusters."""
    import regex
    if any(c in word for c in "ـ\u200c\u200d"):
        return None
    prev = " "
    best = None
    for match in regex.finditer(r"\X", word):
        char = match.group()[0]
        if ("ء" <= prev <= "ي" and "ء" <= char <= "ي"
                and not (prev == "ل" and char in "اأإآ")
                and regex.fullmatch(r"[\p{jt=D}\p{jt=L}]", prev)
                and regex.fullmatch(r"[\p{jt=D}\p{jt=R}]", char)):
            best = match.start()
            if prev in "سشصض":
                break
        prev = char
    return word[:best] + "ـ" + word[best:] if best else None


def visual_words(frame, words, rtl):
    """Map visual word positions back to logical indices for justification."""
    from dataclasses import replace
    ctx, line, p, _ = layout(replace(frame, direction="rtl" if rtl else "ltr"), " ".join(words))
    rect = p.ffi.new("PangoRectangle *")
    offset = 0
    positions = []
    for word in words:
        p.pango.pango_layout_index_to_pos(line.pointer, offset, rect)
        positions.append(rect.x + min(0, rect.width))
        offset += len(word.encode()) + 1
    return sorted(range(len(words)), key=positions.__getitem__)


def parse_axes(value):
    import re
    axes = {}
    for item in value.split(","):
        match = re.fullmatch(r"([a-zA-Z0-9]{4})=([+-]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[eE][+-]?[0-9]+)?)", item.strip())
        if not match or len(axes) >= 32:
            raise ValueError("Expected up to 32 variation coordinates such as wdth=90,wght=550")
        tag, number = match.groups()
        if tag in axes or abs(float(number)) > 65536:
            raise ValueError("Duplicate or out-of-range variation coordinate")
        axes[tag] = float(number)
    return axes


def shaped(node):
    return bool(node.font_variations or node.font_optical_sizing == "auto"
                or node.font_features or node.direction != "auto" or "," in node.font_family
                or any(ord(c) >= 0x300 for c in node.content))


def layout(node, text):
    try:
        import cairocffi as cairo
        import pangocffi as p
        import pangocairocffi as pc
    except (ImportError, OSError) as exc:
        raise GSLError([Diagnostic("GSL-TEXT-001", "error", "Install Pango and Cairo to shape text")]) from exc
    ctx = cairo.Context(cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None))
    line = pc.create_layout(ctx)
    # Measurements and outlines share a 128 px/em design space. Rounding each
    # advance to a pixel here can change line breaks and half-em grid slots.
    p.pango.pango_context_set_round_glyph_positions(line.context.pointer, False)
    font = p.FontDescription()
    font.family = node.font_family
    font.weight = node.font_weight
    if node.font_variations or node.font_optical_sizing == "auto":
        axes = parse_axes(node.font_variations) if node.font_variations else {}
        if node.font_optical_sizing == "auto":
            axes.setdefault("opsz", node.font_size_pt)
        axes.setdefault("wght", node.font_weight)
        settings = ",".join(f"{tag}={value:.9g}" for tag, value in axes.items())
        p.pango.pango_font_description_set_variations(font.pointer, settings.encode())
    font.set_absolute_size(1024 * 128)
    line.font_description = font
    if node.language:
        lang = p.pango.pango_language_from_string(node.language.encode())
        p.pango.pango_context_set_language(line.context.pointer, lang)
    if node.direction != "auto":
        p.pango.pango_layout_set_auto_dir(line.pointer, False)
        p.pango.pango_context_set_base_dir(line.context.pointer, int(node.direction == "rtl"))
    attrs = p.AttrList()
    end = len(text.encode())
    if node.font_features:
        attrs.insert(p.Attribute.from_font_features(node.font_features, 0, end))
    if node.letter_spacing_pt:
        attrs.insert(p.Attribute.from_letter_spacing(round(node.letter_spacing_pt * 131072 / node.font_size_pt), 0, end))
    line.attributes = attrs
    line.text = text
    return ctx, line, p, pc


def wrap(node, *, starts=None):
    ctx, line, p, _ = layout(node, node.content)
    if node.w_mm > 0:
        line.width = min(2**31-1, round(node.w_mm * 72 / 25.4 * 131072 / node.font_size_pt))
        line.wrap = p.WrapMode.WORD_CHAR
    data = node.content.encode()
    result = []
    for index in range(line.get_line_count()):
        row = p.pango.pango_layout_get_line_readonly(line.pointer, index)
        offset = p.pango.pango_layout_line_get_start_index(row)
        if starts is not None:
            starts.append(offset)
        length = p.pango.pango_layout_line_get_length(row)
        result.append(data[offset:offset + length].decode().rstrip())
    node.missing_glyphs = p.pango.pango_layout_get_unknown_glyphs_count(line.pointer)
    return result


def clip_bounds(node):
    """Local clip in mm. Leave the outside edges open for glyph overhang."""
    if node.shape_context:
        offset = node.shape_context["offset_mm"]
        pad = max(1., node.font_size_pt * 25.4 / 72 * node.line_height)
        left = pad if offset < .0001 else 0.
        right = pad if offset + node.w_mm >= node.shape_context["width_mm"] - .0001 else 0.
        return -left, -pad, node.w_mm + left + right, pad * 3
    if node.overflow == "clip" and node.w_mm and node.h_mm:
        return 0., 0., node.w_mm, node.h_mm
    return None


def outlines(node):
    """Yield M/L/C/Z commands relative to the top left of the frame."""
    scale = node.font_size_pt / 128
    for i, text in enumerate(node.wrapped_lines or [node.content]):
        ctx, line, _, pc = layout(node, node.shape_context["text"] if node.shape_context else text)
        width = line.get_size()[0] / 1024 * scale
        gap = node.w_mm * 72 / 25.4 - width if node.w_mm else 0
        x = gap * {"right": 1, "center": .5}.get(node.text_align, 0)
        if node.shape_context:
            x -= node.shape_context["offset_mm"] * 72 / 25.4
        baseline = (i * node.line_height + .85) * node.font_size_pt
        y = baseline - line.get_baseline() / 1024 * scale
        pc.layout_path(ctx, line)
        if node.text_decoration in ("underline", "line-through"):
            offset = 15 if node.text_decoration == "underline" else -38
            ctx.rectangle(0, line.get_baseline() / 1024 + offset, width / scale, 6)
        for op, points in ctx.copy_path():
            yield "MLCZ"[op], tuple(v * scale + (x if j % 2 == 0 else y) for j, v in enumerate(points))


def raster(node, overlay, x, y, ppi, color):
    from PIL import Image
    import cairocffi as cairo
    surface = cairo.ImageSurface(cairo.FORMAT_A8, *overlay.size)
    ctx = cairo.Context(surface)
    ctx.translate(x, y)
    ctx.scale(ppi / 72, ppi / 72)
    if bounds := clip_bounds(node):
        ctx.rectangle(*(v * 72 / 25.4 for v in bounds))
        ctx.clip()
    commands = dict(M=ctx.move_to, L=ctx.line_to, C=ctx.curve_to, Z=ctx.close_path)
    for op, points in outlines(node):
        commands[op](*points)
    ctx.fill()
    surface.flush()
    mask = Image.frombytes("L", overlay.size, bytes(surface.get_data()), "raw", "L", surface.get_stride())
    overlay.paste(color[:3] + (255,), (0, 0, *overlay.size))
    overlay.putalpha(mask.point(lambda a: round(a * color[3] / 255)))
