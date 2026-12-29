package project

#Project & {
	name: "inkroute"
	kind: "rust-cli"
	cli: {
		binaryName: "inkroute"
	}
	coverage: {
		line: {
			fail: 80
		}
	}
	audit: {
		overrides: [{
			rule:          "rust-cli-package-true-requires-ci-build"
			severity:      "off"
			justification: "Standalone consumer: ci.build generates a monorepo workflow requiring tools/shaka. inkroute-validate.yml builds the locked flake on Linux and macOS using external Shaka instead."
		}]
	}
}
