use inkroute::authorization::{DraftOptions, RevCity};
use inkroute::draft::Mode;
use std::collections::HashSet;
use std::ffi::OsString;
use std::path::{Path, PathBuf};

pub(super) const USAGE: &str = "usage: inkroute draft --allow-synthetic-draft --page N [--paragraphs] [--field-pairs] [--side-fields [--allow-missing-value]] \
[--vision-worker /absolute/operator/trusted/executable] \
[--classify-script [--revcity-worker /canonical/runtime/inkroute-revcity --revcity-pin 64-hex [--revcity-evidence]]]\n       \
inkroute draft --allow-synthetic-draft --page N --compare-lines [--paragraphs] [--field-pairs] [--side-fields [--allow-missing-value]] \
--vision-worker /absolute/operator/trusted/executable \
--revcity-worker /canonical/runtime/inkroute-revcity --revcity-pin 64-hex [--revcity-evidence]\n       \
inkroute draft --allow-synthetic-draft --page N --deskew [--paragraphs] [--field-pairs] [--side-fields [--allow-missing-value]] \
[--vision-worker /absolute/operator/trusted/executable]\n       \
inkroute draft --allow-public-layout --page N (experimental)";

pub(super) struct Parsed {
    pub(super) options: DraftOptions,
    pub(super) revcity_evidence: bool,
}

pub(super) fn parse(
    args: &[OsString],
    recognizer: &Path,
    python: &Path,
    verifier: &Path,
) -> Option<Parsed> {
    let mut args = args.iter();
    let mut seen = HashSet::new();
    let (mut page, mut vision, mut worker, mut pin) = (None, None, None, None);
    while let Some(arg) = args.next() {
        let arg = arg.to_str()?;
        if !seen.insert(arg) {
            return None;
        }
        match arg {
            "--allow-synthetic-draft"
            | "--allow-public-layout"
            | "--classify-script"
            | "--compare-lines"
            | "--deskew"
            | "--revcity-evidence"
            | "--paragraphs"
            | "--field-pairs"
            | "--side-fields"
            | "--allow-missing-value" => {}
            "--page" => {
                let digits = args.next()?.to_str()?.trim_start_matches('0');
                if digits.is_empty() || !digits.bytes().all(|b| b.is_ascii_digit()) {
                    return None;
                }
                page = Some(digits.parse().ok()?);
            }
            "--vision-worker" => vision = Some(PathBuf::from(args.next()?)),
            "--revcity-worker" => worker = Some(PathBuf::from(args.next()?)),
            "--revcity-pin" => pin = Some(args.next()?.to_str()?.to_owned()),
            _ => return None,
        }
    }
    match (
        seen.contains("--allow-synthetic-draft"),
        seen.contains("--allow-public-layout"),
    ) {
        (true, false) => {}
        // The required page must be the only flag alongside the public grant.
        (false, true) if seen.len() == 2 => {}
        _ => return None,
    }
    let mode = match (
        seen.contains("--classify-script"),
        seen.contains("--compare-lines"),
    ) {
        (false, false) => Mode::Print,
        (true, false) => Mode::Script,
        (false, true) => Mode::Compare,
        (true, true) => return None,
    };
    let revcity = match (worker, pin) {
        (None, None) => None,
        (Some(worker), Some(pin)) => Some(RevCity {
            worker,
            pin,
            python: python.to_owned(),
            verifier: verifier.to_owned(),
        }),
        _ => return None,
    };
    let revcity_evidence = seen.contains("--revcity-evidence");
    if revcity_evidence && (revcity.is_none() || !matches!(mode, Mode::Compare | Mode::Script)) {
        return None;
    }
    let options = DraftOptions {
        page: page?,
        mode,
        paragraphs: seen.contains("--paragraphs"),
        field_pairs: seen.contains("--field-pairs"),
        side_fields: seen.contains("--side-fields"),
        allow_missing_value: seen.contains("--allow-missing-value"),
        deskew: seen.contains("--deskew"),
        recognizer: recognizer.to_owned(),
        vision,
        revcity,
    };
    options.valid().then_some(Parsed {
        options,
        revcity_evidence,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const PIN: &str = "0123456789abcdef0123456789ABCDEF0123456789abcdef0123456789ABCDEF";

    fn parse_text(args: &str) -> Option<Parsed> {
        let args: Vec<_> = args.split_whitespace().map(OsString::from).collect();
        parse(
            &args,
            Path::new("/synthetic/recognizer"),
            Path::new("/synthetic/python"),
            Path::new("/synthetic/verifier"),
        )
    }

    #[test]
    fn parses_page_and_modes() {
        let print = parse_text(
            "--page 000000000004294967295 --deskew --paragraphs --allow-synthetic-draft",
        )
        .unwrap()
        .options;
        assert_eq!((print.page, print.mode), (u32::MAX, Mode::Print));
        assert!(print.deskew && print.paragraphs && !print.field_pairs && !print.side_fields);
        let script = parse_text("--allow-synthetic-draft --page 1 --classify-script")
            .unwrap()
            .options;
        assert_eq!(script.mode, Mode::Script);
        assert!(script.revcity.is_none());
        let compare = parse_text(&format!(
            "--allow-synthetic-draft --page 1 --compare-lines --paragraphs --field-pairs --side-fields --allow-missing-value \
             --vision-worker /synthetic/vision \
             --revcity-worker /synthetic/inkroute-revcity --revcity-pin {PIN}"
        ))
        .unwrap()
        .options;
        assert_eq!(compare.mode, Mode::Compare);
        assert!(
            compare.field_pairs
                && compare.paragraphs
                && compare.side_fields
                && compare.allow_missing_value
        );
        assert_eq!(compare.revcity.unwrap().pin, PIN);
    }

    #[test]
    fn parses_public_layout_as_print_without_workers() {
        for (args, page) in [
            ("--allow-public-layout --page 1", 1),
            (
                "--page 000000000004294967295 --allow-public-layout",
                u32::MAX,
            ),
        ] {
            let parsed = parse_text(args).unwrap();
            assert!(!parsed.revcity_evidence);
            let options = parsed.options;
            assert_eq!((options.page, options.mode), (page, Mode::Print));
            assert!(options.vision.is_none() && options.revcity.is_none());
            assert!(
                !options.paragraphs
                    && !options.field_pairs
                    && !options.side_fields
                    && !options.allow_missing_value
                    && !options.deskew
            );
        }
    }

    #[test]
    fn rejects_extra_flags_with_public_layout() {
        for extra in [
            "--allow-synthetic-draft",
            "--allow-public-layout",
            "--page 2",
            "--classify-script",
            "--compare-lines",
            "--deskew",
            "--paragraphs",
            "--field-pairs",
            "--side-fields",
            "--allow-missing-value",
            "--side-fields --allow-missing-value",
            "--vision-worker /synthetic/vision",
            "--revcity-worker /synthetic/inkroute-revcity",
            "--revcity-pin 00",
            "--revcity-evidence",
            "--unknown",
        ] {
            for args in [
                format!("{extra} --allow-public-layout --page 1"),
                format!("--allow-public-layout {extra} --page 1"),
                format!("--allow-public-layout --page 1 {extra}"),
            ] {
                assert!(parse_text(&args).is_none(), "{args}");
            }
        }
    }

    #[test]
    fn revcity_evidence_is_opt_in_with_configured_workers() {
        for mode in [
            "--classify-script",
            "--compare-lines --paragraphs --field-pairs --side-fields --allow-missing-value \
             --vision-worker /synthetic/vision",
        ] {
            let args = format!(
                "--allow-synthetic-draft --page 1 {mode} \
                 --revcity-worker /synthetic/inkroute-revcity --revcity-pin {PIN}"
            );
            assert!(!parse_text(&args).unwrap().revcity_evidence);
            let opted_in = parse_text(&format!("{args} --revcity-evidence")).unwrap();
            assert!(opted_in.revcity_evidence);
            assert!(parse_text(&format!("{args} --revcity-evidence --revcity-evidence")).is_none());
        }
    }

    #[test]
    fn rejects_revcity_evidence_outside_configured_synthetic_modes() {
        for args in [
            "".to_owned(),
            "--deskew".to_owned(),
            "--classify-script".to_owned(),
            "--compare-lines --vision-worker /synthetic/vision".to_owned(),
            "--classify-script --revcity-worker /synthetic/inkroute-revcity".to_owned(),
            "--classify-script --revcity-worker /synthetic/inkroute-revcity --revcity-pin 00"
                .to_owned(),
            format!("--classify-script --revcity-pin {PIN}"),
            format!("--revcity-worker /synthetic/inkroute-revcity --revcity-pin {PIN}"),
        ] {
            assert!(
                parse_text(&format!(
                    "--allow-synthetic-draft --page 1 --revcity-evidence {args}"
                ))
                .is_none(),
                "{args}"
            );
        }
    }

    #[test]
    fn rejects_invalid_worker_combinations() {
        for args in [
            "--compare-lines --vision-worker /synthetic/inkroute-revcity",
            "--compare-lines",
            "--deskew",
            "",
        ] {
            assert!(parse_text(&format!(
                "--allow-synthetic-draft --page 1 {args} \
                 --revcity-worker /synthetic/inkroute-revcity --revcity-pin {PIN}"
            ))
            .is_none());
        }
    }

    #[test]
    fn rejects_invalid_arguments() {
        assert!(parse_text("--page 1").is_none());
        for grant in ["--allow-synthetic-draft", "--allow-public-layout"] {
            assert!(parse_text(grant).is_none());
            for args in ["", "0", "+1", "１", "4294967296", "1 --page 2"] {
                assert!(parse_text(&format!("{grant} --page {args}")).is_none());
            }
        }
        for args in [
            "--help",
            "--allow-synthetic-draft",
            "--paragraphs --paragraphs",
            "--field-pairs --field-pairs",
            "--side-fields --side-fields",
            "--allow-missing-value",
            "--side-fields --allow-missing-value --allow-missing-value",
            "--classify-script --compare-lines",
            "--deskew --classify-script",
            "--compare-lines --vision-worker /vision",
            "--classify-script --revcity-worker /inkroute-revcity",
            "--classify-script --revcity-worker /inkroute-revcity --revcity-pin 00",
            "--vision-worker",
            "--vision-worker vision",
            "--vision-worker /",
            "--vision-worker //vision",
            "--vision-worker /dir//vision",
            "--vision-worker /dir/./vision",
            "--vision-worker /dir/../vision",
            "--vision-worker /vision/",
        ] {
            assert!(
                parse_text(&format!("--allow-synthetic-draft --page 1 {args}")).is_none(),
                "{args}"
            );
        }
    }
}
