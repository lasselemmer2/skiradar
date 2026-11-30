import SwiftUI
import WebKit
import AVFoundation

/// Die 3D-Schneekarte (alpen-schneekarte.html) eingebettet als Web-Ansicht.
struct MapTab: View {
    /// iPad (normale Breite): Die Tab-Leiste schwebt oben – die Karte beginnt darunter, damit nichts verdeckt wird.
    @Environment(\.horizontalSizeClass) private var sizeClass
    /// iPhone quer (geringe Höhe): Karte bis an alle Ränder, die Tab-Leiste schwebt über der Karte
    @Environment(\.verticalSizeClass) private var vSizeClass
    private var edges: Edge.Set { vSizeClass == .compact ? .all : (sizeClass == .regular ? [] : .top) }
    var body: some View {
        SnowMapWeb()
            .ignoresSafeArea(edges: edges)
            .background(night.ignoresSafeArea())
    }
}

/// Eine einzige Web-Ansicht für die ganze App-Laufzeit: Tabwechsel lädt die Karte nicht neu (Pisten, Wetter, Position bleiben)
@MainActor final class SharedWeb {
    static let shared = SharedWeb(); var view: WKWebView?; var coordinator: SnowMapWeb.Coordinator?
    /// Nach einem Sprachwechsel: alte Karte verwerfen, beim nächsten Anzeigen wird sie in der neuen Sprache gebaut
    func reset() {
        if let v = view { v.stopLoading(); v.configuration.userContentController.removeAllScriptMessageHandlers(); v.removeFromSuperview() }
        view = nil; coordinator = nil
    }
    private var obs: NSObjectProtocol?
    init() {
        // Bei Speicherknappheit die Karte freigeben, wenn sie gerade nicht sichtbar ist (Daten liegen im Gerätespeicher und kommen schnell zurück)
        obs = NotificationCenter.default.addObserver(forName: UIApplication.didReceiveMemoryWarningNotification, object: nil, queue: .main) { _ in
            MainActor.assumeIsolated {
                let s = SharedWeb.shared
                if let v = s.view, v.window == nil { v.stopLoading(); v.configuration.userContentController.removeAllScriptMessageHandlers(); s.view = nil; s.coordinator = nil }
            }
        }
    }
}

struct SnowMapWeb: UIViewRepresentable {
    func makeUIView(context: Context) -> WKWebView {
        if let v = SharedWeb.shared.view { return v }
        let v = build(context: context); SharedWeb.shared.view = v; SharedWeb.shared.coordinator = context.coordinator; return v
    }

    private func build(context: Context) -> WKWebView {
        let cfg = WKWebViewConfiguration()
        // Eindeutige Kennung in allen Web-Abrufen (OpenFreeMap verlangt das für Offline-Downloads)
        cfg.applicationNameForUserAgent = "MetaSnow/1.0 (iOS; +https://github.com/lasselemmer2/skiradar)"
        cfg.websiteDataStore = .default()          // Cache/IndexedDB bleibt erhalten
        cfg.allowsInlineMediaPlayback = true
        // Der Karte sagen, dass die App das Langdrücken übernimmt
        cfg.userContentController.addUserScript(WKUserScript(source: "window.__nativeLP=true;", injectionTime: .atDocumentStart, forMainFrameOnly: true))
        // Sprache der App (de/en/fr/it) an die Karte geben – die Karte übersetzt sich danach selbst
        cfg.userContentController.addUserScript(WKUserScript(source: "window.__appLang='\(AppLang.code)';", injectionTime: .atDocumentStart, forMainFrameOnly: true))
        // Standort direkt aus iOS (keine zusätzliche Web-Abfrage)
        cfg.userContentController.addUserScript(WKUserScript(source: GeoBridge.script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        cfg.userContentController.add(WeakHandler(context.coordinator), name: "skiGeo")
        // Optional: ArcGIS-Schlüssel (Info.plist „ESRIApiKey“) für scharfe Esri-Luftbilder statt Sentinel-2
        if let k = Bundle.main.object(forInfoDictionaryKey: "ESRIApiKey") as? String, !k.isEmpty,
           let j = try? JSONSerialization.data(withJSONObject: [k]), let js = String(data: j, encoding: .utf8) {
            cfg.userContentController.addUserScript(WKUserScript(source: "window.__esriKey=\(js)[0];", injectionTime: .atDocumentStart, forMainFrameOnly: true))
        }
        // iPad: Texteingaben über ein natives Eingabefeld (die Web-Tastatur friert dort ein)
        if UIDevice.current.userInterfaceIdiom == .pad {
            cfg.userContentController.addUserScript(WKUserScript(source: "window.__nativeInput=true;", injectionTime: .atDocumentStart, forMainFrameOnly: true))
            cfg.userContentController.add(WeakHandler(context.coordinator), name: "skiInput")
        }
        // Eingebaute Pistendaten der Alpen (alpen-pisten.json.gz) an die Karte geben – sofort scharfe Pisten ohne Warten auf OSM-Server
        cfg.userContentController.addScriptMessageHandler(PisteDataHandler(), contentWorld: .page, name: "skiData")
        // Zentrales Wetterpaket (zweimal täglich von GitHub) statt Einzelabfragen beim Wetterdienst
        cfg.userContentController.addScriptMessageHandler(WetterDataHandler(), contentWorld: .page, name: "skiWetter")
        // Sprachansagen der Pisten-Navigation über die iOS-Sprachausgabe (leiser Musik dazwischen, statt Web-Sprachausgabe)
        cfg.userContentController.add(SpeechHandler.shared, name: "speak")
        // Freunde: Anmeldung (Mit Apple), Teilen-Menü, Favoriten für Schneealarm; Sitzungs-Token aus dem Schlüsselbund vorab setzen
        cfg.userContentController.addUserScript(WKUserScript(source: Social.shared.bootScript, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        for n in ["skiAuth", "skiShare", "skiFav"] { cfg.userContentController.add(SocialHandler.shared, name: n) }
        let wv = SkiWebView(frame: .zero, configuration: cfg)
        #if DEBUG
        // Screenshot-Modus: Apple-Emoji als Bilder (der Simulator von Xcode 26.3 zeigt Emojis sonst als „?“)
        if ShotMode.on, let u = Bundle.main.url(forResource: "shot-emoji", withExtension: "js"), let js = try? String(contentsOf: u, encoding: .utf8) {
            wv.configuration.userContentController.addUserScript(WKUserScript(source: js, injectionTime: .atDocumentEnd, forMainFrameOnly: true))
        }
        if #available(iOS 16.4, *) { wv.isInspectable = true }   // Fehlersuche über Safari › Entwickler (nur Debug-Builds)
        #endif
        wv.isOpaque = false
        wv.backgroundColor = UIColor(red: 0.043, green: 0.09, blue: 0.15, alpha: 1)
        wv.scrollView.isScrollEnabled = false
        wv.scrollView.bounces = false
        wv.scrollView.contentInsetAdjustmentBehavior = .never
        wv.allowsLinkPreview = false
        wv.navigationDelegate = context.coordinator
        wv.uiDelegate = context.coordinator

        // Natives Langdrücken → Menü „Route von hier / hierher“ in der Karte
        let lp = UILongPressGestureRecognizer(target: context.coordinator, action: #selector(Coordinator.longPress(_:)))
        lp.minimumPressDuration = 0.45
        lp.allowableMovement = 12
        lp.delegate = context.coordinator
        wv.addGestureRecognizer(lp)
        context.coordinator.webView = wv
        context.coordinator.geo.webView = wv

        Coordinator.loadMap(wv)
        return wv
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {}

    func makeCoordinator() -> Coordinator { SharedWeb.shared.coordinator ?? Coordinator() }

    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, UIGestureRecognizerDelegate, WKScriptMessageHandler {
        weak var webView: WKWebView?
        let geo = GeoBridge()
        private var lastLoad = Date.distantPast

        /// Karte (karte.html aus dem App-Paket) laden. Feste https-Herkunft → Speicher (Wetter-Cache) und Standort funktionieren wie auf einer Webseite.
        /// Wichtig: nie webView.reload() – bei loadHTMLString würde das die (nicht existierende) Basis-Adresse aus dem Netz holen → leere dunkle Fläche.
        static func loadMap(_ wv: WKWebView) {
            guard let u = Bundle.main.url(forResource: "karte", withExtension: "html"),
                  let html = try? String(contentsOf: u, encoding: .utf8) else { return }
            (wv.navigationDelegate as? Coordinator)?.lastLoad = Date()
            wv.loadHTMLString(html, baseURL: URL(string: "https://skiradar.app/"))
        }

        /// Beim Zurückkommen in die App prüfen, ob die Karte noch lebt; sonst neu laden (statt dunklem Bildschirm, der erst nach App-Neustart verschwindet)
        @objc func checkAlive() {
            guard let wv = webView, !wv.isLoading, Date().timeIntervalSince(lastLoad) > 8 else { return }
            wv.evaluateJavaScript("!!(window.__KO&&window.__KO.map)") { [weak self, weak wv] res, err in
                guard let wv = wv else { return }
                if err != nil || (res as? Bool) != true { self?.lastLoad = Date(); Coordinator.loadMap(wv) }
            }
        }

        // Natives Eingabefeld für Suche / Startort / Zahlen
        func userContentController(_ uc: WKUserContentController, didReceive message: WKScriptMessage) {
            if message.name == "skiGeo" { geo.handle(message.body); return }
            guard message.name == "skiInput", let d = message.body as? [String: Any], let id = d["id"] as? String, let wv = webView else { return }
            let title = (d["title"] as? String) ?? L("Eingabe")
            let a = UIAlertController(title: title, message: nil, preferredStyle: .alert)
            a.addTextField { tf in
                tf.text = d["value"] as? String
                tf.clearButtonMode = .whileEditing
                tf.autocorrectionType = .no
                tf.keyboardType = (d["number"] as? Bool) == true ? .decimalPad : .default
                tf.returnKeyType = .search
            }
            a.addAction(UIAlertAction(title: L("Abbrechen"), style: .cancel))
            a.addAction(UIAlertAction(title: "OK", style: .default) { [weak a, weak wv] _ in
                let v = a?.textFields?.first?.text ?? ""
                let js = (try? JSONSerialization.data(withJSONObject: [id, v])).flatMap { String(data: $0, encoding: .utf8) } ?? "[]"
                wv?.evaluateJavaScript("(function(a){window.__setInput&&window.__setInput(a[0],a[1])})(\(js))", completionHandler: nil)
            })
            var top = wv.window?.rootViewController
            while let p = top?.presentedViewController { top = p }
            top?.present(a, animated: true)
        }

        // JavaScript alert()/confirm()/prompt() als native Dialoge – ohne diese Methoden liefert confirm() in WKWebView sofort „false“
        private func presentPanel(_ a: UIAlertController, _ wv: WKWebView, fallback: () -> Void) {
            var top = wv.window?.rootViewController
            while let p = top?.presentedViewController { top = p }
            guard let t = top else { fallback(); return }
            t.present(a, animated: true)
        }
        func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
            let a = UIAlertController(title: nil, message: message, preferredStyle: .alert)
            a.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler() })
            presentPanel(a, webView) { completionHandler() }
        }
        func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
            let parts = message.components(separatedBy: "\n\n")
            let a = UIAlertController(title: parts.count > 1 ? parts[0] : nil, message: parts.count > 1 ? parts.dropFirst().joined(separator: "\n\n") : message, preferredStyle: .alert)
            a.addAction(UIAlertAction(title: L("Abbrechen"), style: .cancel) { _ in completionHandler(false) })
            a.addAction(UIAlertAction(title: "OK", style: .default) { _ in completionHandler(true) })
            presentPanel(a, webView) { completionHandler(false) }
        }
        func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
            let a = UIAlertController(title: nil, message: prompt, preferredStyle: .alert)
            a.addTextField { $0.text = defaultText }
            a.addAction(UIAlertAction(title: L("Abbrechen"), style: .cancel) { _ in completionHandler(nil) })
            a.addAction(UIAlertAction(title: "OK", style: .default) { [weak a] _ in completionHandler(a?.textFields?.first?.text ?? "") })
            presentPanel(a, webView) { completionHandler(nil) }
        }

        override init() {
            super.init()
            // Nach dem Schließen der Tastatur bleibt die Web-Ansicht sonst manchmal verschoben (unten schwarzer Bereich)
            NotificationCenter.default.addObserver(self, selector: #selector(keyboardHidden), name: UIResponder.keyboardDidHideNotification, object: nil)
            NotificationCenter.default.addObserver(self, selector: #selector(becameActive), name: UIApplication.didBecomeActiveNotification, object: nil)
        }
        @objc func becameActive() { DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { [weak self] in self?.checkAlive() } }

        @objc func keyboardHidden() {
            guard let wv = webView else { return }
            wv.scrollView.setContentOffset(.zero, animated: false)
            wv.setNeedsLayout()
            wv.evaluateJavaScript("window.scrollTo(0,0);window.dispatchEvent(new Event('resize'))", completionHandler: nil)
        }

        @objc func longPress(_ g: UILongPressGestureRecognizer) {
            guard g.state == .began, let wv = webView else { return }
            let p = g.location(in: wv)
            UIImpactFeedbackGenerator(style: .medium).impactOccurred()
            wv.evaluateJavaScript("window.__lp && window.__lp(\(p.x), \(p.y))", completionHandler: nil)
        }

        // Gleichzeitig mit den Karten-Gesten erkennen (Verschieben/Zoomen bleibt möglich)
        func gestureRecognizer(_ g: UIGestureRecognizer, shouldRecognizeSimultaneouslyWith other: UIGestureRecognizer) -> Bool { true }

        // Externe Links (z. B. bergfex) im Safari öffnen statt in der Karte
        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            if action.navigationType == .linkActivated, let u = action.request.url {
                UIApplication.shared.open(u); decisionHandler(.cancel); return
            }
            decisionHandler(.allow)
        }
        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            if let u = navigationAction.request.url { UIApplication.shared.open(u) }
            return nil
        }
        // iOS hat die Karte im Hintergrund aus dem Speicher geworfen → neu laden statt weißer Fläche
        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { Coordinator.loadMap(webView) }
    }
}

/// Verhindert einen Speicher-Kreis zwischen Web-Ansicht und Nachrichten-Empfänger
final class WeakHandler: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?
    init(_ t: WKScriptMessageHandler) { target = t }
    func userContentController(_ uc: WKUserContentController, didReceive m: WKScriptMessage) { target?.userContentController(uc, didReceive: m) }
}

/// Sprachansagen der Navigation: {text, lang} von der Karte → AVSpeechSynthesizer; Musik wird währenddessen leiser.
final class SpeechHandler: NSObject, WKScriptMessageHandler, AVSpeechSynthesizerDelegate {
    static let shared = SpeechHandler()
    private let synth = AVSpeechSynthesizer()
    override init() { super.init(); synth.delegate = self }
    func userContentController(_ uc: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let d = message.body as? [String: Any], let text = d["text"] as? String, !text.isEmpty else { return }
        let lang = (d["lang"] as? String) ?? "de-DE"
        let s = AVAudioSession.sharedInstance()
        try? s.setCategory(.playback, mode: .voicePrompt, options: [.duckOthers, .interruptSpokenAudioAndMixWithOthers])
        try? s.setActive(true)
        if synth.isSpeaking { synth.stopSpeaking(at: .immediate) }
        let u = AVSpeechUtterance(string: text)
        u.voice = AVSpeechSynthesisVoice(language: lang)
        u.rate = AVSpeechUtteranceDefaultSpeechRate * 1.02
        synth.speak(u)
    }
    func speechSynthesizer(_ s: AVSpeechSynthesizer, didFinish u: AVSpeechUtterance) {
        if !s.isSpeaking { try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation) }
    }
}

/// Liefert die eingebaute Pisten-Datei (gzip) als Base64 an die Karte.
final class PisteDataHandler: NSObject, WKScriptMessageHandlerWithReply {
    func userContentController(_ uc: WKUserContentController, didReceive message: WKScriptMessage, replyHandler: @escaping (Any?, String?) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async {
            let url = PisteData.current   // neuere heruntergeladene Datei, sonst die eingebaute
            let b64 = url.flatMap { try? Data(contentsOf: $0) }?.base64EncodedString()
            DispatchQueue.main.async { replyHandler(b64, nil) }
        }
    }
}

/// Web-Ansicht ohne die iPad-Bearbeitungsgesten (3-Finger-Wischen für Rückgängig/Kopieren/Einfügen).
/// Diese Gesten fragen die Zwischenablage ab – hängt deren Systemdienst, friert sonst die ganze App ein.
final class SkiWebView: WKWebView {
    override var editingInteractionConfiguration: UIEditingInteractionConfiguration { .none }
    override func didMoveToWindow() {
        super.didMoveToWindow()
        guard let w = window else { return }
        for i in w.interactions where NSStringFromClass(type(of: i)).contains("UndoGesture") { w.removeInteraction(i) }
    }
}
