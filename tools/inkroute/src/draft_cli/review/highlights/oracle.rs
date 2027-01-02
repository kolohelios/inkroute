use super::anchors;

#[test]
fn anchors_match_exhaustive_alignments() {
    let words: Vec<Vec<&str>> = (0..=4)
        .flat_map(|len| {
            (0..(1 << len)).map(move |bits| (0..len).map(|i| ["a", "b"][(bits >> i) & 1]).collect())
        })
        .collect();

    for left in &words {
        for right in &words {
            let mut longest = 0;
            let mut common = Vec::new();
            // Each alignment chooses two index subsets and pairs them in order.
            for lm in 0..(1usize << left.len()) {
                let len = lm.count_ones();
                for rm in 0..(1usize << right.len()) {
                    if rm.count_ones() != len {
                        continue;
                    }
                    let pairs: Vec<_> = (0..left.len())
                        .filter(|&i| lm & (1 << i) != 0)
                        .zip((0..right.len()).filter(|&j| rm & (1 << j) != 0))
                        .collect();
                    if !pairs.iter().all(|&(i, j)| left[i] == right[j]) {
                        continue;
                    }
                    if len > longest {
                        longest = len;
                        common = pairs;
                    } else if len == longest {
                        common.retain(|pair| pairs.contains(pair));
                    }
                }
            }
            assert_eq!(
                anchors(left, right),
                common,
                "left={left:?}, right={right:?}"
            );
        }
    }
}
