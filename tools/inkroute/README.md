# Inkroute CLI

From the [repository root](../../README.md):

```sh
nix run . -- plan < tools/inkroute/examples/sections.json
nix develop --command cargo test --locked --manifest-path tools/inkroute/Cargo.toml
```

The [example](examples/sections.json) routes print to Apple Vision and a cursive
line to RevCity. It requests both readings for an uncertain line and asks for
finer sections for a table. Remove `revcity` from `available` to see how missing
engines are handled. The list is a caller declaration, not a host probe.

Only planning is implemented. See [SPEC.md](SPEC.md) for the request and response
contract, privacy rules, evaluation criteria and follow-up PRs.
