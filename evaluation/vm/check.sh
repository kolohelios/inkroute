#!/bin/sh
# Local opt-in: run evaluation/vm/check.sh with no arguments.
set -eu

fail() { printf 'FAIL: %s\n' "$1" >&2; exit 1; }
[ "$#" -eq 0 ] || fail 'check.sh takes no arguments'
[ "$(/usr/bin/uname -s)" = Darwin ] || fail 'macOS is required'
[ "$(/usr/bin/uname -m)" = arm64 ] || fail 'a native arm64 process is required'

src=$(CDPATH='' cd -- "$(/usr/bin/dirname -- "$0")" && pwd -P) 2>/dev/null \
    || fail 'could not locate the probe source'
umask 077
scratch=$(/usr/bin/mktemp -d /private/tmp/inkroute-vm.XXXXXXXX 2>/dev/null) || fail 'could not create scratch directory'
trap '/bin/rm -rf -- "$scratch" 2>/dev/null || fail "could not remove scratch directory"' EXIT
trap 'exit 1' HUP INT TERM
cd -- "$scratch" 2>/dev/null || fail 'could not enter scratch directory'

# Ignore caller SDK, temp, home, and other environment overrides.
clean() {
    /usr/bin/env -i PATH=/usr/bin:/bin HOME="$scratch" CFFIXED_USER_HOME="$scratch" TMPDIR="$scratch" "$@"
}
clean /usr/bin/xcrun --no-cache --sdk macosx swiftc -warnings-as-errors \
    -module-cache-path ./modules "$src/Probe.swift" -o ./probe >/dev/null 2>&1 \
    || fail 'Swift compilation failed (requires macOS SDK and Swift toolchain)'

printf '%s\n' '<?xml version="1.0" encoding="UTF-8"?>' \
    '<plist version="1.0"><dict><key>com.apple.security.virtualization</key><true/></dict></plist>' \
    > entitlements.plist
clean /usr/bin/codesign --force --sign - --entitlements ./entitlements.plist ./probe >/dev/null 2>&1 \
    || fail 'ad-hoc signing of the temporary probe failed'
clean ./probe 2>/dev/null
