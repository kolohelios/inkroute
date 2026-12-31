use super::InvalidPng;

pub(super) fn decode(
    filtered: &mut [u8],
    width: usize,
    channels: usize,
    mut rgb: Option<&mut Vec<u8>>,
) -> Result<Vec<u8>, InvalidPng> {
    let stride = width * channels + 1;
    let pixel_count = filtered.len() / stride * width;
    let mut gray = Vec::with_capacity(pixel_count);
    if let Some(rgb) = rgb.as_mut() {
        rgb.reserve_exact(pixel_count * 3);
    }
    let mut previous: &[u8] = &[];

    for scanline in filtered.chunks_exact_mut(stride) {
        let (header, row) = scanline.split_at_mut(1);
        let filter = header[0];
        if filter > 4 {
            return Err(InvalidPng);
        }
        if filter != 0 {
            for i in 0..row.len() {
                let left_index = i.checked_sub(channels);
                let left = left_index.map_or(0, |j| row[j]);
                let up = previous.get(i).copied().unwrap_or(0);
                let predictor = match filter {
                    1 => left,
                    2 => up,
                    3 => left.midpoint(up),
                    4 => {
                        let upper_left = left_index
                            .and_then(|j| previous.get(j))
                            .copied()
                            .unwrap_or(0);
                        paeth(left, up, upper_left)
                    }
                    _ => return Err(InvalidPng),
                };
                row[i] = row[i].wrapping_add(predictor);
            }
        }

        if let Some(rgb) = rgb.as_mut() {
            if channels == 1 {
                for &sample in row.iter() {
                    rgb.extend_from_slice(&[sample; 3]);
                }
            } else {
                rgb.extend_from_slice(row);
            }
        }

        if channels == 1 {
            gray.extend_from_slice(row);
        } else {
            gray.extend(row.chunks_exact(3).map(|rgb| {
                // Pillow's fixed-point RGB-to-L conversion.
                let r = u32::from(rgb[0]);
                let g = u32::from(rgb[1]);
                let b = u32::from(rgb[2]);
                ((19595 * r + 38470 * g + 7471 * b + 32768) >> 16) as u8
            }));
        }
        previous = row;
    }

    Ok(gray)
}

fn paeth(left: u8, up: u8, upper_left: u8) -> u8 {
    let a = i32::from(left);
    let b = i32::from(up);
    let c = i32::from(upper_left);
    let p = a + b - c;
    let pa = (p - a).abs();
    let pb = (p - b).abs();
    let pc = (p - c).abs();

    if pa <= pb && pa <= pc {
        left
    } else if pb <= pc {
        up
    } else {
        upper_left
    }
}

#[cfg(test)]
mod tests {
    use super::{decode, paeth};

    #[test]
    fn reverses_all_filters_in_place_with_wrapping() {
        let mut filtered = [0, 250, 10, 1, 255, 2, 2, 2, 249, 3, 255, 255, 4, 2, 140];
        assert_eq!(
            decode(&mut filtered, 2, 1, None).ok().as_deref(),
            Some([250, 10, 255, 1, 1, 250, 255, 251, 1, 141].as_slice())
        );
        assert_eq!(
            filtered,
            [0, 250, 10, 1, 255, 1, 2, 1, 250, 3, 255, 251, 4, 1, 141]
        );
    }

    #[test]
    fn paeth_prefers_left_then_up_over_upper_left_on_ties() {
        assert_eq!(paeth(80, 110, 100), 80);
        assert_eq!(paeth(110, 80, 100), 80);
        assert_eq!(paeth(80, 120, 100), 100);
    }

    #[test]
    fn rgb_predicts_from_the_same_channel_and_converts_to_l() {
        let mut filtered = [4, 255, 0, 0, 1, 255, 0, 0, 1, 255];
        assert_eq!(
            decode(&mut filtered, 3, 3, None).ok().as_deref(),
            Some([76, 150, 29].as_slice())
        );
        assert_eq!(filtered, [4, 255, 0, 0, 0, 255, 0, 0, 0, 255]);
    }

    #[test]
    fn rejects_unknown_filter() {
        assert!(decode(&mut [0, 42, 5, 0], 1, 1, None).is_err());
    }
}
