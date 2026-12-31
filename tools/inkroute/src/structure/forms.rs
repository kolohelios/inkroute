//! Review-only field hypotheses on ruled panels. No dictionaries or templates.
use super::{Box4, Report, MAX};
use serde::Serialize;

#[derive(Serialize)]
pub struct Forms {
    pub version: u8,
    pub width: usize,
    pub height: usize,
    pub review_required: bool,
    pub truncated: bool,
    pub fields: Vec<Field>,
}
#[derive(Serialize)]
pub struct Field {
    pub id: usize,
    pub panel: usize,
    pub row: usize,
    pub status: &'static str,
    pub label: Option<Box4>,
    pub value: Option<Box4>,
}
struct Page<'a> {
    width: usize,
    gray: &'a [u8],
    rgb: &'a [u8],
}
#[derive(PartialEq, Clone, Copy)]
enum Role {
    Label,
    Entry,
    Mask,
}

impl Page<'_> {
    // Re-estimate rules from the original pixels, including faint rules crossing ink.
    fn rules(&self, [x, y, w, h]: Box4) -> Vec<usize> {
        let mut peaks: Vec<(usize, usize)> = vec![];
        for v in y.max(7)..(y + h).min((self.gray.len() / self.width).saturating_sub(7)) {
            let hits = (x..x + w)
                .step_by(3)
                .filter(|&u| {
                    let i = v * self.width + u;
                    let a = self.gray[i - 7 * self.width];
                    let b = self.gray[i + 7 * self.width];
                    a.abs_diff(b) < 40 && self.gray[i].saturating_add(14) < a.min(b)
                })
                .count();
            if hits * 3 * 5 < w {
                continue;
            }
            if let Some((row, score)) = peaks.last_mut() {
                if v - *row < 18 {
                    if hits > *score {
                        *row = v;
                        *score = hits;
                    }
                    continue;
                }
            }
            peaks.push((v, hits));
        }
        // Broad runs of printed words sometimes resemble an extra rule.
        let mut gaps: Vec<_> = peaks.windows(2).map(|p| p[1].0 - p[0].0).collect();
        gaps.sort_unstable();
        let pitch = gaps.get(gaps.len() / 2).copied().unwrap_or(0);
        let mut rows = vec![];
        for (v, score) in peaks {
            if let Some((last, best)) = rows.last_mut() {
                if (v - *last) * 3 < pitch * 2 {
                    if score > *best {
                        *last = v;
                        *best = score;
                    }
                    continue;
                }
            }
            rows.push((v, score));
        }
        rows.into_iter().map(|p| p.0).collect()
    }
    fn role(&self, i: usize) -> Option<Role> {
        let [r, g, b] = [self.rgb[3 * i], self.rgb[3 * i + 1], self.rgb[3 * i + 2]];
        if self.gray[i] >= 184 {
            return None;
        }
        if b > r.saturating_add(2) && b >= g {
            Some(Role::Entry)
        } else if r > b.saturating_add(3) || self.gray[i] < 110 {
            Some(Role::Label)
        } else {
            None
        }
    }
    // Look for solid blocks, not the absence of an OCR reading. Bright patches
    // must occupy a large interior span; a clean white page is not a mask.
    fn mask(&self, x: usize, end: usize, top: usize, bottom: usize) -> Option<Box4> {
        for dark in [true, false] {
            let mut start = None;
            let inset = (bottom - top) / 4;
            // Solid black strokes can sit well above or below mid-band.
            // Require a common vertical span across the whole candidate.
            let mut span = (top, bottom);
            for u in x..=end {
                let hit = if u == end {
                    false
                } else if dark {
                    let black = |v: &usize| self.gray[*v * self.width + u] < 12;
                    let first = (top..bottom).find(black).unwrap_or(bottom);
                    let last = (first..bottom).take_while(black).count() + first;
                    let next = (span.0.max(first), span.1.min(last));
                    if next.1.saturating_sub(next.0) * 5 >= bottom - top {
                        span = next;
                        true
                    } else {
                        false
                    }
                } else {
                    (top + inset..bottom - inset).all(|v| self.gray[v * self.width + u] == 255)
                };
                if hit {
                    start.get_or_insert(u);
                    continue;
                }
                span = (top, bottom);
                if let Some(left) = start.take() {
                    if u - left < 60 || left <= x + 4 || u + 4 >= end {
                        continue;
                    }
                    if !dark && (u - left) * 3 < end - x {
                        continue;
                    }
                    return Some([left, top, u - left, bottom - top]);
                }
            }
        }
        None
    }
    fn tokens(&self, x: usize, end: usize, top: usize, bottom: usize) -> Vec<(Role, Box4)> {
        let mask = self.mask(x, end, top, bottom);
        let mut tokens: Vec<(Role, Box4)> = vec![];
        let mut columns = Vec::new();
        for u in x..end {
            let (mut label, mut entry) = (0, 0);
            for v in top..bottom {
                match self.role(v * self.width + u) {
                    Some(Role::Label) => label += 1,
                    Some(Role::Entry) => entry += 1,
                    _ => (),
                }
            }
            columns.push((label, entry));
        }
        for (j, &(a, b)) in columns.iter().enumerate() {
            let u = x + j;
            if let Some(rect) = mask {
                if u == rect[0] {
                    tokens.push((Role::Mask, rect));
                }
                if u >= rect[0] && u < rect[0] + rect[2] {
                    continue;
                }
            }
            if a + b < 2 {
                continue;
            }
            let (l, e) = columns[j.saturating_sub(5)..(j + 6).min(columns.len())]
                .iter()
                .fold((0, 0), |(l, e), (a, b)| (l + a, e + b));
            let role = if e > l { Role::Entry } else { Role::Label };
            if let Some((prev, r)) = tokens.last_mut() {
                if *prev == role && u <= r[0] + r[2] + (bottom - top).max(24) {
                    r[2] = u + 1 - r[0];
                    continue;
                }
            }
            tokens.push((role, [u, top, 1, bottom - top]));
        }
        let mut merged: Vec<(Role, Box4)> = vec![];
        for (kind, r) in tokens {
            if r[2] < 9 {
                continue;
            }
            if let Some((k, prev)) = merged.last_mut() {
                if *k == kind && kind != Role::Mask && r[0] <= prev[0] + prev[2] + bottom - top {
                    prev[2] = r[0] + r[2] - prev[0];
                    continue;
                }
            }
            merged.push((kind, r));
        }
        merged
    }
}

impl Forms {
    pub(super) fn empty(report: &Report) -> Self {
        Self {
            version: 1,
            width: report.width,
            height: report.height,
            review_required: true,
            truncated: report.truncated,
            fields: vec![],
        }
    }

    fn push(
        &mut self,
        panel: usize,
        row: usize,
        status: &'static str,
        label: Option<Box4>,
        value: Option<Box4>,
    ) {
        if self.fields.len() >= MAX {
            self.truncated = true;
            return;
        }
        self.fields.push(Field {
            id: self.fields.len() + 1,
            panel,
            row,
            status,
            label,
            value,
        });
    }
    fn panel(&mut self, page: &Page, id: usize, bounds: Box4) {
        let [x, _, w, _] = bounds;
        let mut rules = page.rules(bounds);
        if rules.len() < 4 {
            return;
        }
        let pitch = rules[1] - rules[0];
        let first = rules[0];
        if first >= 2 * pitch {
            let heading = page.tokens(x, x + w, first - 2 * pitch, first - 3);
            if let Some((Role::Label, r)) = heading
                .iter()
                .find(|(k, r)| *k == Role::Label && r[2] > w / 3)
            {
                self.push(id, 1, "label_only", Some(*r), None);
            }
        }
        if rules[0] > pitch {
            rules.insert(0, rules[0] - pitch);
        }
        let end = (x + w + w / 8).min(page.width);
        let mut previous_single = false;
        for (index, pair) in rules.windows(2).enumerate() {
            let row = index + 2;
            let mut tokens = page.tokens(x, end, pair[0] + 3, pair[1] - 1);
            tokens.retain(|(k, r)| *k != Role::Label || r[2] >= pitch / 3);
            if tokens.len() == 1 && tokens[0].1[2] < pitch / 3 {
                tokens.clear();
            }
            if pair[1] <= first
                && !tokens
                    .iter()
                    .any(|(k, r)| *k == Role::Label && r[2] >= pitch)
            {
                continue;
            }
            if previous_single && tokens.len() == 1 && tokens[0].0 == Role::Entry {
                if let Some(prev) = self.fields.last_mut() {
                    prev.value = Some(tokens[0].1);
                    prev.status = "below";
                }
                previous_single = false;
                continue;
            }
            previous_single = tokens.len() == 1 && tokens[0].0 == Role::Label;
            let mut it = tokens.into_iter().peekable();
            while let Some((kind, rect)) = it.next() {
                match kind {
                    Role::Label => {
                        if it.peek().is_some_and(|(r, b)| {
                            *r == Role::Mask
                                || (*r == Role::Entry && b[0] <= rect[0] + rect[2] + pitch * 3)
                        }) {
                            if let Some((r, b)) = it.next() {
                                self.push(
                                    id,
                                    row,
                                    if r == Role::Mask {
                                        "obscured"
                                    } else {
                                        "inline"
                                    },
                                    Some(rect),
                                    Some(b),
                                );
                            }
                        } else {
                            self.push(id, row, "label_only", Some(rect), None);
                        }
                    }
                    Role::Entry => self.push(id, row, "value_only", None, Some(rect)),
                    Role::Mask => self.push(id, row, "obscured", None, Some(rect)),
                }
                if self.truncated {
                    return;
                }
            }
        }
    }
}

/// Propose fields from ruled regions without reading their text.
///
/// Use a report from [`super::detect`] and its original row-major grayscale
/// and RGB buffers. Invalid dimensions, buffer lengths, region count or bounds
/// yield no proposals.
pub fn propose(report: &Report, gray: &[u8], rgb: &[u8]) -> Forms {
    let mut out = Forms::empty(report);
    if !report.valid_for(gray) || rgb.len() != 3 * gray.len() {
        return out;
    }
    let page = Page {
        width: report.width,
        gray,
        rgb,
    };
    for (i, r) in report.regions.iter().enumerate() {
        if out.truncated {
            break;
        }
        if r.kind == "ruled" {
            out.panel(&page, i + 1, r.bounds);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn masks_need_an_interior_span() {
        for (paper, block) in [(246, 0), (240, 255)] {
            let mut pixels = vec![paper; 400 * 50];
            for y in 10..40 {
                pixels[y * 400 + 120..y * 400 + 300].fill(block);
            }
            let page = Page {
                width: 400,
                gray: &pixels,
                rgb: &[],
            };
            assert_eq!(page.mask(0, 400, 0, 50), Some([120, 0, 180, 50]));
            assert!(page.mask(130, 400, 0, 50).is_none());
        }
    }

    #[test]
    fn gaps_do_not_invent_rules_and_overflow_stops() {
        let mut gray = vec![250; 400 * 300];
        for y in [35, 85, 185, 235] {
            gray[y * 400..y * 400 + 400].fill(180);
        }
        let page = Page {
            width: 400,
            gray: &gray,
            rgb: &[],
        };
        assert_eq!(page.rules([0, 0, 400, 300]), [35, 85, 185, 235]);
        let mut out = Forms {
            version: 1,
            width: 400,
            height: 300,
            review_required: true,
            truncated: false,
            fields: vec![],
        };
        for row in 1..=MAX + 1 {
            out.push(1, row, "label_only", Some([0, row, 10, 1]), None);
        }
        assert!(out.truncated);
        assert_eq!(out.fields.len(), MAX);
    }
}
