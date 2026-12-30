#!/bin/bash
# A Nix shell can supply both an xcrun shim and an SDK without Swift modules.
# Select the host SDK for this compiler process only. Keep explicit Xcode choices.
set -euo pipefail
unset SDKROOT
case ${DEVELOPER_DIR:-} in
  /nix/store/*) unset DEVELOPER_DIR ;;
esac
exec /usr/bin/xcrun --sdk macosx swiftc -target "$(/usr/bin/uname -m)-apple-macosx14.0" "$@"
