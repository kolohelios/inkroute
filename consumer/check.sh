#!/bin/bash
# Create a disposable consumer outside the checkout. Never update Inkroute's lock.
set -euo pipefail
case $# in
  0)
    # PRs may not have a public revision. Use the immutable checkout snapshot.
    source_path=$(nix flake archive --no-update-lock-file --json . | jq -er .path)
    input="path:$source_path"
    ;;
  1)
    [[ $1 =~ ^[0-9a-f]{40}$ ]] || { echo 'Expected a full commit ID' >&2; exit 2; }
    input="github:kolohelios/inkroute/$1"
    ;;
  *) exit 2 ;;
esac

client=$(mktemp -d)
trap 'rm -rf "$client"' EXIT
cat > "$client/flake.nix" <<EOF
{
  inputs.inkroute.url = "$input";
  outputs = { self, inkroute }: {
    packages = builtins.mapAttrs (_: p: { default = p.default; }) inkroute.packages;
    apps = builtins.mapAttrs (_: a: { default = a.default; }) inkroute.apps;
  };
}
EOF
(
  cd "$client"
  nix flake lock
  jq -e --arg rev "${1:-}" '.nodes.inkroute.locked |
    (.narHash | startswith("sha256-")) and ($rev == "" or .rev == $rev)' flake.lock >/dev/null
)
package=$(nix build --no-update-lock-file --no-link --print-out-paths "path:$client")
version=$(nix run --no-update-lock-file "path:$client" -- --version)
[[ $version == 'inkroute 0.1.0' ]]
echo "Testing $input via $package/bin/inkroute"
python3 -B consumer/test_consumer.py "$package/bin/inkroute"
