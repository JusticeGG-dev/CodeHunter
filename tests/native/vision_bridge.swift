import CoreFoundation
import CoreGraphics
import CoreVideo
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
    var pool: CVPixelBufferPool?
    var poolWidth: Int = 0
    var poolHeight: Int = 0

    private func pixelBuffer(width: Int, height: Int) -> CVPixelBuffer? {
        if pool == nil || poolWidth != width || poolHeight != height {
            let attrs: [String: Any] = [
                kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
                kCVPixelBufferWidthKey as String: width,
                kCVPixelBufferHeightKey as String: height,
                kCVPixelBufferIOSurfacePropertiesKey as String: [:],
            ]
            var newPool: CVPixelBufferPool?
            CVPixelBufferPoolCreate(kCFAllocatorDefault, nil, attrs as CFDictionary, &newPool)
            pool = newPool
            poolWidth = width
            poolHeight = height
        }
        guard let pool = pool else { return nil }
        var buffer: CVPixelBuffer?
        CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, pool, &buffer)
        return buffer
    }

    func read(_ pixels: UnsafePointer<UInt8>, width: Int, height: Int) throws -> BridgeResult {
        var times: [String: Double] = [:]
        var start = seconds()
        guard let buffer = pixelBuffer(width: width, height: height) else {
            throw CocoaError(.coderInvalidValue)
        }
        CVPixelBufferLockBaseAddress(buffer, [])
        if let base = CVPixelBufferGetBaseAddress(buffer) {
            let dstBytesPerRow = CVPixelBufferGetBytesPerRow(buffer)
            let dst = base.assumingMemoryBound(to: UInt8.self)
            let srcRowBytes = width * 3
            for y in 0..<height {
                let s = pixels.advanced(by: y * srcRowBytes)
                let d = dst.advanced(by: y * dstBytesPerRow)
                var sx = 0
                var dx = 0
                for _ in 0..<width {
                    d[dx] = s[sx + 2]
                    d[dx + 1] = s[sx + 1]
                    d[dx + 2] = s[sx]
                    d[dx + 3] = 255
                    sx += 3
                    dx += 4
                }
            }
        }
        CVPixelBufferUnlockBaseAddress(buffer, [])
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = false
        let handler = VNImageRequestHandler(cvPixelBuffer: buffer, options: [:])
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
