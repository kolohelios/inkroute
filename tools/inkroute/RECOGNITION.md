# Experimental local recognition

`inkroute-recognize` is opt-in via the `local-recognition` Cargo feature or
`nix build .#recognition` on macOS arm64 and x86_64 Linux. The default package
does not install it, and `inkroute plan` never invokes it.

```sh
# crop.gray contains exactly 128 * 32 raw grayscale bytes.
inkroute-recognize --worker /absolute/path/to/trusted-worker \
  --width 128 --height 32 --timeout-ms 5000 < crop.gray
```

Flags may appear in any order, once each. Width and height are positive
unsigned 32-bit decimal integers, with at most 4,194,304 pixels in total.
Stdin must be exactly width × height upright, tightly packed 8-bit grayscale
bytes (top row first, 0 is black), followed by EOF. The timeout is optional,
1–90,000 ms (default 90,000 ms), and applies to worker transport, not stdin
validation. Invalid input is rejected before any worker runs. The CLI uses
only the host-pinned worker path, with no discovery. The
[v1 worker contract](SPEC.md#experimental-adapter-v1-rust-library-only-linux-and-macos)
defines executable requirements and launch behavior.

Exit 0 writes exactly one newline-terminated JSON object, for example
`{"version":1,"status":"text","text":"Example"}`. Text is returned verbatim.
All other statuses have `"text":null`: `no_text` (empty worker reply text),
`unavailable` (including a missing executable), `timeout`, `malformed`,
`truncated`, `failed`, and `cancelled` (transport status; no CLI cancel flag).
Exit 2 means invalid invocation or crop; exit 1 means CLI I/O failure. Both
use a fixed, non-sensitive diagnostic on stderr. Discard stdout on every
nonzero exit, including write failure, which may leave partial output.

The host manages consent, the trusted worker path, source mapping, separate
storage of results, and approval. Set the host deadline longer than the
worker timeout. Hard termination of the CLI can bypass child cleanup, so the
host must provide containment. This is not a sandbox or ready for private
material.
