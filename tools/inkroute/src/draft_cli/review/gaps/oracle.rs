#[test]
fn cloud_gaps_match_all_monotonic_pairings() {
    use serde_json::json;

    let indices = |mask: u32| (1..=3).filter(move |&n| mask & (1 << (n - 1)) != 0);
    for local in 0u32..8 {
        for cloud in 0u32..8 {
            if local.count_ones() != cloud.count_ones() {
                continue;
            }
            let pairs: Vec<_> = indices(local).zip(indices(cloud)).collect();
            let lines: Vec<_> = (1..=3)
                .map(|l| match pairs.iter().find(|&&(p, _)| p == l) {
                    Some(&(_, c)) => {
                        json!({"local_line": l, "cloud_line": c, "status": "different"})
                    }
                    None => json!({"local_line": l, "cloud_line": null, "status": "unplaced"}),
                })
                .collect();
            let unplaced: Vec<_> = indices(cloud ^ 7).collect();
            let report = json!({
                "items": [{"id": 1, "role": "band", "status": "candidate",
                           "attempts": [{"text": "L1\nL2\nL3"}]}],
                "cloud": {"status": "candidate", "mode": "simulation", "text": "C1\nC2\nC3",
                          "alignment": {"policy": "band-lines-v2", "status": "ready",
                                        "spelling": "checked", "bands": [{"item_id": 1, "lines": lines}],
                                        "unplaced_cloud_lines": unplaced}}
            });
            let html = super::super::render(&[], &report, "draft");
            let mut parts = html.split("id=\"cloud-gap-");
            let mut before = parts.next().unwrap();
            let (mut prev_l, mut prev_c, mut gap) = (0, 0, 0);
            for (l, c) in pairs.into_iter().chain([(4, 4)]) {
                let locals = prev_l + 1..l;
                let clouds = prev_c + 1..c;
                (prev_l, prev_c) = (l, c);
                if locals.is_empty() && clouds.is_empty() {
                    continue;
                }
                gap += 1;
                let context = format!("local={local:03b}, cloud={cloud:03b}, gap={gap}");
                assert!(
                    before
                        .rsplit_once('<')
                        .is_some_and(|(_, tag)| tag.starts_with("article ")),
                    "{context}"
                );
                let part = parts.next().unwrap_or_else(|| panic!("missing {context}"));
                assert!(part.starts_with(&format!("{gap}\"")), "wrong id: {context}");
                let (body, rest) = part.split_once("</article>").expect("unclosed gap article");
                before = rest;
                for n in 1..=3 {
                    assert_eq!(
                        body.matches(&format!("data-local=\"1:{n}\"")).count(),
                        usize::from(locals.contains(&n)),
                        "{context}, local line {n}"
                    );
                    assert_eq!(
                        body.matches(&format!("data-cloud=\"{n}\"")).count(),
                        usize::from(clouds.contains(&n)),
                        "{context}, cloud line {n}"
                    );
                }
            }
            assert!(
                parts.next().is_none(),
                "extra gap: local={local:03b}, cloud={cloud:03b}"
            );
        }
    }
}
