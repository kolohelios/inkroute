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

A host that spawns the CLI directly can also pass `--parent-pid PID` (its
own decimal PID, greater than 1). A mismatch before input is rejected with
exit 2. During input and recognition the CLI samples its actual parent about
every 10 ms. Observed loss cancels active work and exits 1 (`parent_lost`)
without returning a candidate. This watches the **direct** parent only: do
not insert a persistent shell or wrapper. To cancel by ending a dedicated
parent, leave the CLI alive to clean up. This is not revocation enforcement:
parent exit can race the final pre-write check. Give the CLI a private pipe,
close all duplicate readers, drain output promptly, and independently discard
stale or cancelled results. There is no output-write timeout.

Exit 0 writes exactly one newline-terminated JSON object, for example
`{"version":1,"status":"text","text":"Example"}`. Text is returned verbatim.
All other statuses have `"text":null`: `no_text` (empty worker reply text),
`unavailable` (including a missing executable), `timeout`, `malformed`,
`truncated`, `failed`, and `cancelled` (transport status, not parent loss).
Exit 2 means invalid invocation or crop; exit 1 means CLI I/O or supervision
failure. Both
use a fixed, non-sensitive diagnostic on stderr. Discard stdout on every
nonzero exit, including write failure, which may leave partial output.

The host manages consent, the trusted worker path, source mapping, separate
storage of results, and approval. Set the host deadline longer than the
worker timeout. A live CLI kills the worker process group on timeout or
cancellation; hard termination bypasses Rust cleanup. The optional RevCity
launcher execs `inkroute-guard-v2`, whose outer guard exits on CLI loss. If the
inner reaper survives CLI or outer-guard death, it can kill and reap its own
sandbox child, unlink the staged checkpoint and attempt identity-checked,
empty-only scratch removal. This does not cover loss of the inner as well or
of the whole process group; there is no sweep.

Rebuild the guard from trusted source, freshly provision the matching runtime
and record a fresh pin for model-backed checks; see the
[RevCity instructions](../../adapters/revcity/README.md#provision-outside-the-checkout).
The CLI transport is not a sandbox, and guard RSS checks are not a hard memory
boundary. Recognition remains synthetic-only, not approved for private or
research material.
