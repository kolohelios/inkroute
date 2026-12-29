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
    {
      self,
      cli,
      shaka,
      ...
    }:
    {
      inherit (cli) formatter;
      # Keep Shaka's build and tests; add distribution notices at the public boundary.
      packages = builtins.mapAttrs (
        _: packages:
        let
          default = packages.default.overrideAttrs (old: {
            postInstall = (old.postInstall or "") + ''
              docs="$out/share/doc/inkroute"
              install -Dm644 ${./LICENSE-MIT} "$docs/LICENSE-MIT"
              install -Dm644 ${./LICENSE-APACHE} "$docs/LICENSE-APACHE"
              install -Dm644 ${./THIRD_PARTY_NOTICES.txt} "$docs/THIRD_PARTY_NOTICES.txt"
            '';
          });
        in
        {
          inherit default;
          recognition = default.overrideAttrs (old: {
            pname = "inkroute-recognition";
            cargoBuildFeatures = (old.cargoBuildFeatures or [ ]) ++ [ "local-recognition" ];
            cargoCheckFeatures = (old.cargoCheckFeatures or [ ]) ++ [ "local-recognition" ];
          });
        }
      ) cli.packages;
      apps = builtins.mapAttrs (system: apps: {
        default = apps.default // {
          program = "${self.packages.${system}.default}/bin/inkroute";
        };
      }) cli.apps;
      devShells = builtins.mapAttrs (
        system: shells:
        let
          pkgs = shaka.inputs.nixpkgs.legacyPackages.${system};
        in
        {
          # PNG decoding belongs to the synthetic document test, not the CLI.
          document = pkgs.mkShellNoCC {
            packages = [ (pkgs.python3.withPackages (p: [ p.pillow ])) ];
          };
          # The launcher checks the native interpreter behind the test venv.
          revcity = pkgs.mkShellNoCC {
            packages = [ pkgs.python311 ];
          };
          # Wheel tag analysis only. Never install a guest runtime here.
          vm-audit = pkgs.mkShellNoCC {
            packages = [ (pkgs.python311.withPackages (p: [ p.packaging ])) ];
          };
          default = shells.default.overrideAttrs (old: {
            shellHook = (old.shellHook or "") + ''
              export PATH="${
                shaka.inputs.nixpkgs.lib.makeBinPath (
                  with shaka.inputs.nixpkgs.legacyPackages.${system};
                  [
                    # The locked dependency uses a per-PID Terraform schema; remove once isolated upstream.
                    (shaka.packages.${system}.default.overrideAttrs (_: {
                      dontUseCargoParallelTests = true;
                    }))
                    actionlint
                    shellcheck
                    taplo
                  ]
                )
              }:$PATH"
            '';
          });
        }
      ) cli.devShells;
    };
}
