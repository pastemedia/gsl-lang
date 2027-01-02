//! Shrink a plain text frame after automatic placement has resolved its bounds.
use super::{auto, dimensions, get, length, metrics, set, Composer, NodeAst};

pub(in crate::lowering::adaptive) fn validate(n: &NodeAst) -> Result<(), String> {
    if n.children
        .iter()
        .any(|c| c.kind == "span" && get(&c.props, "fit-text").is_some())
    {
        return Err("Set fit-text on a plain frame, not a span".into());
    }
    if get(&n.props, "fit-text").is_none() {
        return Ok(());
    }
    if n.kind != "text"
        || !n.children.is_empty()
        || auto(n)
        || get(&n.props, "content").is_none()
        || get(&n.props, "text-align") == Some("justify")
        || get(&n.props, "text-wrap") == Some("balance")
        || get(&n.props, "optical-margin") == Some("auto")
        || get(&n.props, "writing-mode").is_some_and(|s| s != "horizontal-tb")
        || n.props.iter().any(|p| {
            matches!(
                p.key.as_str(),
                "columns"
                    | "paginate"
                    | "next-frame"
                    | "footnote"
                    | "footnotes"
                    | "endnote"
                    | "endnotes"
                    | "toc"
                    | "bibliography"
                    | "index-list"
                    | "hyphens"
                    | "baseline-grid"
                    | "paragraph-gap"
                    | "hanging-indent"
                    | "first-line-indent"
                    | "wrap-around"
                    | "wrap-gap"
            )
        })
    {
        return Err(format!(
            "fit-text requires a plain content frame with fixed dimensions on {}",
            n.id
        ));
    }
    Ok(())
}

impl Composer {
    pub(super) fn fit_text(&mut self, n: &mut NodeAst, display: &str) -> Result<(), String> {
        let Some(raw) = get(&n.props, "fit-text") else {
            return Ok(());
        };
        let mut args = raw.split_whitespace();
        let min = args
            .next()
            .filter(|s| s.ends_with("pt"))
            .ok_or("Expected fit-text minimum in pt")?;
        let minimum = length(min)?;
        let preferred = metrics(n)?.0;
        if minimum <= 0. || minimum > preferred {
            return Err("Expected fit-text minimum above zero and no larger than font-size".into());
        }
        let limit = match args.next() {
            None => usize::MAX,
            Some(s) => s
                .parse::<usize>()
                .ok()
                .filter(|v| (1..=10000).contains(v) && args.next().is_none())
                .ok_or("Expected fit-text line limit from 1 to 10000")?,
        };
        let [w, h] = dimensions(n)?;
        if w <= 0. || h <= 0. {
            return Err(format!(
                "fit-text requires positive final width and height on {}",
                n.id
            ));
        }
        let mut fits = |size: f64| -> Result<bool, String> {
            set(&mut n.props, "font-size", format!("{size}mm"));
            let layout = self.layout(n, display, w)?;
            let lines = layout.starts.len();
            Ok(lines <= limit
                && layout.width <= w + 1e-8
                && metrics(n)?.1 * lines as f64 <= h + 1e-8)
        };
        if !fits(preferred)? {
            if !fits(minimum)? {
                return Err(format!(
                    "Text '{}' cannot fit at {}pt. Enlarge the frame or allow more lines",
                    n.id,
                    minimum * 72. / 25.4
                ));
            }
            let (mut low, mut high) = (minimum, preferred);
            for _ in 0..24 {
                if high - low <= 0.01 * 25.4 / 72. {
                    break;
                }
                let mid = low + (high - low) / 2.;
                if fits(mid)? {
                    low = mid;
                } else {
                    high = mid;
                }
            }
            set(&mut n.props, "font-size", format!("{low}mm"));
        }
        n.props.retain(|p| p.key != "fit-text");
        Ok(())
    }
}
