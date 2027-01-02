//! Reading-order intervals for review, never additional line assignments.
use super::{excerpt, plain, status, status_index, text, CloudAlignment, Item, NumberedLine};
use std::fmt::Write as _;

#[cfg(test)]
mod oracle;
#[cfg(test)]
mod tests;

#[derive(Clone, Copy)]
struct Boundary<'a> {
    band: u32,
    local: u32,
    cloud: NumberedLine<'a>,
    spelling: bool,
}

struct Local<'a> {
    band: u32,
    bounds: bool,
    status: usize,
    line: Option<NumberedLine<'a>>,
}

#[derive(Default)]
pub(super) struct Gap<'a> {
    before: Option<Boundary<'a>>,
    after: Option<Boundary<'a>>,
    local: Vec<Local<'a>>,
    cloud: Vec<NumberedLine<'a>>,
}

impl Gap<'_> {
    fn empty(&self) -> bool {
        self.local.is_empty() && self.cloud.is_empty()
    }

    fn has_numbers(&self) -> bool {
        self.local
            .iter()
            .filter_map(|entry| entry.line)
            .chain(self.cloud.iter().copied())
            .any(|(_, reading)| reading.contains(char::is_numeric))
    }
}

pub(super) fn collect<'a>(alignment: &CloudAlignment<'a>, items: &[Item<'a>]) -> Vec<Gap<'a>> {
    let mut gaps = Vec::new();
    let mut pending = Gap::default();
    let mut cloud = alignment.unplaced.iter().copied().peekable();
    // Reports are in draft order. Neither the status-sorted cards nor the
    // alignment's hash map preserve the order of omitted and readable bands.
    for item in items
        .iter()
        .filter(|item| plain(&item.value["role"]) == "band")
    {
        let local = |line| Local {
            band: item.id,
            bounds: item.bounds.is_some(),
            status: item.status,
            line,
        };
        let Some(lines) = alignment.bands.get(&item.id) else {
            if item.status != status_index("candidate") {
                pending.local.push(local(None));
            }
            continue;
        };
        for row in lines {
            let Some(pair) = row.cloud else {
                pending.local.push(local(Some(row.local)));
                continue;
            };
            if pending
                .before
                .is_some_and(|previous| previous.cloud.0 >= pair.0)
            {
                return Vec::new();
            }
            while let Some(line) = cloud.next_if(|line| line.0 < pair.0) {
                pending.cloud.push(line);
            }
            let boundary = Boundary {
                band: item.id,
                local: row.local.0,
                cloud: pair,
                spelling: row.spelling,
            };
            if !pending.empty() {
                pending.after = Some(boundary);
                gaps.push(pending);
            }
            pending = Gap {
                before: Some(boundary),
                ..Gap::default()
            };
        }
    }
    pending.cloud.extend(cloud);
    if !pending.empty() {
        gaps.push(pending);
    }
    gaps
}

pub(super) fn summary(out: &mut String, groups: &[Gap<'_>]) {
    if groups.is_empty() {
        return;
    }
    let _ = write!(
        out,
        "<p><a href=\"#cloud-gap-1\">Review unpaired passages ({})</a></p>",
        groups.len()
    );
    let omitted = groups
        .iter()
        .flat_map(|group| &group.local)
        .filter(|entry| entry.line.is_none())
        .count();
    if omitted != 0 {
        let _ = write!(
            out,
            "<p>Local bands omitted from the draft: {omitted} (not counted as lines).</p>"
        );
    }
    let mut numbers = groups
        .iter()
        .enumerate()
        .filter(|(_, gap)| gap.has_numbers())
        .peekable();
    if numbers.peek().is_some() {
        out.push_str("<p class=\"recovery-links\">Unpaired passages containing numbers:");
        for (i, _) in numbers {
            let n = i + 1;
            let _ = write!(out, " <a href=\"#cloud-gap-{n}\">Passage {n}</a>");
        }
        out.push_str("</p>");
    }
}

fn boundary(out: &mut String, name: &str, pair: Boundary<'_>) {
    let Boundary {
        band,
        local,
        cloud: (n, reading),
        spelling,
    } = pair;
    let _ = write!(out, "<p class=\"muted\">{name} pair: <a href=\"#band-{band}-line-{local}\">Band {band}, line {local} / cloud {n}</a>");
    if spelling {
        out.push_str(" · weaker spelling suggestion");
    }
    out.push_str(" · Cloud: <bdi>");
    text(out, reading);
    out.push_str("</bdi></p>");
}

pub(super) fn render(out: &mut String, alignment: &CloudAlignment<'_>) {
    let count = alignment.gaps.len();
    if count == 0 {
        return;
    }
    out.push_str("<section><h2>Unpaired passages</h2><ol class=\"cards\" role=\"list\">");
    for (i, gap) in alignment.gaps.iter().enumerate() {
        let n = i + 1;
        let mode = if alignment.simulated {
            " · Simulation (not sent)"
        } else {
            ""
        };
        let _ = write!(out, "<li><article class=\"item gap\" id=\"cloud-gap-{n}\" tabindex=\"-1\"><h3>Passage {n} of {count}{mode}</h3><p class=\"recovery-links\">");
        if n > 1 {
            let _ = write!(out, "<a href=\"#cloud-gap-{}\">Previous passage</a>", n - 1);
        }
        if n < count {
            let _ = write!(out, "<a href=\"#cloud-gap-{}\">Next passage</a>", n + 1);
        }
        out.push_str("<a href=\"#cloud\">Cloud summary</a></p><p>Reading order only. These lines are not paired.</p>");
        match gap.before {
            Some(pair) => boundary(out, "Previous", pair),
            None if gap.after.is_some() => {
                out.push_str("<p class=\"muted\">Before the first proposed pair</p>")
            }
            None => out.push_str("<p>No neighboring pairs on this page.</p>"),
        }
        out.push_str("<h4>Local</h4>");
        if gap.local.is_empty() {
            out.push_str("<p class=\"muted\">No unplaced local lines here.</p>");
        }
        for entry in &gap.local {
            let band = entry.band;
            if let Some((line, reading)) = entry.line {
                let _ = write!(out, "<p data-local=\"{band}:{line}\"><a href=\"#band-{band}-line-{line}\">Band {band}, line {line}</a>");
                if entry.bounds {
                    let _ = write!(out, " · <a href=\"#box-{band}\">Locate band</a>");
                }
                out.push_str("</p>");
                excerpt(out, reading);
            } else {
                let _ = write!(out, "<p data-omitted=\"{band}\"><a href=\"#item-{band}\">Band {band}</a> omitted from draft · ");
                status(out, entry.status);
                if entry.bounds {
                    let _ = write!(out, " · <a href=\"#box-{band}\">Locate band</a>");
                }
                out.push_str("</p>");
            }
        }
        out.push_str("<h4>Cloud</h4>");
        if gap.cloud.is_empty() {
            out.push_str("<p class=\"muted\">No unplaced cloud lines here.</p>");
        }
        for &(line, reading) in &gap.cloud {
            let _ = write!(out, "<p data-cloud=\"{line}\">Cloud line {line}</p>");
            excerpt(out, reading);
        }
        if let Some(pair) = gap.after {
            boundary(out, "Next", pair);
        } else if gap.before.is_some() {
            out.push_str("<p class=\"muted\">After the last proposed pair</p>");
        }
        out.push_str("</article></li>");
    }
    out.push_str("</ol></section>");
}
