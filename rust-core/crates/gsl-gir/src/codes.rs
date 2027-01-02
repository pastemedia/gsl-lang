use super::{prop_val, NodeAst};
use barcoders::sym::code128::Code128;
use qrcode::{Color, EcLevel, QrCode};
use std::fmt::Write;

pub(super) fn payload(n: &NodeAst) -> &str {
    prop_val(n, "@payload").unwrap_or_else(|| {
        gsl_syntax::string_content(
            prop_val(n, "data")
                .or_else(|| prop_val(n, "content"))
                .unwrap_or(""),
        )
    })
}

pub(super) fn validate(n: &NodeAst) -> Result<(), String> {
    let data = payload(n);
    if data.is_empty() {
        return Err(format!("Expected nonempty code data on {}", n.id));
    }
    if n.kind == "barcode" {
        // Keep the encoder’s signed 32-bit weighted checksum within range.
        if data.len() > 6500 {
            return Err(format!("Code 128B exceeds 6500 bytes on {}", n.id));
        }
        if !data.bytes().all(|b| (32..=126).contains(&b)) {
            return Err(format!("Code 128B requires printable ASCII on {}", n.id));
        }
    } else if data.len() > 2953 {
        return Err(format!("QR data exceeds 2953 UTF-8 bytes on {}", n.id));
    }
    Ok(())
}

// One path per symbol. Merge adjacent modules to avoid seams at fractional scales.
pub(super) fn path(n: &NodeAst, w: f64, h: f64) -> Result<(String, f64, f64), String> {
    let data = payload(n);
    validate(n)?;
    if !(w > 0. && h > 0.) {
        return Err(format!(
            "Expected data and positive code dimensions on {}",
            n.id
        ));
    }
    let (bits, columns, border, dx, dy) = if n.kind == "qrcode" {
        let qr = QrCode::with_error_correction_level(data.as_bytes(), EcLevel::L)
            .map_err(|e| format!("{}: {e}", n.id))?;
        let width = qr.width();
        let scale = w.min(h) / (width + 8) as f64;
        (
            qr.into_colors()
                .into_iter()
                .map(|c| c == Color::Dark)
                .collect::<Vec<_>>(),
            width,
            4,
            scale,
            scale,
        )
    } else {
        // The encoder uses Ɓ to select Code Set B.
        let bars = Code128::new(format!("Ɓ{data}"))
            .map_err(|_| format!("Invalid barcode on {}", n.id))?
            .encode();
        let width = bars.len();
        (
            bars.into_iter().map(|b| b != 0).collect(),
            width,
            10,
            w / (width + 20) as f64,
            h,
        )
    };
    let mut d = String::new();
    for (y, row) in bits.chunks(columns).enumerate() {
        let mut x = 0;
        while x < columns {
            if !row[x] {
                x += 1;
                continue;
            }
            let start = x;
            while x < columns && row[x] {
                x += 1;
            }
            let top = if n.kind == "qrcode" { y + border } else { 0 };
            let _ = write!(
                d,
                "M{} {}h{}v1H{}Z",
                start + border,
                top,
                x - start,
                start + border
            );
        }
    }
    Ok((d, dx, dy))
}
