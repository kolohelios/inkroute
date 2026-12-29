package repopolicy

#RepoPolicy & {
	defaultBranch: "main"
	merge: {
		rebase:              true
		merge:               false
		squash:              false
		deleteBranchOnMerge: true
		autoMerge:           true
	}
	issues: true
	// The standalone build uses the published Shaka package, not its source tree.
	handAuthoredWorkflows: ["inkroute-validate.yml"]
	branchProtection: {
		requiredChecks: ["Gate"]
		strictStatusChecks: false
		allowForcePush:     false
		allowDeletion:      false
	}
	rulesets: {
		requireDeletion:       true
		requireNonFastForward: true
		requireStatusChecks:   true
	}
	security: {
		dependabotAlerts: true
	}
}
