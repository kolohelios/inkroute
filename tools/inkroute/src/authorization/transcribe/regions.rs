use super::{Abort, Box4, Crop, Item, Page};
use crate::{
    dense_grid,
    layout::Status,
    structure::{self, mixed},
};
use serde_json::{json, Value};
use std::collections::BTreeMap;

pub(super) fn overlaps([x, y, w, h]: Box4, [u, v, a, b]: Box4) -> bool {
    x < u + a && u < x + w && y < v + b && v < y + h
}

pub(super) fn add(items: &mut Vec<Item>, role: &'static str, source: usize, bounds: Box4) -> usize {
    let id = items.len() + 1;
    items.push(Item {
        id,
        role,
        source,
        bounds,
        context_ids: vec![],
        status: "unexamined",
        limit_reason: None,
        route: "vision",
        compare: false,
        cursive: false,
        mixed_line: false,
        attempts: vec![],
        recovery: None,
        revcity_word_differences: None,
        sensitivity: vec![],
    });
    id
}

fn classify(page: &Page, [x, y, w, h]: Box4) -> Result<crate::script::Classification, Abort> {
    let width = page.width as usize;
    let pixels: Vec<_> = (y..y + h)
        .flat_map(|r| {
            page.pixels[r * width + x..r * width + x + w]
                .iter()
                .copied()
        })
        .collect();
    Ok(Crop::new(w as u32, h as u32, &pixels)
        .map_err(|_| Abort::InvalidCrop)?
        .classify_script())
}

pub(super) fn analyze(page: &mut Page, rgb: &[u8]) -> Result<(Vec<Item>, Value), Abort> {
    let (width, height) = (page.width as usize, page.height as usize);
    let grid = dense_grid::detect(page);
    let mut items = Vec::new();
    let mut report = json!({"version":1,"policy":"local-page-v10","width":width,"height":height,
        "layout":"mixed","truncated":false,"review_required":true,"cloud_allowed":false,
        "calibrated":false,"links":[],"coordinates":"source_xywh_half_open"});
    // A dense grid is an alternative segmentation, not hundreds of independent
    // labels. Keep both kinds of window, including rows beyond the job limit.
    if grid.rows.len() >= 10 {
        for (i, b) in grid_bands(&grid).into_iter().enumerate() {
            add(&mut items, "band", i + 1, b);
        }
        let band_count = items.len();
        for (i, b) in grid.writing.iter().enumerate() {
            if b[2] > 0 && b[3] > 0 {
                let bounds = b.map(|v| v as usize);
                let id = add(&mut items, "row", i + 1, bounds);
                // Broad readings are context even when the row has no attempt.
                // Do not attribute their text to a particular row or cell.
                items[id - 1].context_ids = items[..band_count]
                    .iter()
                    .filter(|band| overlaps(band.bounds, bounds))
                    .map(|band| band.id)
                    .collect();
            }
        }
        report["layout"] = json!("dense_grid");
        report["grid"] = json!(grid);
        return Ok((items, report));
    }
    let regions = structure::with_outlines(page, rgb);
    let plan = mixed::plan(&regions, &page.pixels, rgb);
    report["truncated"] = json!(regions.truncated || plan.forms.truncated);
    report["regions"] = json!(regions.regions);
    report["diagram"] = json!(plan.diagram);
    report["forms"] = json!(plan.forms);
    let crop = Crop::new(page.width, page.height, &page.pixels).map_err(|_| Abort::InvalidCrop)?;
    let print = crop.segment_print_page().map_err(|_| Abort::InvalidCrop)?;
    let clean = print.review.status == Status::Scanned
        && !print.review.lines().is_empty()
        && print.review.lines().len() <= 32;
    report["print"] = json!({"status":print.review.status,"gutter":print.gutter,"grid":print.grid,
        "cells":print.review.cells,"faint":print.faint,"manual":print.review.manual()});
    let use_lines = clean
        && plan.diagram.nodes.is_empty()
        && (plan.forms.fields.is_empty() || print.grid.is_some())
        && !plan.targets.iter().any(|t| t.role == "mask");
    // Keep the transcription independent of tight crops. Split broad contexts at
    // table rows or a full-page gutter so Vision cannot interleave their text.
    let bands = plan.bands;
    let mut ordered = vec![];
    if use_lines {
        if let Some(grid) = &print.grid {
            let mut top = 0;
            for bottom in grid
                .horizontal
                .iter()
                .map(|r| r[0] as usize)
                .chain([height])
            {
                if bottom > top {
                    ordered.push([0, top, width, bottom - top]);
                }
                top = bottom;
            }
        } else if let Some([a, b]) = print.gutter {
            let mid = ((a + b) / 2) as usize;
            for (x, w) in [(0, mid), (mid, width - mid)] {
                for &[_, y, _, h] in &bands {
                    ordered.push([x, y, w, h]);
                }
            }
        }
    }
    if ordered.is_empty() || ordered.len() > 25 {
        ordered = bands;
    }
    for (i, b) in ordered.into_iter().enumerate() {
        add(&mut items, "band", i + 1, b);
    }
    if use_lines {
        report["layout"] = json!(if print.grid.is_some() {
            "cells"
        } else {
            "lines"
        });
        let mut lines = Vec::new();
        let mut groups = Vec::new();
        for (i, line) in print.review.lines().iter().enumerate() {
            let bounds = line.bounds.map(|n| n as usize);
            let [_, _, w, h] = bounds;
            let class = classify(page, bounds)?;
            let id = add(&mut items, "text", i + 1, bounds);
            items[id - 1].compare =
                !matches!(class.kind, crate::script::Kind::Print) && w >= h && w <= 16 * h;
            items[id - 1].cursive = print.grid.is_none()
                && items[id - 1].compare
                && matches!(class.kind, crate::script::Kind::CursiveLine);
            groups.push(crate::paragraphs::DraftLine {
                pixel_bounds: line.bounds,
                column: if print
                    .gutter
                    .is_some_and(|[_, right]| line.bounds[0] >= right)
                {
                    2
                } else {
                    1
                },
                cell: None,
                text: None,
            });
            lines.push(json!({"id":format!("line-{}",i+1),"item_id":id,"cell_index":line.cell,"classification":class}));
        }
        if print.grid.is_none() {
            report["print"]["context"] = crate::report::print_context(&groups, print.gutter);
        }
        report["print"]["lines"] = json!(lines);
        return Ok((items, report));
    }
    let mut nodes = BTreeMap::new();
    let mut labels = BTreeMap::new();
    let mut headings = BTreeMap::new();
    for t in &plan.targets {
        if t.role == "text" && t.route == "skip" {
            continue;
        }
        let id = add(&mut items, t.role, t.source, t.bounds);
        let item = &mut items[id - 1];
        item.route = t.route;
        item.compare = t.route == "compare_line";
        item.mixed_line = t.role == "text" && item.compare;
        match t.role {
            "node" => {
                nodes.insert(t.source, id);
                if t.route == "skip" {
                    item.status = "no_mark";
                }
            }
            "label" | "value" | "mask" => {
                let field = &plan.forms.fields[t.source - 1];
                if let Some(&heading) = headings.get(&field.panel) {
                    item.context_ids.push(heading);
                }
                if t.role == "label" {
                    labels.insert(t.source, id);
                    if field.status == "label_only" {
                        headings.insert(field.panel, id);
                    }
                } else if let Some(&label) = labels.get(&t.source) {
                    item.context_ids.push(label);
                }
                if t.role == "mask" {
                    item.status = "withheld";
                    // Whiten on the shared working raster, including overlapping
                    // bands. The offline source view retains the authorized PNG.
                    let [x, y, w, h] = t.bounds;
                    for r in y..y + h {
                        page.pixels[r * width + x..r * width + x + w].fill(255);
                    }
                }
            }
            _ => {}
        }
    }
    for &(source, bounds) in &plan.bodies {
        let id = add(&mut items, "body", source, bounds);
        items[id - 1].context_ids.push(nodes[&source]);
    }
    let links: Vec<_> = plan
        .diagram
        .links
        .iter()
        .map(|link| {
            json!({
                "upper":nodes[&link.upper], "lower":nodes[&link.lower],
                "path":link.path,"continuation":link.continuation
            })
        })
        .collect();
    report["links"] = Value::Array(links);
    if report["truncated"] == false {
        let fields = &plan.forms.fields;
        let fragments = fields.is_empty() && print.gutter.is_none() && fragmented(&items, width);
        let possible_labels = fields.iter().filter(|f| f.status == "label_only").count() >= 4
            && fields.iter().all(|f| {
                f.status == "label_only"
                    || (f.status == "inline" && f.value.is_some_and(|v| v[2] * 20 <= width))
            });
        let (node, windows, policy, interior, faint) = if nodes.len() == 1 && fields.is_empty() {
            let id = *nodes.values().next().ok_or(Abort::InvalidReport)?;
            (
                Some(id),
                super::paper::lines(page, items[id - 1].bounds),
                "paper-projection-v1",
                None,
                false,
            )
        } else if nodes.len() <= 1 && print.grid.is_none() && (fragments || possible_labels) {
            let super::paper::Projection {
                mut windows,
                interior,
                faint,
            } = super::paper::manuscript(page);
            windows.retain(|&b| {
                !items
                    .iter()
                    .any(|i| i.role == "text" && redundant(i.bounds, b))
            });
            let policy = if fragments {
                "manuscript-fragments-v1"
            } else {
                "manuscript-column-v1"
            };
            (None, windows, policy, interior, faint)
        } else {
            return Ok((items, report));
        };
        let mut evidence = vec![];
        let mut pairs = 0;
        let original_count = items.len();
        for (index, b) in windows.into_iter().enumerate() {
            let [_, _, w, h] = b;
            let class = classify(page, b)?;
            let id = add(&mut items, "writing", index + 1, b);
            let context = match node {
                Some(id) => vec![id],
                None => items[..original_count]
                    .iter()
                    .filter(|i| {
                        matches!(i.role, "label" | "value" | "band") && overlaps(i.bounds, b)
                    })
                    .map(|i| i.id)
                    .collect(),
            };
            let item = &mut items[id - 1];
            item.context_ids = context;
            item.cursive =
                matches!(class.kind, crate::script::Kind::CursiveLine) && w >= h && w <= 16 * h;
            // Guarded startup per line is expensive. Sample at most three
            // new pairs, leaving room for the other readers and the deadline.
            // Do not add per-line RevCity startups on an already mixed form.
            item.compare = node.is_some() && pairs < 3 && item.cursive;
            pairs += usize::from(item.compare);
            evidence.push(json!({"item_id":id,"classification":class}));
        }
        if !evidence.is_empty() {
            report["paper_lines"] = json!({"policy":policy,"node_item_id":node,"lines":evidence});
            if faint {
                report["paper_lines"]["contrast"] = json!("faint-strokes-v1");
            }
            if let Some(bounds) = interior {
                report["paper_lines"]["interior"] =
                    json!({"policy":"opposing-margins-v1","bounds":bounds});
            }
        }
    }
    Ok((items, report))
}

// When neither the print nor mixed route found a broad line, the short
// pieces alone may substantially understate what is visible on the sheet.
fn fragmented(items: &[Item], width: usize) -> bool {
    let mut fragments = 0;
    for item in items {
        match item.role {
            "band" => (),
            "text" if item.bounds[2] * 3 < width => fragments += 1,
            _ => return false,
        }
    }
    fragments >= 4
}

// Do not spend a second slot on almost the same primary text frame.
fn redundant([x, y, w, h]: Box4, [u, v, a, b]: Box4) -> bool {
    let intersection =
        (x + w).min(u + a).saturating_sub(x.max(u)) * (y + h).min(v + b).saturating_sub(y.max(v));
    intersection * 10 >= (w * h + a * b - intersection) * 7
}

// Broad prose bands can exceed the reader's observation limit on tables.
// Partition at mid-width rule positions, including the header and footer.
// Leave at least eight slots in the first batch for separate writing windows.
fn grid_bands(grid: &dense_grid::Grid) -> Vec<Box4> {
    let height = grid.height as usize;
    let rule =
        |i: usize| (grid.horizontal[i] + grid.drift / 2).clamp(0, grid.height as i32) as usize;
    let rows = grid.rows.len();
    let top = rule(0);
    let header = top.div_ceil(100).clamp(1, 3);
    let mut cuts: Vec<_> = (0..=header).map(|i| i * top / header).collect();
    let groups = rows.div_ceil(2).min(20);
    cuts.extend((1..=groups).map(|i| rule(i * rows / groups)));
    cuts.push(height);
    cuts.windows(2)
        .filter(|p| p[0] < p[1])
        .map(|p| [0, p[0], grid.width as usize, p[1] - p[0]])
        .collect()
}

// Hints only: a miss is never permission to export or a claim of redaction.
pub(super) fn annotate(items: &mut [Item]) {
    for i in 0..items.len() {
        let mut hints = vec![];
        for &id in items[i]
            .context_ids
            .iter()
            .chain(std::iter::once(&items[i].id))
        {
            let text = items[id - 1]
                .text()
                .unwrap_or_default()
                .to_ascii_lowercase();
            for (tag, keywords) in [
                (
                    "identifier",
                    &["social security", "ssn", "identity number"][..],
                ),
                (
                    "health",
                    &[
                        "health",
                        "blood",
                        "allerg",
                        "pregnan",
                        "medical",
                        "physician",
                    ][..],
                ),
            ] {
                if keywords.iter().any(|k| text.contains(k)) && !hints.contains(&tag) {
                    hints.push(tag);
                }
            }
        }
        items[i].sensitivity = hints;
    }
}
