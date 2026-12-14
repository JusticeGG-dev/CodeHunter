import Foundation

private func readExact(_ input: FileHandle, size: Int) throws -> Data? {
    guard var data = try input.read(upToCount: size), !data.isEmpty else { return nil }
    while data.count < size {
        guard let next = try input.read(upToCount: size - data.count), !next.isEmpty else {
            throw CocoaError(.fileReadCorruptFile)
        }
        data.append(next)
    }
    return data
}

@main
struct VisionPipe {
    static func main() throws {
        let input = FileHandle.standardInput
        let output = FileHandle.standardOutput
        let handle = create()
        defer { destroy(handle) }
        while true {
            var keepGoing = true
            try autoreleasepool {
                guard let header = try readExact(input, size: 8) else {
                    keepGoing = false
                    return
                }
                let width = header.withUnsafeBytes { $0.loadUnaligned(as: Int32.self).littleEndian }
                let height = header.withUnsafeBytes { $0.loadUnaligned(fromByteOffset: 4, as: Int32.self).littleEndian }
                guard (1...8192).contains(width), (1...8192).contains(height),
                      let data = try readExact(input, size: Int(width) * Int(height) * 3),
                      let response = data.withUnsafeBytes({
                          respond(handle, $0.bindMemory(to: UInt8.self).baseAddress!, width, height)
                      }) else {
                    throw CocoaError(.fileReadCorruptFile)
                }
                defer { releaseResponse(response) }
                try output.write(contentsOf: Data(bytes: response, count: strlen(response)))
                try output.write(contentsOf: [UInt8(10)])
            }
            if !keepGoing {
                break
            }
        }
    }
}
