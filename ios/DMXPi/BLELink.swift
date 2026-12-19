import CoreBluetooth
import Foundation

protocol BLELinkDelegate: AnyObject {
    func linkStateChanged(_ state: BLELink.State, name: String)
    func linkDevicesChanged(_ devices: [BLELink.Device])
    func linkReceived(kind: UInt8, body: Data)
}

/// Bluetooth LE connection to a dmxpi controller.
///
/// The controller exposes one service with an RX characteristic (we write) and a TX
/// characteristic (it notifies). Both carry a byte stream of frames:
/// [kind:1][length:3 big-endian][body] — see pi/dmxpi/framing.py.
final class BLELink: NSObject, CBCentralManagerDelegate, CBPeripheralDelegate {
    static let service = CBUUID(string: "7A1C0001-5D0E-4B6F-9C3A-D1E2F3A4B5C6")
    static let rxUUID = CBUUID(string: "7A1C0002-5D0E-4B6F-9C3A-D1E2F3A4B5C6")
    static let txUUID = CBUUID(string: "7A1C0003-5D0E-4B6F-9C3A-D1E2F3A4B5C6")
    static let kindJSON: UInt8 = 1
    static let kindBinary: UInt8 = 2
    private static let maxBody = 65536
    private static let lastKey = "lastController"

    enum State: String { case off, unauthorized, unsupported, scanning, connecting, connected }

    struct Device {
        let id: UUID
        var name: String
        var rssi: Int
    }

    weak var delegate: BLELinkDelegate?
    private(set) var state: State = .scanning
    private(set) var name = ""
    /// Bytes queued but not yet handed to the radio.
    var backlog: Int { out.count - outPos }

    private var central: CBCentralManager!
    private var found: [UUID: (peripheral: CBPeripheral, device: Device)] = [:]
    private var target: CBPeripheral?
    private var rx: CBCharacteristic?
    private var out = Data()
    private var outPos = 0
    private var inBuf = Data()
    private var inStamp = Date.distantPast
    private var retryPending = false
    private var connectTimer: Timer?
    private var autoTimer: Timer?

    private var lastID: UUID? {
        get { UserDefaults.standard.string(forKey: Self.lastKey).flatMap(UUID.init(uuidString:)) }
        set { UserDefaults.standard.set(newValue?.uuidString, forKey: Self.lastKey) }
    }

    var devices: [Device] { found.values.map(\.device).sorted { $0.rssi > $1.rssi } }

    func start() {
        central = CBCentralManager(delegate: self, queue: .main)
    }

    // MARK: - public actions

    func connect(id: UUID) {
        if let p = found[id]?.peripheral { connect(p) }
    }

    /// Drop the current / remembered controller and show the list again.
    func forget() {
        lastID = nil
        let old = target
        target = nil
        if let old { central.cancelPeripheralConnection(old) }
        reset()
        scan()
    }

    /// Drop the link and find the controller again (it restarted, or stopped answering).
    func reconnect() {
        if let t = target { central.cancelPeripheralConnection(t) }  // -> didDisconnect -> scan
    }

    func send(kind: UInt8, body: Data) {
        guard state == .connected, body.count <= Self.maxBody else { return }
        var frame = Data([kind, UInt8((body.count >> 16) & 0xff), UInt8((body.count >> 8) & 0xff), UInt8(body.count & 0xff)])
        frame.append(body)
        out.append(frame)
        pump()
    }

    // MARK: - scanning and connecting

    private func set(_ s: State) {
        state = s
        delegate?.linkStateChanged(s, name: name)
    }

    private func reset() {
        rx = nil
        out = Data()
        outPos = 0
        inBuf = Data()
        connectTimer?.invalidate()
        autoTimer?.invalidate()
    }

    private func scan() {
        guard central.state == .poweredOn else { return }
        found = [:]
        delegate?.linkDevicesChanged([])
        name = ""
        set(.scanning)
        central.scanForPeripherals(withServices: [Self.service], options: nil)
        // With nothing remembered and exactly one controller in range, just use it.
        autoTimer?.invalidate()
        autoTimer = Timer.scheduledTimer(withTimeInterval: 2.5, repeats: true) { [weak self] _ in
            guard let self, self.target == nil, self.lastID == nil, self.found.count == 1,
                  let only = self.found.values.first else { return }
            self.connect(only.peripheral)
        }
    }

    private func connect(_ p: CBPeripheral) {
        autoTimer?.invalidate()
        central.stopScan()
        target = p
        p.delegate = self
        name = found[p.identifier]?.device.name ?? p.name ?? "Controller"
        set(.connecting)
        central.connect(p, options: nil)
        connectTimer?.invalidate()
        connectTimer = Timer.scheduledTimer(withTimeInterval: 12, repeats: false) { [weak self] _ in
            guard let self, self.state == .connecting, let t = self.target else { return }
            self.target = nil
            self.central.cancelPeripheralConnection(t)
            self.reset()
            self.scan()
        }
    }

    func centralManagerDidUpdateState(_ central: CBCentralManager) {
        switch central.state {
        case .poweredOn: scan()
        case .unauthorized: lost(.unauthorized)
        case .unsupported: lost(.unsupported)
        default: lost(.off)
        }
    }

    private func lost(_ s: State) {
        target = nil
        reset()
        set(s)
    }

    func centralManager(_ central: CBCentralManager, didDiscover peripheral: CBPeripheral,
                        advertisementData: [String: Any], rssi RSSI: NSNumber) {
        let advName = advertisementData[CBAdvertisementDataLocalNameKey] as? String
        let known = found[peripheral.identifier]?.device.name
        let device = Device(id: peripheral.identifier, name: advName ?? known ?? peripheral.name ?? "Controller", rssi: RSSI.intValue)
        let isNew = found[peripheral.identifier] == nil || known != device.name
        found[peripheral.identifier] = (peripheral, device)
        if isNew { delegate?.linkDevicesChanged(devices) }
        if target == nil, peripheral.identifier == lastID { connect(peripheral) }
    }

    func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {
        guard peripheral === target else { return }
        peripheral.discoverServices([Self.service])
    }

    func centralManager(_ central: CBCentralManager, didFailToConnect peripheral: CBPeripheral, error: Error?) {
        dropped(peripheral)
    }

    func centralManager(_ central: CBCentralManager, didDisconnectPeripheral peripheral: CBPeripheral, error: Error?) {
        dropped(peripheral)
    }

    private func dropped(_ peripheral: CBPeripheral) {
        guard peripheral === target else { return }
        target = nil
        reset()
        scan()
    }

    // MARK: - service discovery

    private func giveUp(_ peripheral: CBPeripheral) {
        central.cancelPeripheralConnection(peripheral)  // comes back through didDisconnect -> scan
    }

    /// The controller software restarted behind a connection that stayed up: its old
    /// characteristics are gone, so start over.
    func peripheral(_ peripheral: CBPeripheral, didModifyServices invalidatedServices: [CBService]) {
        guard peripheral === target else { return }
        giveUp(peripheral)
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverServices error: Error?) {
        guard let svc = peripheral.services?.first(where: { $0.uuid == Self.service }) else { return giveUp(peripheral) }
        peripheral.discoverCharacteristics([Self.rxUUID, Self.txUUID], for: svc)
    }

    func peripheral(_ peripheral: CBPeripheral, didDiscoverCharacteristicsFor service: CBService, error: Error?) {
        let chars = service.characteristics ?? []
        guard let r = chars.first(where: { $0.uuid == Self.rxUUID }),
              let t = chars.first(where: { $0.uuid == Self.txUUID }) else { return giveUp(peripheral) }
        rx = r
        peripheral.setNotifyValue(true, for: t)
    }

    func peripheral(_ peripheral: CBPeripheral, didUpdateNotificationStateFor characteristic: CBCharacteristic, error: Error?) {
        guard peripheral === target, characteristic.uuid == Self.txUUID else { return }
        guard error == nil, characteristic.isNotifying else { return giveUp(peripheral) }
        connectTimer?.invalidate()
        lastID = peripheral.identifier
        inBuf = Data()
        set(.connected)
    }

    // MARK: - receiving

    func peripheral(_ peripheral: CBPeripheral, didUpdateValueFor characteristic: CBCharacteristic, error: Error?) {
        guard peripheral === target, characteristic.uuid == Self.txUUID, let chunk = characteristic.value else { return }
        let now = Date()
        if !inBuf.isEmpty, now.timeIntervalSince(inStamp) > 5 { inBuf = Data() }  // stale half frame: resync
        inStamp = now
        inBuf.append(chunk)
        while inBuf.count >= 4 {
            let b = [UInt8](inBuf.prefix(4))
            let len = Int(b[1]) << 16 | Int(b[2]) << 8 | Int(b[3])
            guard b[0] == Self.kindJSON || b[0] == Self.kindBinary, len <= Self.maxBody else {
                inBuf = Data()
                return
            }
            guard inBuf.count >= 4 + len else { return }
            let body = inBuf.subdata(in: (inBuf.startIndex + 4)..<(inBuf.startIndex + 4 + len))
            inBuf = inBuf.subdata(in: (inBuf.startIndex + 4 + len)..<inBuf.endIndex)
            delegate?.linkReceived(kind: b[0], body: body)
        }
    }

    // MARK: - sending

    private func pump() {
        guard state == .connected, let p = target, let rx else { return }
        let size = max(20, p.maximumWriteValueLength(for: .withoutResponse))
        while outPos < out.count, p.canSendWriteWithoutResponse {
            let end = min(outPos + size, out.count)
            p.writeValue(out.subdata(in: outPos..<end), for: rx, type: .withoutResponse)
            outPos = end
        }
        if outPos >= out.count {
            out = Data()
            outPos = 0
        } else if !retryPending {
            // peripheralIsReady(toSendWriteWithoutResponse:) is not always delivered: poll as a fallback.
            retryPending = true
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) { [weak self] in
                self?.retryPending = false
                self?.pump()
            }
        }
    }

    func peripheralIsReady(toSendWriteWithoutResponse peripheral: CBPeripheral) {
        pump()
    }
}
