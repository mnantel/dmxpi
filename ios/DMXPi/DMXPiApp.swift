import SwiftUI
import WebKit

/// The app is a thin shell: the UI is the same page the Pi serves (bundled as index.html),
/// and `Bridge` connects it to the controller over Bluetooth instead of HTTP.
@main
struct DMXPiApp: App {
    var body: some Scene {
        WindowGroup {
            WebScreen()
                .ignoresSafeArea()
                .background(Color(red: 0.047, green: 0.047, blue: 0.063))
                .preferredColorScheme(.dark)
        }
    }
}

struct WebScreen: UIViewRepresentable {
    func makeCoordinator() -> Bridge { Bridge() }
    func makeUIView(context: Context) -> WKWebView { context.coordinator.webView }
    func updateUIView(_ view: WKWebView, context: Context) {}
}
