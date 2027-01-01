//! Exact fixed-point rational physical units for GSL (1 in = 25.4 mm = 72 pt = 96 px).
//! Zero external dependencies; deterministic nearest-pixel half-up rounding.

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Length {
    /// Exact rational value in millimetres: num / den.
    pub num: i128,
    pub den: i128,
}

impl Length {
    pub fn from_mm(mm: i128) -> Self {
        Self { num: mm, den: 1 }
    }

    pub fn from_inches(inches: i128) -> Self {
        Self { num: inches * 254, den: 10 }
    }

    pub fn from_pt(pt: i128) -> Self {
        Self { num: pt * 254, den: 720 }
    }

    pub fn from_px(px: i128) -> Self {
        Self { num: px * 254, den: 960 }
    }

    pub fn as_mm_f64(self) -> f64 {
        (self.num as f64) / (self.den as f64)
    }

    /// Nearest-pixel half-away-from-zero conversion matching GSL golden geometry:
    /// A4 (210x297mm) @ 300ppi -> 2480 x 3508 px
    /// A4 + 3mm bleed (216x303mm) @ 300ppi -> 2551 x 3579 px
    pub fn to_pixels(self, ppi: i128) -> i64 {
        // exact_px = (num / den) / (254 / 10) * ppi = (num * 10 * ppi) / (den * 254)
        let n = self.num * 10 * ppi;
        let d = self.den * 254;
        if n >= 0 {
            ((n * 2 + d) / (d * 2)) as i64
        } else {
            -(((n.abs() * 2 + d) / (d * 2)) as i64)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn golden_a4_300ppi_geometry() {
        assert_eq!(Length::from_mm(210).to_pixels(300), 2480);
        assert_eq!(Length::from_mm(297).to_pixels(300), 3508);
        assert_eq!(Length::from_mm(216).to_pixels(300), 2551);
        assert_eq!(Length::from_mm(303).to_pixels(300), 3579);
    }

    #[test]
    fn exact_unit_identities() {
        assert!((Length::from_inches(1).as_mm_f64() - 25.4).abs() < 1e-9);
        assert!((Length::from_pt(72).as_mm_f64() - 25.4).abs() < 1e-9);
        assert!((Length::from_px(96).as_mm_f64() - 25.4).abs() < 1e-9);
    }
}
