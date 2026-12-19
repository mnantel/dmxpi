import CryptoKit
import Foundation

/// The fixture library: signed data describing lights and fog machines, downloaded so that
/// new fixtures don't need a new version of the app. The app ships with a copy, keeps the
/// newest one it has seen, and only accepts data signed with the project's key.
final class Library {
    static let source = URL(string: "https://wtfisthismat.com/dmxpi/fixtures-v1.json")!
    private static let magic = Data("dmxpi-library\0".utf8)
    private static let format = 1

    private let publicKey: Data
    private let cache: URL
    private(set) var serial = 0
    private(set) var fixtures: [Any] = []
    var onChange: (() -> Void)?

    init(publicKeyHex: String) {
        publicKey = Data(hex: publicKeyHex)
        let dir = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        cache = dir.appendingPathComponent("fixtures-v1.json")
        for url in [Bundle.main.url(forResource: "library", withExtension: "json"), cache] {
            if let url, let data = try? Data(contentsOf: url) { _ = adopt(data) }
        }
    }

    /// Takes the library in `data` if its signature is good and it is newer than what we have.
    private func adopt(_ data: Data) -> Bool {
        guard let envelope = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let body = envelope["body"] as? String, let sigHex = envelope["sig"] as? String,
              let key = try? Curve25519.Signing.PublicKey(rawRepresentation: publicKey) else { return false }
        let bodyData = Data(body.utf8)
        guard key.isValidSignature(Data(hex: sigHex), for: Library.magic + Data(SHA256.hash(data: bodyData))),
              let parsed = try? JSONSerialization.jsonObject(with: bodyData) as? [String: Any],
              parsed["format"] as? Int == Library.format,
              let newSerial = parsed["serial"] as? Int, newSerial > serial,
              let list = parsed["fixtures"] as? [Any] else { return false }
        serial = newSerial
        fixtures = list
        return true
    }

    /// Looks for a newer library online. Quietly does nothing when there is no connection.
    func refresh() {
        var request = URLRequest(url: Library.source, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15)
        request.httpShouldHandleCookies = false
        URLSession.shared.dataTask(with: request) { [weak self] data, response, _ in
            guard let data, (response as? HTTPURLResponse)?.statusCode == 200, data.count < 8_000_000 else { return }
            DispatchQueue.main.async {
                guard let self, self.adopt(data) else { return }
                try? data.write(to: self.cache, options: .atomic)
                self.onChange?()
            }
        }.resume()
    }
}

private extension Data {
    init(hex: String) {
        var bytes = [UInt8]()
        var index = hex.startIndex
        while let next = hex.index(index, offsetBy: 2, limitedBy: hex.endIndex), let byte = UInt8(hex[index..<next], radix: 16) {
            bytes.append(byte)
            index = next
        }
        self.init(bytes)
    }
}
