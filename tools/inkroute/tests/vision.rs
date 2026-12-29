//! Opt-in native check. The portable package never needs Swift or Apple frameworks.
#![cfg(target_os = "macos")]

use inkroute::Crop;
use std::path::PathBuf;
use std::sync::atomic::AtomicBool;
use std::time::Duration;

#[test]
#[ignore = "requires the native worker and synthetic crop built by adapters/vision/check.sh"]
fn vision_reads_upright_grayscale_in_the_worker_process() {
    let dir = PathBuf::from(std::env::var_os("INKROUTE_VISION_TEST_DIR").unwrap());
    let pixels = std::fs::read(dir.join("pixels")).unwrap();
    let run = |bytes| {
        Crop::new(640, 256, bytes).unwrap().recognize(
            &dir.join("inkroute-vision"),
            Duration::from_secs(60),
            &AtomicBool::new(false),
        )
    };
    assert!(run(&pixels).unwrap().is_some());
    assert_eq!(run(&vec![255; pixels.len()]).unwrap(), None);
}
