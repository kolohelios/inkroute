# Planner release checklist

[`v0.1.0.md`](v0.1.0.md) is proposed release copy, not evidence of publication.
The supported artifact is the CLI built by the **root** flake. Do not edit the
Shaka-generated flake or justfile in `tools/inkroute`.

## Prepare through a PR

1. Reconcile `tools/inkroute/Cargo.toml`, `Cargo.lock`, the root package's
   `version`, `inkroute --version`, the consumer version allowlist and release
   copy. Review wire and policy compatibility separately from package version.
2. Run `nix develop --no-update-lock-file --command shaka preflight` and
   `nix develop --no-update-lock-file --command bash -ec 'cd tools/inkroute; cargo deny --all-features check'`.
   Review changed dependency terms and notices, including build dependencies
   and all targets. Regenerate from the repository root after review:

   ```sh
   set -o pipefail
   nix develop --no-update-lock-file --command cargo metadata --locked --all-features \
     --format-version 1 --manifest-path tools/inkroute/Cargo.toml \
     | python3 release/notices.py > THIRD_PARTY_NOTICES.txt
   ```

   The script selects MIT for the reviewed alternatives, retains supplemental
   copyright files, and includes Unicode-3.0 for `unicode-ident` and Zlib for
   `zlib-rs`. It groups identical texts after trimming trailing whitespace.
   Review new crates even if they declare a familiar license.
   This inventory covers the Cargo lock, not redistribution of toolchains,
   system libraries, Nix closures, external workers, fonts or weights.
3. Review every workflow `uses:` reference against the upstream repository
   and pin a full commit SHA. The initial pins match both runners in
   [run 52471387464](https://github.com/kolohelios/inkroute/actions/runs/52471387464).
   This pins action code, not hosted images or the installer payload selected
   by the action. Do not claim a hermetic CI environment.
4. Require both hosted jobs and `Gate`. The workflow compares the installed
   licenses and notices with source, checks package and binary versions, and
   exercises a separate consumer. Keep the merge decision separate from release
   approval.

## After merge, before any tag

- Fetch with `jj git fetch --remote origin`. Record the **full merged** commit
  from `jj log -r main@origin --no-graph -T 'commit_id'` in the release issue.
  Do not substitute the PR head: rebase merges change the ID.
- Verify the successful push run for that exact commit, including both native
  consumer checks and `Gate`. Verify the claimed runner architectures. The
  candidate check can be repeated with `bash consumer/check.sh FULL_SHA`.
- Confirm no existing tag or release uses the proposed version. Present the
  exact SHA, test evidence and release copy for explicit approval. If the
  candidate changes, repeat the checks. Do not tag or publish on merge.
