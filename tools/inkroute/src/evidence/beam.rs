use std::cmp::Ordering;
use std::collections::HashMap;

use super::Frame;
use crate::Failure;

#[derive(Clone, Copy, Default)]
struct Mass {
    blank: f64,
    nonblank: f64,
}

impl Mass {
    fn total(self) -> f64 {
        self.blank + self.nonblank
    }
}

struct Candidate<'a> {
    head: &'a str,
    tail: Option<char>,
    mass: Mass,
}

impl Candidate<'_> {
    fn lexical_cmp(&self, other: &Self) -> Ordering {
        let a = self.head.as_bytes();
        let b = other.head.as_bytes();
        let common = a.len().min(b.len());
        a[..common].cmp(&b[..common]).then_with(|| {
            // Once the shared bytes match, `common` ends at a char boundary
            // in both heads: it is the end of at least one valid UTF-8 string.
            match a.len().cmp(&b.len()) {
                Ordering::Equal => self.tail.cmp(&other.tail),
                Ordering::Less => cmp_tail(self.tail, &other.head[common..], other.tail),
                Ordering::Greater => {
                    cmp_tail(other.tail, &self.head[common..], self.tail).reverse()
                }
            }
        })
    }
}

// Compare a lone optional character with a nonempty head and optional tail.
fn cmp_tail(tail: Option<char>, rest: &str, other_tail: Option<char>) -> Ordering {
    let mut chars = rest.chars();
    tail.cmp(&chars.next()).then_with(|| {
        if chars.as_str().is_empty() && other_tail.is_none() {
            Ordering::Equal
        } else {
            Ordering::Less
        }
    })
}

/// Keep at most `width` collapsed prefixes per frame, without rescaling their mass.
pub(super) fn search(
    frames: &[Frame],
    width: usize,
    check: &impl Fn() -> Result<(), Failure>,
) -> Result<Vec<(String, f64)>, Failure> {
    let mut beam = Vec::new();
    if width != 0 {
        beam.push((
            String::new(),
            Mass {
                blank: 1.0,
                nonblank: 0.0,
            },
        ));
    }

    for frame in frames {
        check()?;
        let blank = frame[0].1;
        let labels = &frame[1..];
        let stride = labels.len();
        let mut next = Vec::with_capacity(beam.len() * (stride + 1));
        let mut index = HashMap::with_capacity(beam.len());
        for (i, (text, mass)) in beam.iter().enumerate() {
            index.insert(text.as_str(), i);
            next.push(Candidate {
                head: text,
                tail: None,
                mass: Mass {
                    blank: if blank > 0.0 {
                        mass.total() * blank
                    } else {
                        0.0
                    },
                    nonblank: 0.0,
                },
            });
        }

        // An extension is unique to its (parent, label). It can only collide
        // with the unchanged copy of a prefix already in the beam.
        let mut existing = vec![usize::MAX; beam.len() * stride];
        for (i, (text, _)) in beam.iter().enumerate() {
            let Some((end, last)) = text.char_indices().next_back() else {
                continue;
            };
            let Some(&parent) = index.get(&text[..end]) else {
                continue;
            };
            if let Some(slot) = labels.iter().position(|&(label, _)| label == last) {
                existing[parent * stride + slot] = i;
            }
        }
        drop(index);

        for (i, (text, mass)) in beam.iter().enumerate() {
            let last = text.chars().next_back();
            let total = mass.total();
            for (slot, &(label, score)) in labels.iter().enumerate() {
                if score == 0.0 {
                    continue;
                }
                let source = if Some(label) == last {
                    // Without an intervening blank, a repeat stays in place.
                    next[i].mass.nonblank += mass.nonblank * score;
                    mass.blank
                } else {
                    total
                };
                let extension = source * score;
                if extension == 0.0 {
                    continue;
                }
                let target = existing[i * stride + slot];
                if target != usize::MAX {
                    next[target].mass.nonblank += extension;
                } else {
                    next.push(Candidate {
                        head: text,
                        tail: Some(label),
                        mass: Mass {
                            blank: 0.0,
                            nonblank: extension,
                        },
                    });
                }
            }
        }

        next.retain(|candidate| candidate.mass.total() > 0.0);
        let rank = |a: &Candidate<'_>, b: &Candidate<'_>| {
            b.mass
                .total()
                .total_cmp(&a.mass.total())
                .then_with(|| a.lexical_cmp(b))
        };
        if next.len() > width {
            next.select_nth_unstable_by(width, rank);
            next.truncate(width);
        }
        next.sort_unstable_by(rank);
        // Materialize only survivors, not all possible extensions.
        beam = next
            .into_iter()
            .map(|candidate| {
                let mut text = String::with_capacity(
                    candidate.head.len() + candidate.tail.map_or(0, char::len_utf8),
                );
                text.push_str(candidate.head);
                if let Some(label) = candidate.tail {
                    text.push(label);
                }
                (text, candidate.mass)
            })
            .collect();
    }

    Ok(beam
        .into_iter()
        .map(|(text, mass)| (text, mass.total()))
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::cell::Cell;

    fn brute_force(frames: &[Frame]) -> Vec<(String, f64)> {
        let mut paths = vec![(String::new(), '\0', 1.0)];
        for frame in frames {
            let mut next = Vec::new();
            for (text, previous, mass) in paths {
                for &(label, score) in frame {
                    let mut text = text.clone();
                    if label != '\0' && label != previous {
                        text.push(label);
                    }
                    next.push((text, label, mass * score));
                }
            }
            paths = next;
        }
        let mut totals = HashMap::new();
        for (text, _, mass) in paths {
            *totals.entry(text).or_insert(0.0) += mass;
        }
        let mut totals: Vec<(String, f64)> = totals.into_iter().collect();
        totals.retain(|(_, mass)| *mass > 0.0);
        totals.sort_by(|a, b| b.1.total_cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
        totals
    }

    #[test]
    fn matches_brute_force_without_pruning() {
        let frames = [
            vec![('\0', 0.5), ('a', 0.75), ('b', 0.25)],
            vec![('\0', 0.25), ('b', 0.5), ('a', 0.25)],
            vec![('\0', 0.5), ('a', 0.5), ('b', 0.0)],
            vec![('\0', 0.25), ('b', 0.25), ('a', 0.25)],
        ];
        assert_eq!(
            search(&frames, 512, &|| Ok(())).unwrap(),
            brute_force(&frames)
        );
    }

    #[test]
    fn repeats_require_a_blank_to_extend() {
        let a = vec![('\0', 0.0), ('a', 1.0)];
        let blank = vec![('\0', 1.0), ('a', 0.0)];
        let frames = [a.clone(), a.clone(), blank, a];
        assert_eq!(
            search(&frames[..2], 1, &|| Ok(())).unwrap(),
            [("a".to_owned(), 1.0)]
        );
        assert_eq!(
            search(&frames, 1, &|| Ok(())).unwrap(),
            [("aa".to_owned(), 1.0)]
        );
    }

    #[test]
    fn breaks_ties_lexically_and_prunes_each_frame() {
        let frames = [
            vec![('\0', 1.0), ('Ω', 1.0), ('é', 1.0)],
            vec![('\0', 0.0), ('Ω', 1.0), ('é', 1.0)],
        ];
        assert_eq!(
            search(&frames[..1], 2, &|| Ok(())).unwrap(),
            [(String::new(), 1.0), ("é".to_owned(), 1.0)]
        );
        assert_eq!(
            search(&frames, 2, &|| Ok(())).unwrap(),
            [("é".to_owned(), 2.0), ("éΩ".to_owned(), 1.0)]
        );
    }

    #[test]
    fn checks_cancellation_before_each_frame() {
        let frames = [vec![('\0', 1.0)], vec![('\0', 1.0)], vec![('\0', 1.0)]];
        let calls = Cell::new(0);
        let result = search(&frames, 512, &|| {
            calls.set(calls.get() + 1);
            if calls.get() == 2 {
                Err(Failure::Cancelled)
            } else {
                Ok(())
            }
        });
        assert_eq!(result, Err(Failure::Cancelled));
        assert_eq!(calls.get(), 2);
    }
}
