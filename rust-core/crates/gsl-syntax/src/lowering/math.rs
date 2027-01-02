use crate::{length_mm, tokenize, Token, TokenKind};

#[derive(Clone, Copy)]
pub(super) struct Context {
    pub parent: Option<[f64; 2]>,
    pub viewport: [f64; 2],
    pub seconds: f64,
}

#[derive(Clone, Copy)]
struct Quantity(f64, bool); // true for lengths in millimetres

struct Parser<'a, F> {
    tokens: &'a [Token],
    ctx: Context,
    lookup: F,
}

impl<F: FnMut(&str, &str) -> Result<f64, String>> Parser<'_, F> {
    fn peek(&self) -> &str {
        self.tokens.first().map_or("", |t| &t.lexeme)
    }
    fn take(&mut self, s: &str) -> bool {
        if self.peek() != s {
            return false;
        }
        self.tokens = &self.tokens[1..];
        true
    }
    fn expr(&mut self, min: u8, depth: u8) -> Result<Quantity, String> {
        if depth > 64 {
            return Err("Expression nesting limit exceeded".into());
        }
        let t = self.tokens.first().ok_or("Expected expression")?;
        self.tokens = &self.tokens[1..];
        let s = t.lexeme.as_str();
        let mut a = if s == "(" {
            let a = self.expr(0, depth + 1)?;
            if !self.take(")") {
                return Err("Expected closing parenthesis".into());
            }
            a
        } else if self.take("(") {
            let mut args = vec![self.expr(0, depth + 1)?];
            while self.take(",") {
                args.push(self.expr(0, depth + 1)?);
            }
            if !self.take(")") {
                return Err(format!("Unclosed {s}"));
            }
            let unit = args[0].1;
            if s != "tween" && args.iter().any(|v| v.1 != unit) {
                return Err("Incompatible dimensions".into());
            }
            match (s, args.as_slice()) {
                ("calc", [a]) => *a,
                ("min", _) => {
                    Quantity(args.iter().map(|v| v.0).fold(f64::INFINITY, f64::min), unit)
                }
                ("max", _) => Quantity(
                    args.iter().map(|v| v.0).fold(f64::NEG_INFINITY, f64::max),
                    unit,
                ),
                ("clamp", [lo, v, hi]) => Quantity(lo.0.max(v.0.min(hi.0)), unit),
                ("tween", [a, b, start, end])
                    if a.1 == b.1 && !start.1 && !end.1 && start.0 >= 0. && end.0 > start.0 =>
                {
                    Quantity(
                        a.0 + (b.0 - a.0)
                            * ((self.ctx.seconds - start.0) / (end.0 - start.0)).clamp(0., 1.),
                        unit,
                    )
                }
                _ => return Err(format!("Invalid arguments to {s}")),
            }
        } else if t.kind == TokenKind::Number {
            if let Ok(x) = s.parse::<f64>() {
                Quantity(x, false)
            } else if let Some(num) = s.strip_suffix('%') {
                Quantity(
                    num.parse::<f64>().map_err(|_| "Invalid percentage")? / 100.,
                    false,
                )
            } else if let Some(num) = s.strip_suffix("vw").or_else(|| s.strip_suffix("vh")) {
                Quantity(
                    num.parse::<f64>().map_err(|_| "Invalid viewport length")?
                        * self.ctx.viewport[usize::from(s.ends_with("vh"))]
                        / 100.,
                    true,
                )
            } else {
                Quantity(length_mm(s)?, true)
            }
        } else if let Some((name, axis)) = s.rsplit_once('.') {
            Quantity((self.lookup)(name, axis)?, true)
        } else {
            return Err(format!("Expected quantity, got {s}"));
        };
        loop {
            let op = match self.peek() {
                "+" | "-" if min <= 1 => 1,
                "*" | "/" if min <= 2 => 2,
                _ => break,
            };
            let sign = self.tokens[0].lexeme.as_str();
            self.tokens = &self.tokens[1..];
            let b = self.expr(op + 1, depth + 1)?;
            a = match sign {
                "+" if a.1 == b.1 => Quantity(a.0 + b.0, a.1),
                "-" if a.1 == b.1 => Quantity(a.0 - b.0, a.1),
                "*" if !a.1 || !b.1 => Quantity(a.0 * b.0, a.1 || b.1),
                "/" if b.0 != 0. && (a.1 || !b.1) => Quantity(a.0 / b.0, a.1 && !b.1),
                _ => return Err(format!("Invalid dimensions or divisor for {sign}")),
            }
        }
        if !a.0.is_finite() {
            return Err("Nonfinite expression".into());
        }
        Ok(a)
    }
}

pub(super) fn rewrite(
    raw: &str,
    ctx: Context,
    lookup: impl FnMut(&str, &str) -> Result<f64, String>,
) -> Result<String, String> {
    let tokens = tokenize(raw)?;
    let mut p = Parser {
        tokens: &tokens,
        ctx,
        lookup,
    };
    let mut out = vec![];
    while let Some(t) = p.tokens.first() {
        let s = t.lexeme.as_str();
        if t.kind == TokenKind::Eof {
            break;
        }
        if (t.kind == TokenKind::Ident
            && matches!(s, "calc" | "min" | "max" | "clamp" | "tween")
            && p.tokens.get(1).is_some_and(|t| t.kind == TokenKind::LParen))
            || (t.kind == TokenKind::Number && (s.ends_with("vw") || s.ends_with("vh")))
        {
            // Preserve angle and percent units outside arithmetic. The expression
            // evaluator otherwise normalizes all percentages to scalar factors.
            if s == "tween" && p.tokens.len() >= 10 {
                let args = &p.tokens[..10];
                if let Some(unit) = ["deg", "rad", "%"]
                    .into_iter()
                    .find(|u| args[2].lexeme.ends_with(u) || args[4].lexeme.ends_with(u))
                {
                    let mut values = args.to_vec();
                    for i in [2, 4] {
                        values[i].lexeme = values[i]
                            .lexeme
                            .strip_suffix(unit)
                            .ok_or("Incompatible tween units")?
                            .to_owned();
                    }

                    let mut parser = Parser {
                        tokens: &values,
                        ctx,
                        lookup: |_: &str, _: &str| Err("Expected numeric tween".into()),
                    };
                    let result = parser.expr(3, 0)?;
                    if !parser.tokens.is_empty() || result.1 {
                        return Err("Expected numeric tween".into());
                    }
                    p.tokens = &p.tokens[10..];
                    out.push(format!("{}{unit}", result.0));
                    continue;
                }
            }
            let q = p.expr(3, 0)?;
            out.push(format!("{}{}", q.0, if q.1 { "mm" } else { "" }));
        } else {
            out.push(if t.kind == TokenKind::String {
                format!("\"{s}\"")
            } else {
                s.to_owned()
            });
            p.tokens = &p.tokens[1..];
        }
    }
    Ok(out.join(" "))
}
