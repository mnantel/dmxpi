import UIKit
import WebKit

/// Connects the bundled web UI to the controller, and pushes the bundled
/// controller build to a Pi that is out of date.
///
/// Page -> app   window.webkit.messageHandlers.dmxpi.postMessage({t: ...})
///   ready                 page loaded: send it the current link state
///   cmd {body}            forward a JSON command to the controller
///   connect {id}          connect to a discovered controller; "net:<host>" is one on the network
///   forget                forget the remembered controller, show the list
///   reconnect             the controller stopped answering: drop the link and find it again
///   update                push controller.tgz to the controller
///   open {url}            open a link in Safari
/// App -> page   window.dmxpiNative({t: ...})
///   link {state, name} · devices {list} · msg {body} · update {phase, sent, total, err}
///   library {serial, fixtures} · scenes {serial, scenes}   the libraries (bundled, or newer downloaded ones)
///
/// There are two ways to a controller, and the page is not told which is in use. Bluetooth needs
/// no network at all; the network is faster and reaches further. Whichever the user first reaches
/// a controller by, the other is found without asking: over Bluetooth the controller says what
/// its addresses are, and the network is tried there; over the network, a Bluetooth link to the
/// same controller is kept as the way back. The network is used whenever it works, and when it
/// stops, the conversation carries on over Bluetooth, a command that was on its way included.
final class Bridge: NSObject, WKScriptMessageHandler, BLELinkDelegate, NetLinkDelegate {
    let webView: WKWebView
    private let link = BLELink()
    private let net = NetLink()
    private var choice: String {            // how the user last picked a controller: "ble" or "net"
        get { UserDefaults.standard.string(forKey: "dmxpi.choice") ?? "ble" }
        set { UserDefaults.standard.set(newValue, forKey: "dmxpi.choice") }
    }
    private var nearID: String?             // which controller the Bluetooth link is to, once it has said
    private var lastLink = ""               // what the page was last told, so it is told only of changes
    private var wasNet = false

    /// The network way is good, and it is to the controller the user means.
    private var netOK: Bool { net.connected && (choice == "net" || (nearID != nil && net.controllerID == nearID)) }
    /// Likewise for Bluetooth.
    private var nearOK: Bool { link.state == .connected && (choice == "ble" || (nearID != nil && nearID == net.controllerID)) }
    private var bundleMeta: [String: Any] = [:]
    private var library: Library?
    private var sceneLibrary: Library?

    // update in progress
    private var updating = false
    private var updateTotal = 0
    private var updateWatchdog: Timer?

    override init() {
        let config = WKWebViewConfiguration()
        if let url = Bundle.main.url(forResource: "controller", withExtension: "json"),
           let data = try? Data(contentsOf: url),
           let meta = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            bundleMeta = meta
        }
        var info: [String: Any] = ["bundle": ["version": bundleMeta["version"] as? String ?? "0"]]
        if let url = Bundle.main.url(forResource: "demo", withExtension: "json"), let data = try? Data(contentsOf: url),
           let demo = try? JSONSerialization.jsonObject(with: data) {
            info["demo"] = demo   // lets the page run without a controller (see "demo" in index.html)
            // Launch argument "-demo scenes,ocean" opens straight into the demo, for screenshots.
            if let auto = UserDefaults.standard.string(forKey: "demo") { info["autodemo"] = auto }
        }
        let infoJSON = (try? JSONSerialization.data(withJSONObject: info)).flatMap { String(data: $0, encoding: .utf8) } ?? "{}"
        config.userContentController.addUserScript(
            WKUserScript(source: "window.DMXPI_NATIVE = \(infoJSON);", injectionTime: .atDocumentStart, forMainFrameOnly: true))
        webView = WKWebView(frame: .zero, configuration: config)
        super.init()

        config.userContentController.add(self, name: "dmxpi")
        webView.isOpaque = false
        webView.backgroundColor = UIColor(red: 0.047, green: 0.047, blue: 0.063, alpha: 1)
        webView.scrollView.backgroundColor = webView.backgroundColor
        webView.scrollView.bounces = false
        webView.scrollView.contentInsetAdjustmentBehavior = .never
        #if DEBUG
        if #available(iOS 16.4, *) { webView.isInspectable = true }
        #endif
        if let page = Bundle.main.url(forResource: "index", withExtension: "html") {
            webView.loadFileURL(page, allowingReadAccessTo: page.deletingLastPathComponent())
        }
        let lib = Library(.fixtures, publicKeyHex: bundleMeta["pub"] as? String ?? "")
        lib.onChange = { [weak self] in self?.emitLibrary() }
        library = lib
        let scenes = Library(.scenes, publicKeyHex: bundleMeta["pub"] as? String ?? "")
        scenes.onChange = { [weak self] in self?.emitLibrary() }
        sceneLibrary = scenes
        link.delegate = self
        link.start()
        net.delegate = self
        if UserDefaults.standard.string(forKey: "host") != nil { choice = "net" }   // the simulator's "-host" launch argument
        net.start()
    }

    // MARK: - page -> app

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let m = message.body as? [String: Any], let t = m["t"] as? String else { return }
        switch t {
        case "ready":
            emitLink()
            emitDevices()
            emitLibrary()
            library?.refresh()
            sceneLibrary?.refresh()
        case "cmd":
            if let body = m["body"] as? [String: Any], let data = try? JSONSerialization.data(withJSONObject: body) {
                if netOK { net.send(data) } else { link.send(kind: BLELink.kindJSON, body: data) }
            }
        case "connect":
            guard let id = m["id"] as? String else { break }
            if id.hasPrefix("net:") {
                choice = "net"
                net.drop(forget: true)
                net.want([String(id.dropFirst(4))], id: nil)
            } else if let uuid = UUID(uuidString: id) {
                choice = "ble"
                nearID = nil
                net.drop(forget: true)          // until this controller says where it is
                link.connect(id: uuid)
            }
            route()
        case "forget":
            choice = "ble"
            nearID = nil
            net.drop(forget: true)
            link.forget()
            route()
        case "reconnect":
            if updating { break }               // never drop the link in the middle of an update
            if netOK { net.lost(); route() } else { link.reconnect() }
        case "update":
            startUpdate()
        case "awake":       // the Live screen is up: the phone must not go to sleep in the middle of a set
            UIApplication.shared.isIdleTimerDisabled = (m["on"] as? Bool) ?? false
        case "share":       // a file made on the page: a backup, a fixture, a scene
            guard let text = m["text"] as? String, let name = m["name"] as? String else { break }
            share(name: name, text: text)
        case "open":
            if let url = (m["url"] as? String).flatMap(URL.init(string:)), url.scheme == "http" || url.scheme == "https" {
                UIApplication.shared.open(url)
            }
        default:
            break
        }
    }

    private func share(name: String, text: String) {
        let safe = String(name.map { $0.isLetter || $0.isNumber || "-_. ".contains($0) ? $0 : "-" }.prefix(80))
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(safe.hasPrefix(".") ? "dmxpi.json" : safe)
        guard (try? Data(text.utf8).write(to: url, options: .atomic)) != nil,
              var top = webView.window?.rootViewController else { return }
        while let next = top.presentedViewController { top = next }
        let sheet = UIActivityViewController(activityItems: [url], applicationActivities: nil)
        sheet.popoverPresentationController?.sourceView = webView          // iPad: it hangs off something
        sheet.popoverPresentationController?.sourceRect = CGRect(x: webView.bounds.midX, y: webView.bounds.midY, width: 0, height: 0)
        sheet.popoverPresentationController?.permittedArrowDirections = []
        top.present(sheet, animated: true)
    }

    // MARK: - app -> page

    private func emit(_ object: [String: Any]) {
        guard let data = try? JSONSerialization.data(withJSONObject: object),
              let json = String(data: data, encoding: .utf8) else { return }
        webView.evaluateJavaScript("window.dmxpiNative && window.dmxpiNative(\(json));", completionHandler: nil)
    }

    private func emitLibrary() {
        if let library { emit(["t": "library", "serial": library.serial, "fixtures": library.items]) }
        if let sceneLibrary { emit(["t": "scenes", "serial": sceneLibrary.serial, "scenes": sceneLibrary.items]) }
    }

    /// Tell the page where the link stands, if that has changed. It hears "connected" while either
    /// way works, and is not told which.
    private func route() {
        let up = netOK || nearOK
        let viaNet = netOK
        let state = up ? "connected" : (choice == "net" && net.wanted ? "connecting" : link.state.rawValue)
        let name = viaNet ? net.name : (choice == "net" && !nearOK ? net.name : link.name)
        let said = state + "|" + name
        if said != lastLink {
            lastLink = said
            emit(["t": "link", "state": state, "name": name])
        }
        if up, viaNet != wasNet, !viaNet {
            // back on Bluetooth: it only speaks of changes, so ask where things stand
            sendCommand(["op": "get", "id": "app-sync"])
        }
        if up { emit(["t": "via", "via": viaNet ? "net" : "ble"]) }
        wasNet = viaNet
    }

    private func emitLink() {
        lastLink = ""
        route()
    }

    private func emitDevices() {
        let near: [[String: Any]] = link.devices.map { ["id": $0.id.uuidString, "name": $0.name, "rssi": $0.rssi] }
        let onNet: [[String: Any]] = net.devices.map { ["id": $0.id, "name": $0.name, "net": true, "host": $0.host] }
        emit(["t": "devices", "list": onNet + near])
    }

    func linkStateChanged(_ state: BLELink.State, name: String) {
        if state == .connected {
            sendCommand(["op": "hello", "id": "app-who"])       // which controller is this, and where is it?
        } else {
            nearID = nil
            if updating, !netOK { finishUpdate(error: "connection lost") }
        }
        route()
    }

    func linkDevicesChanged(_ devices: [BLELink.Device]) { emitDevices() }

    func netStateChanged() { route() }

    func netDevicesChanged() { emitDevices() }

    func netReceived(_ msg: [String: Any]) {
        if netOK { emit(["t": "msg", "body": msg]) }
    }

    func netFailed(_ body: Data) {
        route()
        if nearOK { link.send(kind: BLELink.kindJSON, body: body) }     // the command goes the other way instead
    }

    /// What a controller says of itself over Bluetooth: who it is, where it is on the network,
    /// and (once the PIN has been given) what proves it there too.
    private func learn(_ msg: [String: Any]) {
        if let t = msg["token"] as? String, !t.isEmpty { net.token = t }
        guard let state = msg["state"] as? [String: Any], let where_ = state["net"] as? [String: Any] else { return }
        var hosts = (where_["ips"] as? [[String: Any]] ?? []).compactMap { $0["ip"] as? String }
        if let h = where_["host"] as? String { hosts.append(h) }
        if choice == "ble", let id = nearID, !hosts.isEmpty { net.want(hosts, id: id) }
    }

    func linkReceived(kind: UInt8, body: Data) {
        guard kind == BLELink.kindJSON,
              let msg = try? JSONSerialization.jsonObject(with: body) as? [String: Any] else { return }
        if let id = msg["id"] as? String, id == "app-who" || id == "app-sync" {
            if id == "app-who" {
                nearID = msg["controller"] as? String      // older controllers do not say: then Bluetooth is used alone
            }
            learn(msg)
            if id == "app-sync", !netOK, let st = msg["state"] as? [String: Any] { emit(["t": "msg", "body": ["ev": "state", "state": st]]) }
            route()
            return
        }
        learn(msg)
        if updating, handleUpdateMessage(msg) { return }
        if netOK { return }                 // the page is talking over the network: Bluetooth stays quiet
        emit(["t": "msg", "body": msg])
    }

    // MARK: - pushing the bundled controller build

    private func startUpdate() {
        guard !updating else { return }
        if netOK { return startNetUpdate() }
        guard link.state == .connected,
              let url = Bundle.main.url(forResource: "controller", withExtension: "tgz"),
              let blob = try? Data(contentsOf: url),
              let sha = bundleMeta["sha256"] as? String, let sig = bundleMeta["sig"] as? String,
              blob.count == bundleMeta["size"] as? Int else {
            emit(["t": "update", "phase": "error", "err": "no update bundle in this app"])
            return
        }
        updating = true
        updateTotal = blob.count
        updateWatchdog = Timer.scheduledTimer(withTimeInterval: 180, repeats: false) { [weak self] _ in
            self?.finishUpdate(error: "timed out")
        }
        emit(["t": "update", "phase": "sending", "sent": 0, "total": updateTotal])
        sendCommand(["op": "update.begin", "id": "app-begin", "size": blob.count, "sha256": sha, "sig": sig])
        pendingBlob = blob
    }

    private var pendingBlob: Data?

    /// Over the network the build goes in one request, and the controller restarts when it has it.
    private func startNetUpdate() {
        guard let url = Bundle.main.url(forResource: "controller", withExtension: "tgz"),
              let blob = try? Data(contentsOf: url), let sig = bundleMeta["sig"] as? String,
              blob.count == bundleMeta["size"] as? Int else {
            emit(["t": "update", "phase": "error", "err": "no update bundle in this app"])
            return
        }
        updating = true
        updateTotal = blob.count
        emit(["t": "update", "phase": "sending", "sent": 0, "total": blob.count])
        net.update(blob, signature: sig) { [weak self] error in
            guard let self else { return }
            self.updating = false
            if let error {
                self.emit(["t": "update", "phase": "error", "err": error])
            } else {
                self.emit(["t": "update", "phase": "done"])
                DispatchQueue.main.asyncAfter(deadline: .now() + 4) { self.net.lost() }
            }
        }
    }

    private func sendCommand(_ body: [String: Any]) {
        if let data = try? JSONSerialization.data(withJSONObject: body) {
            link.send(kind: BLELink.kindJSON, body: data)
        }
    }

    /// Returns true when the message belonged to the update and should not reach the page.
    private func handleUpdateMessage(_ msg: [String: Any]) -> Bool {
        if let ev = msg["ev"] as? String {
            if ev == "update.progress", let got = msg["received"] as? Int {
                emit(["t": "update", "phase": "sending", "sent": got, "total": updateTotal])
                return true
            }
            if ev == "update.error" {
                finishUpdate(error: msg["err"] as? String ?? "transfer failed")
                return true
            }
            return false
        }
        guard let id = msg["id"] as? String, id.hasPrefix("app-") else { return false }
        let ok = msg["ok"] as? Bool ?? false
        let err = msg["err"] as? String ?? "failed"
        if id == "app-begin" {
            guard ok, let blob = pendingBlob else { finishUpdate(error: err); return true }
            pendingBlob = nil
            var pos = 0
            while pos < blob.count {  // queued in order behind each other; BLELink paces the radio
                let end = min(pos + 2048, blob.count)
                link.send(kind: BLELink.kindBinary, body: blob.subdata(in: pos..<end))
                pos = end
            }
            sendCommand(["op": "update.commit", "id": "app-commit"])
        } else if id == "app-commit" {
            if ok {
                emit(["t": "update", "phase": "installing", "sent": updateTotal, "total": updateTotal])
                finishUpdate(error: nil)
            } else {
                finishUpdate(error: err)
            }
        }
        return true
    }

    private func finishUpdate(error: String?) {
        guard updating else { return }
        updating = false
        pendingBlob = nil
        updateWatchdog?.invalidate()
        if let error {
            if link.state == .connected { sendCommand(["op": "update.abort", "id": "app-abort"]) }
            emit(["t": "update", "phase": "error", "err": error])
        } else {
            emit(["t": "update", "phase": "done"])
            // The controller restarts now. Its Bluetooth stack can keep this connection open
            // across that, so don't wait for a disconnect that may never come.
            DispatchQueue.main.asyncAfter(deadline: .now() + 4) { [weak self] in self?.link.reconnect() }
        }
    }
}
