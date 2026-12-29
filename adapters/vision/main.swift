import Foundation

guard CommandLine.arguments.dropFirst().elementsEqual(["--inkroute-worker-v1"]) else { exit(2) }
do {
    var frame = Data()
    while let chunk = try FileHandle.standardInput.read(upToCount: Crop.maximum + 1 - frame.count),
          !chunk.isEmpty {
        frame.append(chunk)
        guard frame.count <= Crop.maximum else { throw WorkerError.invalidFrame }
    }
    let readings = try Crop(frame: frame).recognize()
    try FileHandle.standardOutput.write(contentsOf: reply(readings))
} catch WorkerError.invalidFrame {
    exit(2)
} catch WorkerError.unavailable {
    exit(3)
} catch WorkerError.truncated {
    exit(4)
} catch {
    // Never echo pixels, candidates or native diagnostics.
    exit(1)
}
