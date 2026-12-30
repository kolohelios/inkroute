const WORD_BITS: usize = u64::BITS as usize;

pub(super) struct Rows {
    width: usize,
    stride: usize,
    words: Vec<u64>,
    area: usize,
}

impl Rows {
    pub(super) fn new(width: usize, pixels: &[u8], threshold: i32) -> Self {
        let height = pixels.len() / width;
        // Bit zero is the rightmost pixel, as in the Python integers. A zero
        // word after every row makes unaligned reads safe at the right end of
        // the word slice, without borrowing bits from the next row.
        let stride = width.div_ceil(WORD_BITS) + 1;
        let mut words = Vec::with_capacity(height * stride);
        let mut area = 0;
        let mut first = height;
        let mut end = 0;
        for (y, row) in pixels.chunks_exact(width).enumerate() {
            let mut row_area = 0;
            for chunk in row.rchunks(WORD_BITS) {
                let word = chunk.iter().fold(0_u64, |word, &pixel| {
                    (word << 1) | u64::from(i32::from(pixel) <= threshold)
                });
                row_area += word.count_ones() as usize;
                words.push(word);
            }
            words.push(0);
            if row_area != 0 {
                area += row_area;
                first = first.min(y);
                end = y + 1;
            }
        }
        if area == 0 {
            words.clear();
        } else {
            if first != 0 {
                words.copy_within(first * stride..end * stride, 0);
            }
            words.truncate((end - first) * stride);
        }
        Self {
            width,
            stride,
            words,
            area,
        }
    }

    pub(super) fn height(&self) -> usize {
        self.words.len() / self.stride
    }

    pub(super) fn area(&self) -> usize {
        self.area
    }

    pub(super) fn count(&self, pitch: usize, slope: i32) -> usize {
        self.hit_rows(pitch, slope)
            .flat_map(|(_, _, hits)| hits)
            .map(|hit| hit.count_ones() as usize)
            .sum()
    }

    pub(super) fn bands(&self, pitch: usize, slope: i32) -> usize {
        let height = self.height();
        let bits = self.width + height + shear(slope.max(0), height) as usize;
        let mut support = vec![0_u64; bits.div_ceil(WORD_BITS)];
        for (y, first_bit, hits) in self.hit_rows(pitch, slope) {
            let bit = first_bit as isize + height as isize + shear(slope, y);
            let first_word = bit.div_euclid(WORD_BITS as isize);
            let shift = bit.rem_euclid(WORD_BITS as isize) as usize;
            for (i, hit) in hits.enumerate().filter(|&(_, hit)| hit != 0) {
                let word = first_word + i as isize;
                // Negative destination indices are out of bounds, but the
                // high part of a word at -1 can still spill into word zero.
                if let Some(dest) = support.get_mut(word as usize) {
                    *dest |= hit << shift;
                }
                if shift == 0 {
                    continue;
                }
                if let Some(dest) = support.get_mut((word + 1) as usize) {
                    *dest |= hit >> (WORD_BITS - shift);
                }
            }
        }

        let mut previous = 0;
        let mut previous_merged = 0;
        let mut bands = 0;
        for word in support {
            let merged = word | (word << 1) | (previous >> (WORD_BITS - 1));
            let predecessor = (merged << 1) | (previous_merged >> (WORD_BITS - 1));
            bands += (merged & !predecessor).count_ones() as usize;
            previous = word;
            previous_merged = merged;
        }
        bands
    }

    fn hit_rows(
        &self,
        pitch: usize,
        slope: i32,
    ) -> impl Iterator<Item = (usize, usize, impl Iterator<Item = u64> + '_)> + '_ {
        let offsets = [0, 1, 2, 3, 4].map(|i| shear(slope, i * pitch));
        // The rounded offsets are monotone. Outside this common window, at
        // least one of the five source bits is outside the image.
        let first_bit = offsets[4].max(0) as usize;
        let span = self.width.saturating_sub(offsets[4].unsigned_abs());
        let end = if span == 0 {
            0
        } else {
            self.height().saturating_sub(4 * pitch)
        };
        let starts = offsets.map(|dx| {
            let bit = (first_bit as isize - dx) as usize;
            (bit / WORD_BITS, bit % WORD_BITS)
        });
        (0..end).map(move |y| {
            let views: [_; 5] = std::array::from_fn(|i| {
                let row = (y + i * pitch) * self.stride;
                let (word, shift) = starts[i];
                (&self.words[row + word..row + self.stride], shift)
            });
            let hits = (0..span.div_ceil(WORD_BITS)).map(move |i| {
                // One view ends at the image edge, so zero padding also
                // masks off the unused bits of the last hit word.
                let mut hit = u64::MAX;
                for (words, shift) in views {
                    let mut word = words[i] >> shift;
                    if shift != 0 {
                        word |= words[i + 1] << (WORD_BITS - shift);
                    }
                    hit &= word;
                    if hit == 0 {
                        break;
                    }
                }
                hit
            });
            (y, first_bit, hits)
        })
    }
}

fn shear(slope: i32, y: usize) -> isize {
    let numerator = slope as isize * y as isize;
    let whole = numerator.div_euclid(100);
    let fraction = numerator.rem_euclid(100);
    if fraction > 50 || (fraction == 50 && whole % 2 != 0) {
        whole + 1
    } else {
        whole
    }
}

#[cfg(test)]
mod tests {
    use super::Rows;
    use std::collections::BTreeSet;

    fn scalar(
        width: usize,
        pixels: &[u8],
        threshold: u8,
        pitch: usize,
        slope: i32,
    ) -> (usize, usize) {
        let height = pixels.len() / width;
        let dx = |y: usize| (f64::from(slope) * y as f64 / 100.0).round_ties_even() as isize;
        let mut count = 0;
        let mut support = BTreeSet::new();
        for y in 0..height.saturating_sub(4 * pitch) {
            for x in 0..width as isize {
                if (0..5).all(|i| {
                    let source = x + dx(i * pitch);
                    (0..width as isize).contains(&source)
                        && pixels[(y + i * pitch) * width + source as usize] <= threshold
                }) {
                    count += 1;
                    let track = x - dx(y);
                    if track < (width + height) as isize {
                        support.insert(track);
                    }
                }
            }
        }
        let mut previous = None;
        let bands = support
            .into_iter()
            .filter(|&track| {
                let starts = previous.is_none_or(|last| track - last > 2);
                previous = Some(track);
                starts
            })
            .count();
        (count, bands)
    }

    #[test]
    fn packed_paths_match_scalar_at_word_edges_and_half_ties() {
        let height = 140;
        let threshold = 68;
        for width in [63, 64, 65, 127, 128, 129] {
            let mut pixels = vec![255; width * (height + 5)];
            let body = &mut pixels[2 * width..(height + 2) * width];
            for (y, row) in body.chunks_exact_mut(width).enumerate() {
                for (x, pixel) in row.iter_mut().enumerate() {
                    *pixel = ((x * 37 + y * 61 + x * y * 13) % 101) as u8;
                }
            }
            body[(height - 1) * width] = threshold;
            let area = body.iter().filter(|&&pixel| pixel <= threshold).count();
            let rows = Rows::new(width, &pixels, i32::from(threshold));
            let body = &pixels[2 * width..(height + 2) * width];
            assert_eq!((rows.height(), rows.area()), (height, area));
            for pitch in [2, 3, 17] {
                for slope in [-125, -105, -50, -25, 0, 25, 50, 105, 125] {
                    assert_eq!(
                        (rows.count(pitch, slope), rows.bands(pitch, slope)),
                        scalar(width, body, threshold, pitch, slope),
                        "width={width}, pitch={pitch}, slope={slope}"
                    );
                }
            }
        }
    }

    #[test]
    fn steep_tracks_clip_at_zero_and_merge_across_words() {
        let (width, height) = (130, 100);
        let mut pixels = vec![255; width * height];
        pixels[0] = 0;
        pixels[(height - 1) * width] = 0;
        // At y=88 the support shift is -10. Two tracks vanish, while
        // surviving bits 63 and 65 merge across the word boundary.
        for bit in [4, 9, 10, 12, 15, 73, 75, 78] {
            for (i, dx) in [0, 2, 5, 8, 10].into_iter().enumerate() {
                pixels[(88 + 2 * i) * width + width - 1 - bit - dx] = 0;
            }
        }
        let rows = Rows::new(width, &pixels, 0);
        let expected = scalar(width, &pixels, 0, 2, -125);
        assert_eq!(expected, (8, 4));
        assert_eq!((rows.count(2, -125), rows.bands(2, -125)), expected);

        let empty = Rows::new(width, &pixels, -1);
        assert_eq!(
            (
                empty.height(),
                empty.area(),
                empty.count(2, 0),
                empty.bands(2, 0)
            ),
            (0, 0, 0, 0)
        );
    }
}
