import UIKit
import WebKit

/// Connects the bundled web UI to the controller over Bluetooth, and pushes the bundled
/// controller build to a Pi that is out of date.
///
/// Page -> app   window.webkit.messageHandlers.dmxpi.postMessage({t: ...})
///   ready                 page loaded: send it the current link state
///   cmd {body}            forward a JSON command to the controller
///   connect {id}          connect to a discovered controller
///   forget                forget the remembered controller, show the list
///   reconnect             the controller stopped answering: drop the link and find it again
///   update                push controller.tgz to the controller
///   open {url}            open a link in Safari
/// App -> page   window.dmxpiNative({t: ...})
///   link {state, name} · devices {list} · msg {body} · update {phase, sent, total, err}
///   library {serial, fixtures} · scenes {serial, scenes}   the libraries (bundled, or newer downloaded ones)
final class Bridge: NSObject, WKScriptMessageHandler, BLELinkDelegate {
    let webView: WKWebView
    private let link = BLELink()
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
    }

    // MARK: - page -> app

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let m = message.body as? [String: Any], let t = m["t"] as? String else { return }
        switch t {
        case "ready":
            emit(["t": "link", "state": link.state.rawValue, "name": link.name])
            linkDevicesChanged(link.devices)
            emitLibrary()
            library?.refresh()
            sceneLibrary?.refresh()
        case "cmd":
            if let body = m["body"] as? [String: Any], let data = try? JSONSerialization.data(withJSONObject: body) {
                link.send(kind: BLELink.kindJSON, body: data)
            }
        case "connect":
            if let id = (m["id"] as? String).flatMap(UUID.init(uuidString:)) { link.connect(id: id) }
        case "forget":
            link.forget()
        case "reconnect":
            if !updating { link.reconnect() }   // never drop the link in the middle of an update
        case "update":
            startUpdate()
        case "open":
            if let url = (m["url"] as? String).flatMap(URL.init(string:)), url.scheme == "http" || url.scheme == "https" {
                UIApplication.shared.open(url)
            }
        default:
            break
        }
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

    func linkStateChanged(_ state: BLELink.State, name: String) {
        if state != .connected, updating { finishUpdate(error: "connection lost") }
        emit(["t": "link", "state": state.rawValue, "name": name])
    }

    func linkDevicesChanged(_ devices: [BLELink.Device]) {
        emit(["t": "devices", "list": devices.map { ["id": $0.id.uuidString, "name": $0.name, "rssi": $0.rssi] }])
    }

    func linkReceived(kind: UInt8, body: Data) {
        guard kind == BLELink.kindJSON,
              let msg = try? JSONSerialization.jsonObject(with: body) as? [String: Any] else { return }
        if updating, handleUpdateMessage(msg) { return }
        emit(["t": "msg", "body": msg])
    }

    // MARK: - pushing the bundled controller build

    private func startUpdate() {
        guard !updating else { return }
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
