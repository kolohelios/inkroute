//! Chains of overlapping horizontal ridges. Form/table is deliberately unresolved.
use super::Report;
#[derive(Clone, Copy)]
struct Chain {
    left: usize,
    right: usize,
    top: usize,
    last: usize,
    count: usize,
}
impl Chain {
    fn finish(self, out: &mut Report) {
        if self.count >= 4 {
            out.push(
                "ruled",
                [
                    self.left,
                    self.top - 5,
                    self.right - self.left,
                    self.last + 6 - (self.top - 5),
                ],
            );
        }
    }
}

pub(super) fn find(out: &mut Report, pixels: &[u8]) {
    let (w, h) = (out.width, out.height);
    let mut active: Vec<Chain> = Vec::new();
    for y in (7..h.saturating_sub(7)).step_by(3) {
        active.retain(|c| {
            if y - c.last > 160 {
                c.finish(out);
                false
            } else {
                true
            }
        });
        let mut start = None;
        let mut hits = 0;
        let mut end = 0;
        for x in (0..w).step_by(4).chain([w]) {
            if x < w {
                let middle = (y - 3..=y + 3)
                    .map(|j| pixels[j * w + x])
                    .min()
                    .unwrap_or(255);
                let above = pixels[(y - 7) * w + x];
                let below = pixels[(y + 7) * w + x];
                if above.abs_diff(below) < 45 && middle.saturating_add(14) < above.min(below) {
                    start.get_or_insert(x);
                    hits += 1;
                    end = x + 1;
                    continue;
                }
                if x < end + 32 {
                    continue;
                }
            }
            let Some(left) = start.take() else {
                continue;
            };
            let span = end - left;
            let n = std::mem::take(&mut hits);
            if span < (w / 6).max(80) || n * 4 * 10 < span * 7 {
                continue;
            }
            if let Some(c) = active.iter_mut().find(|c| {
                let overlap = end.min(c.right).saturating_sub(left.max(c.left));
                overlap * 3 >= 2 * span.min(c.right - c.left)
            }) {
                if y - c.last > 9 {
                    c.count += 1;
                    c.last = y;
                }
                c.left = c.left.min(left);
                c.right = c.right.max(end);
            } else {
                active.push(Chain {
                    left,
                    right: end,
                    top: y,
                    last: y,
                    count: 1,
                });
            }
        }
    }
    for c in active {
        c.finish(out);
    }
}
