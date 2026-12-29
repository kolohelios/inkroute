import Foundation
import Virtualization

// The runner starts this probe in a private, disposable working directory.
func validate(_ label: String, _ config: VZVirtualMachineConfiguration, expectValid: Bool?) -> Bool {
    let rejection: NSError?
    do {
        try config.validate()
        rejection = nil
    } catch {
        rejection = error as NSError
    }
    // Localized framework errors can include fixture paths.
    let outcome = rejection.map { "rejected (\($0.domain) code \($0.code))" } ?? "accepted"
    if let expectValid {
        let passed = (rejection == nil) == expectValid
        print("\(label): \(passed ? "PASS" : "FAIL") — \(outcome)")
        return passed
    }
    print("\(label) (observation): \(outcome)")
    return true
}

func probe() throws -> Bool {
    let kernel = URL(fileURLWithPath: "empty-kernel")
    let root = URL(fileURLWithPath: "zero-root.raw")
    try Data().write(to: kernel, options: .withoutOverwriting)
    try Data(count: 1 << 20).write(to: root, options: .withoutOverwriting)
    try FileManager.default.setAttributes([.posixPermissions: 0o400], ofItemAtPath: root.path)

    let disk = try VZDiskImageStorageDeviceAttachment(url: root, readOnly: true)
    let config = VZVirtualMachineConfiguration()
    config.bootLoader = VZLinuxBootLoader(kernelURL: kernel)
    config.cpuCount = 2
    config.memorySize = 2 << 30
    config.storageDevices = [VZVirtioBlockDeviceConfiguration(attachment: disk)]
    config.networkDevices = []
    config.directorySharingDevices = []
    config.socketDevices = [VZVirtioSocketDeviceConfiguration()]

    guard validate("Baseline (2 CPUs, 2 GiB, empty kernel, read-only zero disk, virtio socket)",
                   config, expectValid: true) else { return false }
    config.cpuCount = 0
    let cpu = validate("Zero CPUs", config, expectValid: false)
    config.cpuCount = 2
    config.memorySize = 0
    let memory = validate("Zero RAM", config, expectValid: false)
    config.memorySize = 2 << 30
    config.bootLoader = VZLinuxBootLoader(kernelURL: URL(fileURLWithPath: "missing-kernel"))
    _ = validate("Missing kernel", config, expectValid: nil)
    return cpu && memory
}

guard CommandLine.arguments.count == 1 else {
    print("FAIL: the probe takes no arguments")
    exit(2)
}
guard VZVirtualMachine.isSupported else {
    print("FAIL: Virtualization.framework reports virtualization is unsupported on this host")
    exit(1)
}
do {
    exit(try probe() ? 0 : 1)
} catch {
    let error = error as NSError
    print("FAIL: fixture setup (\(error.domain) code \(error.code))")
    exit(1)
}
