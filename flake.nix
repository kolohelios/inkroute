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
    let
      documentPython = pkgs: pkgs.python3.withPackages (p: [ p.pillow ]);
      installNotices = ''
        docs="$out/share/doc/inkroute"
        install -Dm644 ${./LICENSE-MIT} "$docs/LICENSE-MIT"
        install -Dm644 ${./LICENSE-APACHE} "$docs/LICENSE-APACHE"
        install -Dm644 ${./THIRD_PARTY_NOTICES.txt} "$docs/THIRD_PARTY_NOTICES.txt"
      '';
    in
    {
      inherit (cli) formatter;
      # Keep Shaka's build and tests; add distribution notices at the public boundary.
      packages = builtins.mapAttrs (
        system: packages:
        let
          pkgs = shaka.inputs.nixpkgs.legacyPackages.${system};
          default = packages.default.overrideAttrs (old: {
            postInstall = (old.postInstall or "") + installNotices;
          });
          recognition = default.overrideAttrs (old: {
            pname = "inkroute-recognition";
            cargoBuildFeatures = (old.cargoBuildFeatures or [ ]) ++ [ "local-recognition" ];
            cargoCheckFeatures = (old.cargoCheckFeatures or [ ]) ++ [ "local-recognition" ];
          });
          # Byte-for-byte reference files used by runtime_pin.py, not a worker runtime.
          revcityVerifierFiles = [
            "runtime_pin.py"
            "inkroute-revcity"
            "revcity.sb"
            "macos-arm64.txt"
            "worker.py"
          ];
        in
        {
          inherit default recognition;
          draft = default.overrideAttrs (old: {
            pname = "inkroute-draft";
            meta = (old.meta or { }) // { mainProgram = "inkroute"; };
            cargoBuildFeatures = (old.cargoBuildFeatures or [ ]) ++ [ "draft-cli" ];
            cargoCheckFeatures = (old.cargoCheckFeatures or [ ]) ++ [ "draft-cli" ];
            # Pin paths at build time. Never discover helpers via argv[0], PATH or cwd.
            preBuild = (old.preBuild or "") + ''
              export INKROUTE_DRAFT_ROOT="$out"
              export INKROUTE_DRAFT_PYTHON="${pkgs.python311.interpreter}"
            '';
            postInstall = (old.postInstall or "") + ''
              mkdir -p "$out/libexec" "$out/lib/inkroute/adapters/revcity"
              mv "$out/bin/inkroute-recognize" "$out/libexec/inkroute-recognize"
              mkdir -p "$out/libexec/trocr"
              install -m644 ${./adapters/trocr/worker.py} "$out/libexec/trocr/worker.py"
              install -m644 ${./adapters/trocr/aps.py} "$out/libexec/trocr/aps.py"
              ${builtins.concatStringsSep "\n" (
                map (file: ''
                  install -m644 ${./adapters/revcity + "/${file}"} "$out/lib/inkroute/adapters/revcity/${file}"
                '') revcityVerifierFiles
              )}
            '';
          });
        }
      ) cli.packages;
      apps = builtins.mapAttrs (system: apps: {
        default = apps.default // {
          program = "${self.packages.${system}.default}/bin/inkroute";
        };
        draft = {
          type = "app";
          program = "${self.packages.${system}.draft}/bin/inkroute";
        };
      }) cli.apps;
      devShells = builtins.mapAttrs (
        system: shells:
        let
          pkgs = shaka.inputs.nixpkgs.legacyPackages.${system};
        in
        {
          # Pillow renders fixtures and serves as an independent decoder in tests.
          document = pkgs.mkShellNoCC {
            packages = [ (documentPython pkgs) ];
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
