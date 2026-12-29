import CoreML
import Foundation
import Vision

enum WorkerError: Error {
    case invalidFrame, unavailable, truncated, invalidResult
}

struct Crop {
    static let maximum = 12 + 4 * 1024 * 1024
    let image: CGImage

    init(frame: Data) throws {
        guard frame.count <= Self.maximum, frame.count >= 13,
              frame.starts(with: "INK1".utf8) else { throw WorkerError.invalidFrame }
        let width = frame.dropFirst(4).prefix(4).reduce(0) { ($0 << 8) | Int($1) }
        let height = frame.dropFirst(8).prefix(4).reduce(0) { ($0 << 8) | Int($1) }
        let (count, overflow) = width.multipliedReportingOverflow(by: height)
        guard !overflow, count == frame.count - 12,
              let provider = CGDataProvider(data: Data(frame.dropFirst(12)) as CFData),
              let image = CGImage(width: width, height: height, bitsPerComponent: 8,
                                  bitsPerPixel: 8, bytesPerRow: width,
                                  space: CGColorSpaceCreateDeviceGray(),
                                  bitmapInfo: [], provider: provider, decode: nil,
                                  shouldInterpolate: false, intent: .defaultIntent)
        else { throw WorkerError.invalidFrame }
        self.image = image
    }

    // Vision reports normalized lower-left coordinates. Keep crop-local, top-left
    // pixel geometry internally; the v1 transport only carries text.
    func bounds(_ box: CGRect) throws -> CGRect {
        let width = CGFloat(image.width), height = CGFloat(image.height)
        let rect = CGRect(x: box.minX * width, y: (1 - box.maxY) * height,
                          width: box.width * width, height: box.height * height)
            .intersection(CGRect(x: 0, y: 0, width: width, height: height))
        guard !rect.isEmpty else { throw WorkerError.invalidResult }
        return rect
    }

    func recognize() throws -> [Reading] {
        guard #available(macOS 14, *) else { throw WorkerError.unavailable }
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        request.automaticallyDetectsLanguage = true
        // Hosted Macs may not provide a GPU or Neural Engine.
        for (stage, devices) in try request.supportedComputeStageDevices {
            let cpu = devices.first { device in
                if case .cpu = device { return true }
                return false
            }
            guard let cpu else { throw WorkerError.unavailable }
            request.setComputeDevice(cpu, for: stage)
        }
        let handler = VNImageRequestHandler(cgImage: image, orientation: .up, options: [:])
        try handler.perform([request])
        guard let observations = request.results else { throw WorkerError.invalidResult }
        guard observations.count <= maxReadings else { throw WorkerError.truncated }
        return try observations.map { observation in
            guard let candidate = observation.topCandidates(1).first,
                  !candidate.string.isEmpty else { throw WorkerError.invalidResult }
            return Reading(text: candidate.string, box: try bounds(observation.boundingBox))
        }
    }
}

struct Reading {
    let text: String
    let box: CGRect
}

// This is a local safety limit, not a claim about Vision's internal limits.
private let maxReadings = 32

func reply(_ readings: [Reading]) throws -> Data {
    guard readings.count <= maxReadings else { throw WorkerError.truncated }
    struct Reply: Encodable {
        let version = 1
        let text: String
    }
    let data = try JSONEncoder().encode(Reply(text: readings.map(\.text).joined(separator: "\n")))
    guard data.count <= 65536 else { throw WorkerError.truncated }
    return data
}
