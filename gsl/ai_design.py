"""Offline AI-assisted graphic design generator and critique engine for GSL.

Provides:
  - generate_design_gsl(): Intent/prompt -> production-ready GSL source (posters, cards,
    social posts, thumbnails, flyers, packaging labels, certificates, menus, invoices)
    with gradients, drop shadows, typography hierarchy, QR codes, barcodes, and @plate die-cut.
  - critique_gir(): Objective design audit scoring WCAG 2.1 text contrast, safe-area margins,
    bleed coverage, typography hierarchy, overflow, and image PPI, returning actionable
    suggestions and patch operations compatible with `gsl patch`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Dict, List, Optional, Tuple

from .color import GSLColor
from .gir import GIRDocument, GIRNode

# (width_mm, height_mm, bleed_mm, safe_inset_mm, preview_ppi, description)
DESIGN_PRESETS: Dict[str, Tuple[float, float, float, float, float, str]] = {
    "poster": (210.0, 297.0, 3.0, 8.0, 144.0, "A4 Print Poster"),
    "poster-a3": (297.0, 420.0, 3.0, 10.0, 144.0, "A3 Print Poster"),
    "card": (90.0, 55.0, 3.0, 4.0, 300.0, "Standard Business Card"),
    "flyer": (148.0, 210.0, 3.0, 6.0, 200.0, "A5 Promotional Flyer"),
    "social": (285.75, 285.75, 0.0, 16.0, 96.0, "Instagram Square Post (1080x1080px)"),
    "story": (285.75, 508.0, 0.0, 18.0, 96.0, "Vertical Story / Reel Cover (1080x1920px)"),
    "thumbnail": (338.67, 190.5, 0.0, 14.0, 96.0, "YouTube Thumbnail (1280x720px)"),
    "banner": (419.1, 104.78, 0.0, 10.0, 96.0, "LinkedIn / Web Header Banner (1584x396px)"),
    "packaging": (120.0, 80.0, 3.0, 5.0, 300.0, "Packaging Label with Die-Cut & Barcode"),
    "certificate": (297.0, 210.0, 3.0, 12.0, 200.0, "A4 Landscape Certificate"),
    "menu": (210.0, 297.0, 3.0, 10.0, 144.0, "A4 Restaurant / Cafe Menu"),
    "invoice": (210.0, 297.0, 0.0, 12.0, 144.0, "A4 Clean Business Invoice"),
}

# Maps palette mood -> dict of CMYK strings + contrast metadata
PALETTE_HARMONIES: Dict[str, Dict[str, str]] = {
    "corporate": {
        "primary": "cmyk(100%, 76%, 0%, 28%)",
        "secondary": "cmyk(82%, 45%, 0%, 10%)",
        "accent": "cmyk(0%, 35%, 95%, 5%)",
        "bg": "cmyk(2%, 2%, 3%, 0%)",
        "ink": "cmyk(80%, 70%, 60%, 80%)",
        "on_primary": "white",
    },
    "luxury": {
        "primary": "cmyk(75%, 68%, 62%, 88%)",
        "secondary": "cmyk(60%, 55%, 50%, 78%)",
        "accent": "cmyk(8%, 28%, 85%, 10%)",
        "bg": "cmyk(2%, 3%, 7%, 0%)",
        "ink": "cmyk(70%, 65%, 60%, 88%)",
        "on_primary": "white",
    },
    "vibrant": {
        "primary": "cmyk(88%, 82%, 0%, 0%)",
        "secondary": "cmyk(0%, 88%, 62%, 0%)",
        "accent": "cmyk(0%, 15%, 96%, 0%)",
        "bg": "cmyk(0%, 0%, 0%, 0%)",
        "ink": "cmyk(85%, 80%, 65%, 80%)",
        "on_primary": "white",
    },
    "minimal": {
        "primary": "cmyk(0%, 0%, 0%, 92%)",
        "secondary": "cmyk(0%, 0%, 0%, 60%)",
        "accent": "cmyk(0%, 78%, 72%, 0%)",
        "bg": "cmyk(0%, 0%, 0%, 2%)",
        "ink": "cmyk(0%, 0%, 0%, 90%)",
        "on_primary": "white",
    },
    "nature": {
        "primary": "cmyk(82%, 22%, 78%, 28%)",
        "secondary": "cmyk(60%, 10%, 62%, 8%)",
        "accent": "cmyk(5%, 38%, 88%, 0%)",
        "bg": "cmyk(2%, 2%, 6%, 0%)",
        "ink": "cmyk(75%, 35%, 65%, 68%)",
        "on_primary": "white",
    },
    "tech": {
        "primary": "cmyk(95%, 85%, 20%, 65%)",
        "secondary": "cmyk(85%, 18%, 0%, 0%)",
        "accent": "cmyk(65%, 0%, 35%, 0%)",
        "bg": "cmyk(92%, 82%, 22%, 78%)",
        "ink": "cmyk(0%, 0%, 0%, 5%)",
        "on_primary": "white",
    },
    "sunset": {
        "primary": "cmyk(0%, 82%, 78%, 0%)",
        "secondary": "cmyk(18%, 90%, 0%, 10%)",
        "accent": "cmyk(0%, 22%, 95%, 0%)",
        "bg": "cmyk(0%, 4%, 8%, 0%)",
        "ink": "cmyk(75%, 80%, 55%, 70%)",
        "on_primary": "white",
    },
    "monochrome": {
        "primary": "cmyk(0%, 0%, 0%, 95%)",
        "secondary": "cmyk(0%, 0%, 0%, 70%)",
        "accent": "cmyk(0%, 0%, 0%, 35%)",
        "bg": "cmyk(0%, 0%, 0%, 3%)",
        "ink": "cmyk(0%, 0%, 0%, 92%)",
        "on_primary": "white",
    },
}


def _detect_preset(prompt: str, explicit_type: Optional[str]) -> str:
    if explicit_type and explicit_type.lower() in DESIGN_PRESETS:
        return explicit_type.lower()
    low = (prompt or "").lower()
    keywords = [
        ("business card", "card"), ("card", "card"),
        ("packaging", "packaging"), ("label", "packaging"), ("box", "packaging"),
        ("certificate", "certificate"), ("award", "certificate"), ("diploma", "certificate"),
        ("instagram", "social"), ("social", "social"), ("square post", "social"),
        ("story", "story"), ("reel", "story"),
        ("thumbnail", "thumbnail"), ("youtube", "thumbnail"),
        ("banner", "banner"), ("linkedin", "banner"), ("header", "banner"),
        ("flyer", "flyer"), ("brochure", "flyer"),
        ("menu", "menu"), ("cafe", "menu"), ("restaurant", "menu"),
        ("invoice", "invoice"), ("receipt", "invoice"), ("bill", "invoice"),
        ("a3", "poster-a3"), ("poster", "poster"),
    ]
    for kw, preset in keywords:
        if kw in low:
            return preset
    return "poster"


def _detect_palette(prompt: str, explicit_palette: Optional[str]) -> str:
    if explicit_palette and explicit_palette.lower() in PALETTE_HARMONIES:
        return explicit_palette.lower()
    low = (prompt or "").lower()
    mapping = [
        ("luxury", "luxury"), ("gold", "luxury"), ("premium", "luxury"), ("black", "luxury"),
        ("vibrant", "vibrant"), ("neon", "vibrant"), ("colorful", "vibrant"), ("bold", "vibrant"),
        ("minimal", "minimal"), ("clean", "minimal"), ("swiss", "minimal"),
        ("nature", "nature"), ("green", "nature"), ("organic", "nature"), ("eco", "nature"),
        ("tech", "tech"), ("cyber", "tech"), ("dark", "tech"), ("ai", "tech"), ("software", "tech"),
        ("sunset", "sunset"), ("warm", "sunset"), ("orange", "sunset"),
        ("mono", "monochrome"), ("grayscale", "monochrome"),
    ]
    for kw, pal in mapping:
        if kw in low:
            return pal
    return "corporate"


def _escape_str(s: str) -> str:
    return (s or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").strip()


def generate_design_gsl(
    prompt: str = "",
    design_type: Optional[str] = None,
    palette_name: Optional[str] = None,
    size_mm: Optional[Tuple[float, float]] = None,
    brand: str = "GSL STUDIO",
    title: Optional[str] = None,
    subtitle: Optional[str] = None,
    qr_url: Optional[str] = None,
    barcode_value: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate complete, valid, print-ready GSL source from a prompt and optional overrides."""
    preset = _detect_preset(prompt, design_type)
    pal_key = _detect_palette(prompt, palette_name)
    pal = PALETTE_HARMONIES[pal_key]
    w, h, bleed, safe, ppi, desc = DESIGN_PRESETS[preset]
    if size_mm:
        w, h = float(size_mm[0]), float(size_mm[1])

    doc_title = title or (prompt.strip()[:48].title() if prompt.strip() else desc.upper())
    doc_sub = subtitle or "Designed natively with GSL — print & digital ready"
    use_qr = qr_url if qr_url is not None else ("https://gsl-lang.org" if preset in ("card", "poster", "poster-a3", "flyer", "packaging", "menu") else None)
    use_bc = barcode_value if barcode_value is not None else ("GSL-2027-001" if preset in ("packaging", "invoice") else None)

    is_compact = w <= 110.0 or h <= 80.0
    is_dark_bg = pal_key == "tech"
    bg_fill = pal["bg"]
    text_on_bg = "white" if is_dark_bg else pal["ink"]
    hero_h = h * (0.38 if is_compact else (0.32 if h >= w else 0.44))

    title_pt = round(max(10.0, min(42.0, min(w, h) * (0.16 if is_compact else 0.14))), 1)
    sub_pt = round(max(6.5, title_pt * 0.42), 1)
    body_pt = round(max(5.5, title_pt * 0.34), 1)

    extra_plate = ""
    extra_plate_node = ""
    if preset == "packaging":
        extra_plate = """
@plate die-cut {
  type: cutting;
  ink-name: "DieCut";
  overprint: true;
}
"""
        extra_plate_node = f"""
    layer dieline {{
      rect cut_outline {{
        at: 1.5mm 1.5mm;
        size: {w - 3.0:.2f}mm {h - 3.0:.2f}mm;
        radius: 4mm;
        fill: none;
        stroke: spot("DieCut", cmyk(0%, 100%, 0%, 0%));
        stroke-width: 0.3mm;
        stroke-dasharray: 2.5mm 1.2mm;
        plate: die-cut;
      }}
    }}"""

    code_nodes: List[str] = []
    if use_qr:
        qr_sz = round(min(w, h) * (0.28 if is_compact else 0.14), 1)
        qx = round(w - safe - qr_sz, 2)
        qy = round(h - safe - qr_sz, 2)
        code_nodes.append(
            f"""      qrcode qr_link {{
        at: {qx}mm {qy}mm;
        size: {qr_sz}mm {qr_sz}mm;
        data: "{_escape_str(use_qr)}";
        fill: {text_on_bg if is_dark_bg else pal['primary']};
        shadow: 0.8mm 1.2mm 2mm rgba(0, 0, 0, 0.22);
      }}"""
        )

    if use_bc:
        bc_w = round(min(w * 0.46, 56.0), 1)
        bc_h = round(max(10.0, min(18.0, h * 0.18)), 1)
        bx = round(safe, 2)
        by = round(h - safe - bc_h, 2)
        code_nodes.append(
            f"""      barcode product_code {{
        at: {bx}mm {by}mm;
        size: {bc_w}mm {bc_h}mm;
        data: "{_escape_str(use_bc)}";
        fill: black;
      }}"""
        )

    if preset == "invoice":
        tb_y = round(hero_h + safe + 18.0, 2)
        tb_w = round(w - 2 * safe, 2)
        tb_h = 56.0
        code_nodes.append(
            f"""      table invoice_items {{
        at: {safe:.1f}mm {tb_y:.2f}mm;
        size: {tb_w:.2f}mm {tb_h:.2f}mm;
        header-fill: theme.primary;
        header-color: white;
        stripe-fill: cmyk(2%, 2%, 3%, 0%);
        stroke: cmyk(0%, 0%, 0%, 20%);
        stroke-width: 0.25mm;
        font-family: "Noto Sans";
        font-size: 9.5pt;
        padding: 2mm;
        fill: {text_on_bg};
        rows: "Item | Qty | Rate | Total\\nDesign Concept | 1 | 250.00 | 250.00\\nPrint Production | 500 | 0.80 | 400.00\\nFinishing & Delivery | 1 | 75.00 | 75.00";
      }}"""
        )
    elif preset == "menu":
        tb_y = round(hero_h + safe + 18.0, 2)
        tb_w = round(w - 2 * safe, 2)
        tb_h = 64.0
        code_nodes.append(
            f"""      table menu_items {{
        at: {safe:.1f}mm {tb_y:.2f}mm;
        size: {tb_w:.2f}mm {tb_h:.2f}mm;
        header-fill: theme.primary;
        header-color: white;
        stripe-fill: cmyk(2%, 2%, 4%, 0%);
        stroke: cmyk(0%, 0%, 0%, 15%);
        stroke-width: 0.2mm;
        font-family: "Noto Sans";
        font-size: 10pt;
        padding: 2.2mm;
        fill: {text_on_bg};
        rows: "Dish | Notes | Price\\nHouse Espresso | Double shot, single origin | $4.50\\nMatcha Latte | Oat milk, ceremonial grade | $6.00\\nArtisan Croissant | Freshly baked butter pastry | $5.00";
      }}"""
        )

    code_block = ("\n" + "\n".join(code_nodes)) if code_nodes else ""
    bleed_x = -bleed
    bleed_y = -bleed
    full_w = w + 2 * bleed
    full_h = h + 2 * bleed

    safe_inner_w = max(10.0, w - 2 * safe)
    accent_y = round(hero_h, 2)
    accent_h = round(max(1.0, h * 0.015), 2)
    body_y = round(hero_h + safe * 0.9, 2)

    card_shadow = "1.2mm 2mm 3.5mm rgba(0, 0, 0, 0.24)" if not is_compact else "0.5mm 0.8mm 1.6mm rgba(0, 0, 0, 0.18)"

    gsl_src = f"""@version 0.6;

@palette theme {{
  primary: {pal['primary']};
  secondary: {pal['secondary']};
  accent: {pal['accent']};
  bg: {bg_fill};
  ink: {pal['ink']};
}}
{extra_plate}
document ai_{preset.replace('-', '_')} {{
  size: {w:.2f}mm {h:.2f}mm;
  bleed: {bleed:.1f}mm;
  safe-inset: {safe:.1f}mm;
  preview-ppi: {int(ppi)}ppi;

  page front {{
    layer background {{
      rect paper {{
        at: {bleed_x:.1f}mm {bleed_y:.1f}mm;
        size: {full_w:.2f}mm {full_h:.2f}mm;
        fill: theme.bg;
      }}
      rect hero_band {{
        at: {bleed_x:.1f}mm {bleed_y:.1f}mm;
        size: {full_w:.2f}mm {hero_h + bleed:.2f}mm;
        fill: linear-gradient(135deg, {pal['primary']}, {pal['secondary']});
        shadow: {card_shadow};
      }}
      rect accent_bar {{
        at: 0mm {accent_y}mm;
        size: {w:.2f}mm {accent_h}mm;
        fill: theme.accent;
      }}
      circle deco_glow {{
        at: {w * 0.86:.2f}mm {hero_h * 0.45:.2f}mm;
        radius: {min(w, h) * 0.18:.2f}mm;
        fill: radial-gradient(rgba(255, 255, 255, 0.28), rgba(255, 255, 255, 0.0));
        blend: screen;
      }}
    }}

    layer typography {{
      text brand_tag {{
        content: "{_escape_str(brand)}";
        at: {safe:.1f}mm {safe:.1f}mm;
        size: {safe_inner_w:.2f}mm {max(5.0, hero_h * 0.22):.2f}mm;
        font-family: "Noto Sans";
        font-size: {sub_pt:.1f}pt;
        font-weight: 700;
        letter-spacing: 1.5pt;
        text-transform: uppercase;
        fill: {pal['accent']};
      }}
      text main_title {{
        content: "{_escape_str(doc_title)}";
        at: {safe:.1f}mm {safe + max(6.0, hero_h * 0.22):.2f}mm;
        size: {safe_inner_w:.2f}mm {max(10.0, hero_h * 0.55):.2f}mm;
        font-family: "Noto Sans";
        font-size: {title_pt:.1f}pt;
        font-weight: 800;
        line-height: 1.15;
        fill: {pal['on_primary']};
      }}
      text body_copy {{
        content: "{_escape_str(doc_sub)}";
        at: {safe:.1f}mm {body_y:.2f}mm;
        size: {safe_inner_w * (0.68 if use_qr else 1.0):.2f}mm {max(12.0, h * 0.28):.2f}mm;
        font-family: "Noto Sans";
        font-size: {body_pt:.1f}pt;
        font-weight: 400;
        line-height: 1.35;
        fill: {text_on_bg};
      }}{code_block}
    }}{extra_plate_node}
  }}
}}
"""
    return {
        "preset": preset,
        "description": desc,
        "palette": pal_key,
        "size_mm": [round(w, 2), round(h, 2)],
        "bleed_mm": bleed,
        "source": gsl_src,
    }


def _relative_luminance(rgb: Tuple[int, int, int]) -> float:
    def lin(c: int) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast_ratio(c1: Tuple[int, int, int], c2: Tuple[int, int, int]) -> float:
    l1 = _relative_luminance(c1)
    l2 = _relative_luminance(c2)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def _node_contains(outer: GIRNode, x: float, y: float) -> bool:
    if outer.kind != "rect":
        return False
    return (outer.x_mm <= x <= outer.x_mm + outer.w_mm) and (outer.y_mm <= y <= outer.y_mm + outer.h_mm)


def critique_gir(gir: GIRDocument) -> Dict[str, Any]:
    """Audit a compiled GIRDocument for graphic design quality, accessibility, and print readiness."""
    findings: List[Dict[str, Any]] = []
    suggested_patches: List[Dict[str, Any]] = []
    score = 100

    for page in gir.pages:
        all_nodes: List[GIRNode] = []
        for layer in page.layers:
            if layer.visible:
                all_nodes.extend(layer.nodes)

        # 1. Bleed coverage check
        if page.bleed_mm > 0:
            has_bleed_bg = any(
                n.kind == "rect"
                and n.x_mm <= -page.bleed_mm + 0.01
                and n.y_mm <= -page.bleed_mm + 0.01
                and n.x_mm + n.w_mm >= page.trim_box.w_mm + page.bleed_mm - 0.01
                and n.y_mm + n.h_mm >= page.trim_box.h_mm + page.bleed_mm - 0.01
                for n in all_nodes
            )
            if not has_bleed_bg:
                score -= 10
                findings.append({
                    "category": "print-bleed",
                    "severity": "warning",
                    "message": f"No background rectangle covers the {page.bleed_mm}mm bleed area on page '{page.id}'.",
                })

        text_nodes = [n for n in all_nodes if n.kind == "text"]
        font_sizes = sorted({round(n.font_size_pt, 1) for n in text_nodes}, reverse=True)

        # 2. Typography hierarchy check
        if len(text_nodes) >= 2 and len(font_sizes) == 1:
            score -= 8
            findings.append({
                "category": "typography-hierarchy",
                "severity": "warning",
                "message": "All text nodes use the same font size; vary heading and body sizes for clear hierarchy.",
            })

        # 3. Per-node contrast, safe-area, overflow, and image PPI
        for idx, node in enumerate(all_nodes):
            if node.kind == "text":
                # Overflow
                if node.overflowed:
                    score -= 12
                    findings.append({
                        "category": "overflow",
                        "severity": "error",
                        "node_id": node.id,
                        "message": f"Text node '{node.id}' overflows its bounding box.",
                    })

                # Safe inset check
                if page.safe_inset_mm > 0:
                    if (
                        node.x_mm < page.safe_inset_mm - 0.05
                        or node.y_mm < page.safe_inset_mm - 0.05
                        or (node.x_mm + node.w_mm) > (page.trim_box.w_mm - page.safe_inset_mm + 0.05)
                    ):
                        score -= 6
                        findings.append({
                            "category": "safe-margin",
                            "severity": "warning",
                            "node_id": node.id,
                            "message": f"Text '{node.id}' encroaches on the {page.safe_inset_mm}mm safe margin.",
                        })

                # WCAG contrast against topmost underlying rect
                bg_rgb = (255, 255, 255)
                cx = node.x_mm + max(0.0, node.w_mm) / 2.0
                cy = node.y_mm + max(0.0, node.h_mm) / 2.0
                for prev in all_nodes[:idx]:
                    if _node_contains(prev, cx, cy) and prev.fill and not prev.fill.is_none:
                        bg_rgb = prev.fill.to_rgb_tuple()
                fg_rgb = node.fill.to_rgb_tuple() if (node.fill and not node.fill.is_none) else (0, 0, 0)
                ratio = contrast_ratio(fg_rgb, bg_rgb)
                min_req = 3.0 if node.font_size_pt >= 18.0 else 4.5
                if ratio < min_req:
                    score -= 15
                    suggested_fill = "white" if _relative_luminance(bg_rgb) < 0.45 else "black"
                    findings.append({
                        "category": "contrast",
                        "severity": "error",
                        "node_id": node.id,
                        "contrast_ratio": round(ratio, 2),
                        "required_ratio": min_req,
                        "message": f"Text '{node.id}' has low contrast ({ratio:.2f}:1 < {min_req}:1). Suggest fill: {suggested_fill}.",
                    })
                    suggested_patches.append({
                        "op": "set-prop",
                        "node_id": node.id,
                        "property": "fill",
                        "value": suggested_fill,
                    })

            elif node.kind == "image" and node.effective_ppi is not None and node.effective_ppi < 250.0:
                score -= 8
                findings.append({
                    "category": "image-resolution",
                    "severity": "warning",
                    "node_id": node.id,
                    "effective_ppi": round(node.effective_ppi, 1),
                    "message": f"Image '{node.id}' effective resolution is {node.effective_ppi:.0f} ppi (recommended >= 250 ppi for print).",
                })

    score = max(0, min(100, score))
    grade = "A" if score >= 90 else ("B" if score >= 80 else ("C" if score >= 70 else ("D" if score >= 60 else "F")))
    return {
        "document_id": gir.id,
        "score": score,
        "grade": grade,
        "finding_count": len(findings),
        "findings": findings,
        "suggested_patches": suggested_patches,
    }
