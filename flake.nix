# Standalone consumer facade. Shaka owns the Rust package flake in tools/inkroute.
{
  description = "Inkroute: local document recognition planning";

  inputs = {
    cli.url = "path:./tools/inkroute";
    shaka = {
      url = "https://flakehub.com/f/kolohelios/shaka/*.tar.gz";
      inputs.kolohelios-nix.follows = "cli/kolohelios-nix";
    };
  };

  outputs =
    { cli, shaka, ... }:
    {
      inherit (cli) packages apps formatter;
      devShells = builtins.mapAttrs (system: shells: {
        default = shells.default.overrideAttrs (old: {
          shellHook = (old.shellHook or "") + ''
            export PATH="${
              shaka.inputs.nixpkgs.lib.makeBinPath (
                with shaka.inputs.nixpkgs.legacyPackages.${system};
                [
                  shaka.packages.${system}.default
                  actionlint
                  shellcheck
                  taplo
                ]
              )
            }:$PATH"
          '';
        });
      }) cli.devShells;
    };
}
