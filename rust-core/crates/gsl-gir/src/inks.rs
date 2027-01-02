//! Resolve process and named inks from typed GIR before SVG preview conversion.
use serde_json::Value;
use std::collections::BTreeMap;

#[derive(Clone, Copy, Debug)]
pub enum Ink<'a> {
    Process([f32; 4]),
    Spot {
        name: &'a str,
        alternate: [f32; 4],
        tint: f32,
    },
}

#[derive(Default, Clone, Copy)]
pub struct Paints<'a> {
    pub fill: Option<Ink<'a>>,
    pub stroke: Option<Ink<'a>>,
    pub overprint: bool,
}

#[derive(Default)]
pub struct Plan<'a> {
    pub paints: BTreeMap<&'a str, Paints<'a>>,
    pub unsupported: Vec<String>,
    pub invalid: Vec<String>,
    effects: Vec<String>,
}

fn channels(color: &Value) -> Result<[f32; 4], String> {
    let mut result = [0.; 4];
    let channels = color["channels"]
        .as_array()
        .filter(|a| a.len() == 4)
        .ok_or("Expected four process components")?;
    for (value, channel) in result.iter_mut().zip(channels) {
        *value = (channel
            .as_f64()
            .filter(|x| (0.0..=100.).contains(x))
            .ok_or("CMYK components must be 0–100%")?
            / 100.) as f32;
    }
    Ok(result)
}

fn alternate(color: &Value) -> Result<[f32; 4], String> {
    if color["space"] == "cmyk" || color["channels"].as_array().is_some_and(|a| a.len() == 4) {
        return channels(color);
    }
    let rgb = color
        .get("fallback_rgb")
        .or_else(|| color.get("preview_rgb"))
        .unwrap_or(&color["channels"]);
    let mut values = [0.; 3];
    for (v, c) in values.iter_mut().zip(
        rgb.as_array()
            .filter(|a| a.len() == 3)
            .ok_or("Expected an RGB or CMYK alternate")?,
    ) {
        *v = c
            .as_f64()
            .filter(|x| (0.0..=255.).contains(x))
            .ok_or("Invalid RGB alternate")? as f32
            / 255.;
    }
    let max = values.into_iter().fold(0., f32::max);
    if max == 0. {
        return Ok([0., 0., 0., 1.]);
    }
    let [c, m, y] = values.map(|v| 1. - v / max);
    Ok([c, m, y, 1. - max])
}

fn resolve<'a>(color: &'a Value, plate: Option<&'a str>) -> Result<Option<Ink<'a>>, String> {
    if color.is_null() || color["space"] == "none" {
        return Ok(None);
    }
    let spot = color["space"] == "spot";
    if spot || plate.is_some() {
        let name = plate
            .or_else(|| color["ink_name"].as_str())
            .ok_or("Missing ink name")?;
        if name.trim().is_empty()
            || name.len() > 127
            || name.chars().any(char::is_control)
            || matches!(
                name,
                "None" | "All" | "Cyan" | "Magenta" | "Yellow" | "Black"
            )
        {
            return Err(format!("Invalid or reserved separation name '{name}'"));
        }
        let tint = if spot {
            match color.get("tint") {
                Some(v) => v.as_f64().ok_or("Invalid spot tint")?,
                None => 1.,
            }
        } else {
            1.
        };
        if !(0.0..=1.).contains(&tint) {
            return Err("Spot tint must be 0–100%".into());
        }
        return Ok(Some(Ink::Spot {
            name,
            alternate: alternate(color)?,
            tint: tint as f32,
        }));
    }
    if color["space"] == "cmyk" {
        return Ok(Some(Ink::Process(channels(color)?)));
    }
    Ok(None)
}

impl<'a> Plan<'a> {
    pub fn page(gir: &'a Value, page: &'a Value, managed: bool) -> Self {
        let mut plan = Self::default();
        for layer in page["layers"].as_array().into_iter().flatten() {
            if layer["visible"] == false || layer["opacity"].as_f64() == Some(0.) {
                continue;
            }
            if layer["is_plate"] == true {
                plan.unsupported
                    .push("Plate layers require an explicit plate on each object or group".into())
            }
            plan.walk(&gir["plates"], layer, None, false);
        }
        if managed || !plan.paints.is_empty() {
            plan.unsupported.append(&mut plan.effects);
        }
        plan
    }
    fn walk(
        &mut self,
        plates: &'a Value,
        n: &'a Value,
        mut plate: Option<&'a str>,
        mut overprint: bool,
    ) {
        if n["visible"] == false || n["opacity"].as_f64() == Some(0.) {
            return;
        }
        let id = n["id"].as_str().unwrap_or("");
        if let Some(key) = n["plate"].as_str() {
            plate = plates[key]["ink_name"].as_str();
            if plates[key]["choke_mm"].as_f64().unwrap_or(0.) != 0. {
                self.unsupported
                    .push(format!("Plate '{key}' uses unsupported choke"));
            }
            if plate.is_none() {
                self.invalid.push(format!("Unknown plate '{key}' on {id}"))
            }
            overprint = plates[key]["overprint"] == true;
        }
        overprint |= n["overprint"] == true;
        let gradient = &n["fill_gradient"];
        let ink_effect = gradient["stops"]
            .as_array()
            .into_iter()
            .flatten()
            .any(|s| matches!(s["color"]["space"].as_str(), Some("cmyk" | "spot")))
            || matches!(
                n["shadow"]["color"]["space"].as_str(),
                Some("cmyk" | "spot")
            );
        if ink_effect {
            self.unsupported
                .push(format!("Ink effect on '{id}' needs RGB proof mode"));
        } else if !gradient.is_null()
            || !n["shadow"].is_null()
            || n["blend"].as_str().is_some_and(|s| s != "normal")
            || n["opacity"].as_f64().unwrap_or(1.) != 1.
            || ["fill", "stroke"]
                .iter()
                .any(|key| n[*key]["alpha"].as_f64().unwrap_or(1.) != 1.)
        {
            self.effects
                .push(format!("Effect on ink page at '{id}' needs RGB proof mode"));
        }
        if !n["kind"].is_null() && n["kind"] != "group" {
            if n["kind"] == "image" && (plate.is_some() || overprint) {
                self.unsupported
                    .push(format!("Plate image '{id}' needs proof mode"))
            }
            let mut paints = Paints {
                overprint,
                ..Default::default()
            };
            for (key, dest) in [("fill", &mut paints.fill), ("stroke", &mut paints.stroke)] {
                if n[key].is_null()
                    && n["props"][key]
                        .as_str()
                        .and_then(|raw| raw.split_once('('))
                        .is_some_and(|(function, _)| matches!(function.trim(), "spot" | "cmyk"))
                {
                    self.invalid.push(format!("Malformed ink on {id} {key}"));
                    continue;
                }
                match resolve(&n[key], plate) {
                    Ok(ink) => *dest = ink,
                    Err(e) => self.invalid.push(format!("{id} {key}: {e}")),
                }
            }
            if let Some(name) = plate {
                let black = Ink::Spot {
                    name,
                    tint: 1.,
                    alternate: [0., 0., 0., 1.],
                };
                if n["kind"] == "line" && n["stroke"].is_null() {
                    paints.stroke = Some(black);
                } else if n["kind"] != "line" && n["fill"].is_null() {
                    paints.fill = Some(black);
                }
            }
            if (paints.fill.is_some() || paints.stroke.is_some() || overprint || plate.is_some())
                && (id.is_empty() || self.paints.insert(id, paints).is_some())
            {
                self.invalid
                    .push("Print inks require unique, named objects".into())
            }
        }
        for key in ["nodes", "children"] {
            for child in n[key].as_array().into_iter().flatten() {
                self.walk(plates, child, plate, overprint)
            }
        }
    }
}
