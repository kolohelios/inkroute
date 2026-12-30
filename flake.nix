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
          # Keep the example out of both public Rust packages and their runtime closures.
          draftTools = recognition.overrideAttrs (old: {
            pname = "inkroute-draft-tools";
            cargoBuildFeatures = old.cargoBuildFeatures ++ [ "draft-png" ];
            cargoCheckFeatures = old.cargoCheckFeatures ++ [ "draft-png" ];
            outputs = [
              "out"
              "layout"
            ];
            cargoBuildFlags = (old.cargoBuildFlags or [ ]) ++ [
              "--bins"
              "--example"
              "evaluate"
            ];
            postInstall = (old.postInstall or "") + ''
              install -Dm755 "target/${pkgs.stdenv.targetPlatform.rust.cargoShortTarget}/$cargoBuildType/examples/evaluate" \
                "$layout/libexec/inkroute-draft-layout"
            '';
          });
          launcher = pkgs.writeText "inkroute-draft-launcher" ''
            #!${pkgs.python3.interpreter} -IBS
            import os
            import sys

            planner = "${recognition}/bin/inkroute"
            if sys.argv[1:2] != ["draft"]:
                os.execv(planner, ["inkroute", *sys.argv[1:]])

            # Skip Nix's sitecustomize (which honors NIX_PYTHONPATH even with -I).
            sys.path.insert(0, "@consumerRoot@")
            from consumer.draft_cli import main

            raise SystemExit(main(
                sys.argv[2:],
                planner=planner,
                layout="${draftTools.layout}/libexec/inkroute-draft-layout",
                recognizer="${recognition}/bin/inkroute-recognize",
            ))
          '';
          consumerModules = [
            "document"
            "draft"
            "draft_permit"
            "permit"
            "host"
            "runtime"
            "draft_cli"
            "deskew"
            "script"
          ];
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
          draft = pkgs.runCommand "inkroute-draft" { meta.mainProgram = "inkroute"; } ''
            mkdir -p "$out/bin" "$out/lib/inkroute/consumer"
            ${builtins.concatStringsSep "\n" (
              map (module: ''
                install -m644 ${./consumer + "/${module}.py"} "$out/lib/inkroute/consumer/${module}.py"
              '') consumerModules
            )}
            touch "$out/lib/inkroute/consumer/__init__.py"
            mkdir -p "$out/lib/inkroute/adapters/revcity"
            ${builtins.concatStringsSep "\n" (
              map (file: ''
                install -m644 ${./adapters/revcity + "/${file}"} "$out/lib/inkroute/adapters/revcity/${file}"
              '') revcityVerifierFiles
            )}
            substitute ${launcher} "$out/bin/inkroute" --replace-fail '@consumerRoot@' "$out/lib/inkroute"
            chmod 755 "$out/bin/inkroute"
            ${installNotices}
          '';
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
