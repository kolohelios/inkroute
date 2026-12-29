# RevCity VM feasibility: configuration and packaging only

**Decision: do not build a Linux ARM64 guest from the current lock.** The
native synthetic worker rejects excessive RSS, but cannot prevent transient
allocation. A VM could bound guest-visible physical RAM; it would not cap
Virtualization.framework overhead, host caches, or total host memory. The two
checks below are independent. Neither starts a VM, installs a guest runtime,
loads a model, or accepts document input. Neither authorizes private OCR.

## Host configuration probe (local only)

On native Apple Silicon with the macOS SDK and Swift toolchain:

```sh
./evaluation/vm/check.sh
```

Review the source first. The script creates a private temporary directory,
compiles the probe there and ad-hoc signs **only that temporary executable**
with `com.apple.security.virtualization`. It removes the directory on exit.
There is no persistent signing identity, system setting change or VM launch.

Observed on macOS 27.0, SDK 26.5, Swift 6.3.2:

- `VZVirtualMachine.isSupported` was true. The framework accepted two virtual
  CPUs, 2 GiB of guest RAM, an empty Linux kernel file, one zero-filled 1 MiB
  read-only raw disk, a virtio socket device, no NIC and no directory shares.
- Zero CPUs and zero RAM were rejected. **A nonexistent kernel was accepted.**
  That last observation may vary by SDK. `validate()` checks a configuration,
  not bootability, isolation, guest resource consumption or OCR performance.
  The proposed memory size is a test input, not a capacity recommendation.

## Linux wheel audit (optional public metadata requests)

The first command runs offline unit tests once the Nix dependencies are
available. Only these synthetic tests run in ordinary CI. The second command
explicitly opts in to up to 71 sequential public PyPI version-JSON requests.
It sends the public package names and versions from the fixed checkout lock,
not hashes, images, credentials or OCR results. It does not follow redirects,
fetch wheels, resolve dependencies, or update pins.

```sh
nix develop --no-update-lock-file .#vm-audit --command python3.11 -B evaluation/vm/test_wheels.py
nix develop --no-update-lock-file .#vm-audit --command python3.11 -IB evaluation/vm/wheels.py --pypi-metadata
```

Target: CPython 3.11.18, Linux AArch64, glibc 2.36. Check non-yanked universal
and manylinux wheels (glibc 2.17–2.36 including the manylinux2014 alias) using
`packaging` interpreter and ABI tags, including compatible `abi3` builds.
Honor declared `Requires-Python`. No bare Linux wheels, source builds, other
indexes or version substitutions. A successful exit means the audit completed,
not that the installation can succeed. Missing or inconsistent release metadata
or a missing locked digest stops the audit. Index contents may change.

Results for [`macos-arm64.txt`](../../adapters/revcity/macos-arm64.txt), SHA-256
`d758df08effeade24fe0b233a5acbfa15fa80bd1a9fdd0531c96858fb4dff35a`:

| Advertised wheel eligibility | Pins |
| --- | ---: |
| Matches the macOS lock digest | 47 |
| Same version, different artifact required | 23 |
| No eligible artifact | 1 |

[Kraken 7.3](https://pypi.org/pypi/kraken/7.3/json) declares
`coremltools~=9.0` unconditionally. [coremltools 9.0](https://pypi.org/pypi/coremltools/9.0/json)
has no eligible build. Using CPU inference does not remove that packaging
requirement. Separately, [Torch 2.14.0](https://pypi.org/pypi/torch/2.14.0/json)
release metadata lists additional Linux requirements including CUDA packages
and Triton. These were not resolved. Release metadata is not a substitute for
inspecting the actual wheel or verifying its bytes. Do not add guest hashes
to the macOS lock or bypass dependency checks.

## Conditions for revisiting

1. First demonstrate a separately pinned, licensed, offline ARM64 inference
   environment that reads the **unchanged** checkpoint. A macOS guest instead
   would require compatible restore media, resources and a separate review of
   provisioning and license terms. Neither option has been provisioned.
2. Before any model trial, boot a disposable model-free guest with fixed RAM,
   no swap, no NIC or shares, immutable storage, and a bounded crop-only channel.
   Compare synthetic blank, normal, 16:1 and stress inputs against the native
   [guard](../../adapters/revcity/README.md#runtime-boundary). Measure total
   host footprint separately from guest RAM, including boot and teardown.
3. Reject any path that leaks partial text on OOM, allows file or network
   access outside policy, leaves a VM or writable state after cancellation,
   or cannot meet the existing 90-second recognition deadline. Test forced
   host loss and verify cleanup independently. Keep Vision native and opt-in.
