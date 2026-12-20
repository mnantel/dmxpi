import Foundation
import Network

protocol NetLinkDelegate: AnyObject {
    func netStateChanged()
    func netDevicesChanged()
    func netReceived(_ msg: [String: Any])
    /// A command could not be delivered: the network way has just gone. The body is handed
    /// back so it can go out another way.
    func netFailed(_ body: Data)
}

/// The same conversation as BLELink, over the network: the controller's HTTP API.
///
/// Commands are POSTed to /api/cmd and their replies handed back as they come. State changes,
/// which the controller pushes over Bluetooth, are fetched here with a long poll of /api/state
/// and handed on in the same shape. Controllers are found by Bonjour (`_dmxpi._tcp`, with the
/// host name in the TXT record), reached at an address the user types, or reached at the
/// addresses a controller gives for itself over Bluetooth. While a controller is wanted and
/// cannot be reached, this keeps trying quietly.
final class NetLink {
    struct Device {
        let host: String
        var name: String
        var id: String { "net:" + host }
    }

    weak var delegate: NetLinkDelegate?
    private(set) var connected = false
    private(set) var name = ""
    private(set) var controllerID: String?      // which controller answered, from its greeting
    private(set) var host: String?              // the address that answered
    var wanted: Bool { !hosts.isEmpty }
    var token = ""                              // proof of the PIN, when the controller has one
    var devices: [Device] { found.values.sorted { $0.name < $1.name } }

    private static let lastKey = "dmxpi.net.host", idKey = "dmxpi.net.id"
    private var hosts: [String] = []            // where the wanted controller might be
    private var expect: String?                 // ...and its identity, when known: nothing else will do
    private var turn = 0
    private var found: [String: Device] = [:]
    private var browser: NWBrowser?
    private var rev = -1
    private var generation = 0                  // bumped on every change of plan: stale replies are dropped
    private var misses = 0
    private let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 40
        c.waitsForConnectivity = false
        c.httpMaximumConnectionsPerHost = 6
        return URLSession(configuration: c)
    }()

    func start() {
        browse()
        // Launch argument "-host 192.168.1.40" goes straight to a controller, for testing in the simulator.
        if let given = UserDefaults.standard.string(forKey: "host") { want([given], id: nil) }
        else if let last = UserDefaults.standard.string(forKey: Self.lastKey) {
            want([last], id: UserDefaults.standard.string(forKey: Self.idKey))
        }
    }

    // MARK: - finding controllers

    private func browse() {
        let b = NWBrowser(for: .bonjourWithTXTRecord(type: "_dmxpi._tcp", domain: nil), using: .tcp)
        b.browseResultsChangedHandler = { [weak self] results, _ in
            var seen: [String: Device] = [:]
            for r in results {
                guard case let .service(name, _, _, _) = r.endpoint else { continue }
                var host = ""
                if case let .bonjour(txt) = r.metadata { host = txt["host"] ?? "" }
                if host.isEmpty { continue }
                seen[host] = Device(host: host, name: name)
            }
            DispatchQueue.main.async {
                self?.found = seen
                self?.delegate?.netDevicesChanged()
            }
        }
        b.start(queue: .main)
        browser = b
    }

    // MARK: - the link

    private static func clean(_ raw: String) -> String {
        raw.trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: "http://", with: "").trimmingCharacters(in: CharacterSet(charactersIn: "/"))
    }

    /// Reach for a controller at any of these addresses. With an id, only that controller will do.
    /// Asking again for the one already in hand changes nothing.
    func want(_ candidates: [String], id: String?) {
        var list: [String] = []
        for h in candidates.map(Self.clean) where !h.isEmpty && URL(string: "http://\(h)/api/cmd") != nil && !list.contains(h) { list.append(h) }
        guard !list.isEmpty else { return }
        if connected, let host, list.contains(host), id == nil || id == controllerID {
            hosts = list
            expect = id ?? expect
            return
        }
        if !connected, list == hosts, id == expect { return }       // already trying exactly this
        generation += 1
        hosts = list
        expect = id
        turn = 0
        connected = false
        controllerID = nil
        host = nil
        rev = -1
        misses = 0
        name = found[list[0]]?.name ?? list[0]
        delegate?.netStateChanged()
        probe(generation)
    }

    /// Stop reaching for a controller. With forget, it is not come back to at the next launch.
    func drop(forget: Bool) {
        generation += 1
        hosts = []
        expect = nil
        connected = false
        controllerID = nil
        host = nil
        token = ""
        if forget {
            UserDefaults.standard.removeObject(forKey: Self.lastKey)
            UserDefaults.standard.removeObject(forKey: Self.idKey)
        }
        delegate?.netStateChanged()
    }

    /// The network way has stopped working: say so now, and keep trying to get it back.
    func lost() {
        guard connected else { return }
        generation += 1
        connected = false
        rev = -1
        delegate?.netStateChanged()
        let gen = generation
        DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in self?.probe(gen) }
    }

    private func request(_ path: String, at h: String? = nil) -> URLRequest? {
        guard let h = h ?? host, let url = URL(string: "http://\(h)\(path)") else { return nil }
        return URLRequest(url: url)
    }

    /// Says hello at each address in turn until the wanted controller answers; then the link is up.
    private func probe(_ gen: Int) {
        guard gen == generation, !hosts.isEmpty else { return }
        let h = hosts[turn % hosts.count]
        turn += 1
        guard var req = request("/api/cmd", at: h) else { return }
        req.httpMethod = "POST"
        req.timeoutInterval = 3
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try? JSONSerialization.data(withJSONObject: ["op": "hello"])
        session.dataTask(with: req) { [weak self] data, _, _ in
            let reply = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            DispatchQueue.main.async {
                guard let self, gen == self.generation else { return }
                let id = reply?["controller"] as? String ?? reply?["id"] as? String
                guard let reply, reply["ok"] as? Bool == true, self.expect == nil || id == self.expect else {
                    // not there, or some other controller at that address: on to the next, unhurried
                    let wait = self.turn % self.hosts.count == 0 ? 3.0 : 0.2
                    DispatchQueue.main.asyncAfter(deadline: .now() + wait) { self.probe(gen) }
                    return
                }
                self.name = reply["name"] as? String ?? h
                self.controllerID = id
                self.host = h
                self.connected = true
                self.misses = 0
                UserDefaults.standard.set(h, forKey: Self.lastKey)
                UserDefaults.standard.set(id, forKey: Self.idKey)
                self.delegate?.netStateChanged()
                self.poll(gen)
            }
        }.resume()
    }

    private func poll(_ gen: Int) {
        guard gen == generation, connected, var req = request("/api/state?rev=\(rev)") else { return }
        req.setValue(token, forHTTPHeaderField: "X-Dmxpi-Token")
        session.dataTask(with: req) { [weak self] data, response, _ in
            let code = (response as? HTTPURLResponse)?.statusCode ?? 0
            let state = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            DispatchQueue.main.async {
                guard let self, gen == self.generation else { return }
                if code == 200, let state, let r = state["rev"] as? Int {
                    self.misses = 0
                    if r != self.rev {
                        self.rev = r
                        self.delegate?.netReceived(["ev": "state", "state": state])
                    }
                    self.poll(gen)
                } else if code == 401 {     // locked: the page asks for the PIN; look again shortly
                    self.misses = 0
                    DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { self.poll(gen) }
                } else {
                    self.misses += 1
                    if self.misses >= 2 { self.lost() }
                    else { DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.poll(gen) } }
                }
            }
        }.resume()
    }

    /// One JSON command; its reply comes back through the delegate, as over Bluetooth.
    func send(_ body: Data) {
        let gen = generation
        guard connected, var req = request("/api/cmd"),
              var msg = try? JSONSerialization.jsonObject(with: body) as? [String: Any] else {
            delegate?.netFailed(body)
            return
        }
        msg["token"] = token
        req.httpMethod = "POST"
        req.timeoutInterval = 45        // some commands are slow by nature (joining Wi-Fi, a scan)
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try? JSONSerialization.data(withJSONObject: msg)
        session.dataTask(with: req) { [weak self] data, _, error in
            let reply = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            DispatchQueue.main.async {
                guard let self else { return }
                guard let reply else {
                    // nothing came back: if that is the network's doing, this way is gone
                    if gen == self.generation, let e = error as? URLError, e.code != .timedOut {
                        self.lost()
                        self.delegate?.netFailed(body)
                    }
                    return
                }
                guard gen == self.generation else { return }
                if let t = reply["token"] as? String, !t.isEmpty { self.token = t }   // the PIN was accepted
                if let st = reply["state"] as? [String: Any], let r = st["rev"] as? Int { self.rev = r }
                self.delegate?.netReceived(reply)
            }
        }.resume()
    }

    /// Hand the controller a signed build. The answer is nil on success, else what went wrong.
    func update(_ blob: Data, signature: String, done: @escaping (String?) -> Void) {
        guard connected, var req = request("/api/update") else { return done("not connected") }
        req.httpMethod = "POST"
        req.timeoutInterval = 120
        req.setValue("application/octet-stream", forHTTPHeaderField: "Content-Type")
        req.setValue(signature, forHTTPHeaderField: "X-Dmxpi-Sig")
        req.setValue(token, forHTTPHeaderField: "X-Dmxpi-Token")
        session.uploadTask(with: req, from: blob) { data, _, error in
            let reply = data.flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] }
            DispatchQueue.main.async {
                if reply?["ok"] as? Bool == true { done(nil) }
                else { done(reply?["err"] as? String ?? error?.localizedDescription ?? "transfer failed") }
            }
        }.resume()
    }
}
