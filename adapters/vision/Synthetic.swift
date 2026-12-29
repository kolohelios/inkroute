import CoreText
import Foundation

// Test executable only. Draw above the midpoint so a vertical flip is observable.
@main
struct Synthetic {
    static func main() throws {
        let width = 640, height = 256
        let header = Data([73, 78, 75, 49, 0, 0, 2, 128, 0, 0, 1, 0])
        var pixels = Data(repeating: 255, count: width * height)
        let blank = try Crop(frame: header + pixels)
        let box = try blank.bounds(CGRect(x: 0.25, y: 0.75, width: 0.5, height: 0.125))
        precondition(box == CGRect(x: 160, y: 32, width: 320, height: 32))
        let empty = try blank.recognize()
        precondition(empty.isEmpty)
        for invalid in [Data(), header, header + pixels + Data([0]),
                        Data("INK1".utf8) + Data(repeating: 255, count: 9)] {
            do {
                _ = try Crop(frame: invalid)
                fatalError("invalid frame accepted")
            } catch WorkerError.invalidFrame {}
        }
        do {
            _ = try reply([Reading(text: String(repeating: "é", count: 32768), box: box)])
            fatalError("oversized response accepted")
        } catch WorkerError.truncated {}

        pixels.withUnsafeMutableBytes { bytes in
            let ctx = CGContext(data: bytes.baseAddress, width: width, height: height,
                                bitsPerComponent: 8, bytesPerRow: width,
                                space: CGColorSpaceCreateDeviceGray(), bitmapInfo: 0)!
            let font = CTFontCreateWithName("Helvetica" as CFString, 48, nil)
            let label = NSAttributedString(string: "École de Montréal", attributes: [
                NSAttributedString.Key(kCTFontAttributeName as String): font
            ])
            ctx.textPosition = CGPoint(x: 36, y: 176)
            CTLineDraw(CTLineCreateWithAttributedString(label), ctx)
        }
        let readings = try Crop(frame: header + pixels).recognize()
        guard let label = readings.first(where: { !$0.text.isEmpty && $0.box.midY < 128 })
        else { fatalError("expected a reading above the midpoint") }
        // Simulate dense results at the wire boundary, independent of OS-specific
        // choices about how many detections to merge on a real page.
        let dense = Array(repeating: label, count: 32)
        _ = try reply(dense)
        do {
            _ = try reply(dense + [label])
            fatalError("dense crop accepted")
        } catch WorkerError.truncated {}
        // Pass the same grayscale bytes to the Rust host integration test.
        try FileHandle.standardOutput.write(contentsOf: pixels)
    }
}
