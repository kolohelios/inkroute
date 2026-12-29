//! Optional local comparison. No runtime or model is required by the package.
#![cfg(all(target_os = "macos", target_arch = "aarch64"))]

use inkroute::Crop;
use std::path::PathBuf;
use std::sync::atomic::AtomicBool;
use std::time::Duration;

#[test]
#[ignore = "requires an external pinned runtime; use adapters/revcity/check.sh"]
fn both_workers_receive_the_same_synthetic_line() {
    let dir = PathBuf::from(std::env::var_os("INKROUTE_LINE_TEST_DIR").unwrap());
    let revcity = PathBuf::from(std::env::var_os("INKROUTE_REVCITY").unwrap());
    let pixels = std::fs::read(dir.join("line")).unwrap();
    let line = Crop::new(640, 104, &pixels).unwrap();
    let timeout = Duration::from_secs(90);
    let cancel = AtomicBool::new(false);
    for worker in [&revcity, &dir.join("inkroute-vision")] {
        assert!(line.recognize(worker, timeout, &cancel).unwrap().is_some());
    }
    let blank = vec![255; pixels.len()];
    assert_eq!(
        Crop::new(640, 104, &blank)
            .unwrap()
            .recognize(&revcity, timeout, &cancel),
        Ok(None)
    );
}
