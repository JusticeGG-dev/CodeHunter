import CoreFoundation
import CoreGraphics
import Foundation
import Vision

private struct Observation: Encodable {
    let line: String
    let confidence: Float
    let bounds: [Double]
}

private struct BridgeResult: Encodable {
    let observations: [Observation]
    let stageSeconds: [String: Double]
}

private func seconds() -> Double {
    return ProcessInfo.processInfo.systemUptime
}

private final class Bridge {
    let request = VNRecognizeTextRequest()
    let colorSpace = CGColorSpaceCreateDeviceRGB()

    init() {
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
    }

    func read(_ pixels: UnsafePointer<UInt8>, width: Int, height: Int) throws -> BridgeResult {
        var times: [String: Double] = [:]
        var start = seconds()
        guard let data = CFDataCreate(kCFAllocatorDefault, pixels, width * height * 3),
              let provider = CGDataProvider(data: data),
              let image = CGImage(
                width: width, height: height, bitsPerComponent: 8, bitsPerPixel: 24,
                bytesPerRow: width * 3, space: colorSpace,
                bitmapInfo: CGBitmapInfo(rawValue: CGImageAlphaInfo.none.rawValue),
                provider: provider, decode: nil, shouldInterpolate: false, intent: .defaultIntent
              ) else {
            throw CocoaError(.coderInvalidValue)
        }
        let handler = VNImageRequestHandler(cgImage: image, options: [:])
        times["graph_seconds"] = seconds() - start
        start = seconds()
        try handler.perform([request])
        times["perform_seconds"] = seconds() - start
        start = seconds()
        let observations = (request.results ?? []).compactMap { item -> Observation? in
            guard let best = item.topCandidates(1).first else {
                return nil
            }
            let line = best.string.split(whereSeparator: \.isWhitespace).joined(separator: " ")
            let box = item.boundingBox
            return line.isEmpty ? nil : Observation(line: line, confidence: best.confidence,
                bounds: [box.minX, box.minY, box.width, box.height])
        }
        times["collect_seconds"] = seconds() - start
        return BridgeResult(observations: observations, stageSeconds: times)
    }
}

@_cdecl("ch_vision_create")
public func create() -> UnsafeMutableRawPointer {
    return Unmanaged.passRetained(Bridge()).toOpaque()
}

@_cdecl("ch_vision_destroy")
public func destroy(_ handle: UnsafeMutableRawPointer) {
    Unmanaged<Bridge>.fromOpaque(handle).release()
}

@_cdecl("ch_vision_respond")
public func respond(_ handle: UnsafeMutableRawPointer, _ pixels: UnsafePointer<UInt8>,
                    _ width: Int32, _ height: Int32) -> UnsafeMutablePointer<CChar>? {
    return autoreleasepool {
        let bridge = Unmanaged<Bridge>.fromOpaque(handle).takeUnretainedValue()
        do {
            let response = try bridge.read(pixels, width: Int(width), height: Int(height))
            let data = try JSONEncoder().encode(response)
            return strdup(String(decoding: data, as: UTF8.self))
        } catch {
            return nil
        }
    }
}

@_cdecl("ch_vision_free")
public func releaseResponse(_ pointer: UnsafeMutablePointer<CChar>) {
    free(pointer)
}
