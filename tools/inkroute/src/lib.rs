//! Experimental local layout and adapter APIs. Not invoked by `inkroute plan`.
#![forbid(unsafe_code)]
#![cfg_attr(not(test), deny(clippy::unwrap_used))]

#[cfg(feature = "local-recognition")]
pub mod authorization;
#[cfg(feature = "draft-png")]
pub mod dense_grid;
pub mod deskew;
pub mod draft;
#[cfg(feature = "local-recognition")]
pub mod evidence;
pub mod execution;
pub mod layout;
pub mod paragraphs;
pub mod plan;
#[cfg(feature = "draft-png")]
pub mod png;
#[cfg(feature = "local-recognition")]
mod report;
pub mod script;
#[cfg(feature = "draft-png")]
pub mod structure;
mod worker;

use std::path::Path;
use std::sync::atomic::AtomicBool;
use std::time::Duration;

const MAX_PIXELS: usize = 4 * 1024 * 1024;

/// Inward-rounded [left, top, width, height] on the upright page.
pub fn pixel_bounds(page: [u32; 2], bbox: [u16; 4]) -> Option<[u32; 4]> {
    fn axis(pixels: u32, start: u16, length: u16) -> Option<(u32, u32)> {
        let end = start.checked_add(length)?;
        if end > 10_000 {
            return None;
        }
        let scale = |n| u64::from(n) * u64::from(pixels);
        let left = scale(start).div_ceil(10_000) as u32;
        let right = (scale(end) / 10_000) as u32;
        (left < right).then(|| (left, right - left))
    }
    let [x, y, w, h] = bbox;
    let (left, width) = axis(page[0], x, w)?;
    let (top, height) = axis(page[1], y, h)?;
    Some([left, top, width, height])
}

#[derive(Debug, PartialEq, Eq)]
pub enum Failure {
    InvalidCrop,
    Unavailable,
    Cancelled,
    Timeout,
    Truncated,
    Malformed,
    Failed,
}

/// One tightly packed, upright grayscale crop. No original or page metadata.
pub struct Crop<'a> {
    width: u32,
    height: u32,
    pixels: &'a [u8],
}

impl<'a> Crop<'a> {
    pub fn new(width: u32, height: u32, pixels: &'a [u8]) -> Result<Self, Failure> {
        if !(1..=MAX_PIXELS).contains(&pixels.len())
            || u64::from(width) * u64::from(height) != pixels.len() as u64
        {
            return Err(Failure::InvalidCrop);
        }
        Ok(Self {
            width,
            height,
            pixels,
        })
    }

    /// The host pins a trusted absolute executable, never a document-supplied path.
    /// `Ok(None)` means the worker explicitly returned no text.
    pub fn recognize(
        &self,
        executable: &Path,
        timeout: Duration,
        cancelled: &AtomicBool,
    ) -> Result<Option<String>, Failure> {
        worker::run(executable, &self.worker_frame(), timeout, cancelled)
    }

    fn worker_frame(&self) -> Vec<u8> {
        let mut frame = Vec::with_capacity(12 + self.pixels.len());
        frame.extend_from_slice(b"INK1");
        frame.extend_from_slice(&self.width.to_be_bytes());
        frame.extend_from_slice(&self.height.to_be_bytes());
        frame.extend_from_slice(self.pixels);
        frame
    }
}
