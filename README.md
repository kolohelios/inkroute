# Inkroute

Inkroute is building a local-first document recognition engine. The [goal](ROADMAP.md)
is to turn an authorized page image into a structured transcription draft for
human review, without asking the researcher to label handwriting, draw line
boxes or choose an OCR engine.

See the [research journal](docs/research/README.md) for experiments, negative
results, design decisions and questions we have not yet answered.

**Try the experimental local transcription command** on macOS with Nix and
Xcode Command Line Tools. From this checkout, set up the trusted worker and
run a synthetic example outside the repository:

```sh
work=$(mktemp -d)
nix build --no-update-lock-file .#draft --out-link "$work/package"
export PATH="$work/package/bin:$PATH" INKROUTE_VISION="$work/vision"
bash adapters/vision/swiftc.sh -warnings-as-errors adapters/vision/{VisionWorker,main}.swift -o "$INKROUTE_VISION"
cp evaluation/register.png "$work/document.png"
(cd "$work" && inkroute transcribe document.png && open document.inkroute/review.html)
```

[One authorized page](consumer/TRANSCRIBE.md) produces independent text,
structured evidence and a read-only offline review. This example runs Vision
only. With a verified RevCity installation, eligible lines automatically get
independent readings and alternatives. When readers return no text, Inkroute
can use spare slots to enlarge and enhance the crop for Vision. Check these
proposals under **Automatic recovery triage**; they never replace the original
readings or fill gaps in the plain text. An optional [local handwriting reader](adapters/trocr/README.md)
can compare disputed cursive lines. A separate [historical English reader](adapters/trocr/APS.md)
can compare already readable manuscript lines even without disagreement.
Both can invent words. The review highlights differing words and
characters without picking a winner. The default stays local. A separate
[opt-in broker comparison](consumer/CLOUD.md) can add one independent
whole-page reading to the review. Suggested line pairs link differences to
local source bands. **Unpaired passages** group the remaining lines and
omitted bands in reading order without guessing matches. Where local evidence
supports a narrower match, an [enlargeable crop](consumer/CLOUD.md#possible-local-source-windows)
shows the original pixels between the readings. No live broker or credentials
are bundled.
The review embeds the entire source image; keep it as private as the input.

**Stable planner:** the standalone `inkroute` planner takes labeled rectangles
and returns an explicit plan for each one. It does **not** run recognizers,
read images, or choose a winning transcription.
Separate [Apple Vision](tools/inkroute/SPEC.md#apple-vision-worker) and
[RevCity](adapters/revcity/README.md) workers exercise the experimental Rust
adapter on macOS. Neither worker is bundled.

```sh
nix run . -- plan < tools/inkroute/examples/sections.json
```

The experimental Rust library also [proposes lines and ruled table cells](tools/inkroute/SPEC.md#experimental-segmentation-rust-library-only)
for manual review. It reports uncovered areas and never sends proposals to OCR.

Run `bash evaluation/document.sh` for the [synthetic register test](evaluation/README.md).
It now starts with [unassisted synthetic print drafts](consumer/README.md#experimental-page-draft):
Inkroute detects and orders lines, then runs printed OCR on macOS without
caller labels or boxes. On a [synthetic ruled census](evaluation/PAGES.md#ruled-grid-comparison),
the draft also links each reading to its row and column. The separate mixed register uses a simulated
reviewer to label lines and add a missed annotation. The held-out harness
compares both workers on identical reference crops.

See the [wire contract](tools/inkroute/SPEC.md) and the
[CLI example](tools/inkroute/README.md). Only synthetic inputs belong in this
repository. No research collection, models or cloud credentials are required.
An optional [historical census layout pilot](evaluation/POPP.md) uses an
external cache of public POPP training pages without running OCR.
A separate [local VLM pilot](evaluation/VLM.md) compares whole-page structured
extraction with detected census strips and Apple Vision on invented forms.
Run `bash evaluation/vlm.sh` for the model-free dry run. With the pinned local
runtime, `--show` displays independent plain text and structured candidates;
`--transcribe` returns both in JSON. Neither output is approved.

The [routing experiment](evaluation/JEV.md) separates page structure,
handwriting localization and region style from recognition accuracy. Replay
its synthetic observations offline without a model, provider key or OCR worker.
Run `python3 -B -m evaluation.alternatives` to inspect a [recorded RevCity
reading](evaluation/ALTERNATIVES.md) with competing characters, words and
complete lines. No model installation is required for this walkthrough.

## Try a synthetic page draft

On macOS 14+ with Nix flakes, Xcode Command Line Tools, Arial and Apple
Chancery, run this from the checkout root:

```sh
bash evaluation/demo.sh
```

This builds the experimental draft command and a temporary Apple Vision
worker. It prints a birth certificate, census, font letter and two renderings
of a pen letter, including [continuous cursive](evaluation/cursive.png).
Drafts appear in reading order, with proposed links, cell positions and normalized text mismatches
shown against [known synthetic references](evaluation/README.md#terminal-walkthrough).
No worker setup, image paths or API keys are needed. For layout without OCR
on Linux or macOS, run `bash evaluation/demo.sh --layout-only`.

### Get the JSON report

The experimental [native Rust draft CLI](consumer/DRAFT.md) accepts one upright PNG
on stdin and returns ordered, review-only JSON. It includes layout, planning
and recognition orchestration. Without a configured worker it returns manual
lines, not OCR text. For local text on macOS, follow the [Vision example](consumer/DRAFT.md#run-from-the-inkroute-root).

```sh
nix build --no-update-lock-file --out-link result-draft .#draft
./result-draft/bin/inkroute draft --allow-synthetic-draft --page 1 < evaluation/register.png
```

Use synthetic fixtures only. For mildly tilted print, the opt-in
[`--deskew` mode](consumer/DRAFT.md#automatic-deskew-for-tilted-print) reports
both source and corrected coordinates. Add
[`--paragraphs`](consumer/DRAFT.md#paragraph-candidates) to group lines.
For label/value suggestions, use [`--field-pairs`](consumer/DRAFT.md#field-pair-candidates)
for stacked lines or [`--side-fields`](consumer/DRAFT.md#side-by-side-field-candidates)
for aligned columns. Add [`--allow-missing-value`](consumer/DRAFT.md#one-unpaired-label)
to the latter to allow one unpaired interior label. None of these options changes OCR. The print baseline
does not classify handwriting.
The default planner package is unchanged. Run `bash evaluation/pages.sh` for
the [five-page development benchmark](evaluation/PAGES.md), or add `--vision`
on macOS to measure recognition as well as layout.

## Opt-in local recognition

Run `nix build --out-link result-recognition .#recognition` to get the separate
experimental `result-recognition/bin/inkroute-recognize` binary. It accepts one
raw 8-bit grayscale crop on stdin and requires explicit dimensions and an
absolute worker path. It does not execute plans or select workers. It is not
part of the default package. See the [recognition contract](tools/inkroute/RECOGNITION.md)
for usage, results and host responsibilities.

## Use from another flake

The root flake exports `packages.${system}.default` and `apps.${system}.default`.
For a shared consumer, follow the [planner consumer contract](consumer/README.md)
to pin an immutable revision, verify responses and preserve manual fallback.
For local development only, use a relative sibling input such as:

```nix
inputs.inkroute.url = "path:../inkroute";
```

Add `inputs.inkroute.packages.${system}.default` to a development shell, or use
`${inputs.inkroute.packages.${system}.default}/bin/inkroute` at runtime.
No checkout of the Kolohelios monorepo is involved.

## Development

This repository owns its release cycle. It **consumes** the Kolohelios Nix
library and Shaka from pinned FlakeHub inputs. Enter the root shell, not a
monorepo checkout. `tools/inkroute` is the project location expected by Shaka.
The root flake exposes its generated package and adds Shaka to the dev shell.

```sh
nix develop --command shaka preflight
nix flake check --no-update-lock-file
nix build --no-update-lock-file
```

Change `tools/inkroute/project.cue` for project configuration and regenerate
with `shaka project generate-flakes` and `shaka project generate-justfiles` in
the root shell. Do not edit those generated files. The standalone workflow is
hand-authored because Shaka's `ci.build` template expects an in-tree Shaka
checkout. It validates the actual package on hosted Linux and macOS, and the
`Gate` job requires both. `.shaka/repo.cue` describes the intended GitHub
policy; the file alone does not activate branch protection.

Work through issues and focused pull requests, not direct changes to `main`.
Use `jj` and scoped conventional commit messages. Keep engine integration,
layout evaluation and application-specific adoption in separate PRs.

See the [planner release checklist](release/README.md) for candidate validation
and notice regeneration. Merging a PR does not publish a release.

## License

[MIT](LICENSE-MIT) or [Apache-2.0](LICENSE-APACHE). The root Nix package includes
both licenses and [Cargo dependency notices](THIRD_PARTY_NOTICES.txt) under
`share/doc/inkroute/`. Third-party engines,
training sets and model weights have their own licenses and are not bundled.
