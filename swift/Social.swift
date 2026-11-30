import Foundation
import UIKit
import WebKit
import AuthenticationServices
import UserNotifications
import CoreLocation
import BackgroundTasks
import Security

// MARK: - Freunde: Anmeldung, Teilen, Live-Position, Skitag hochladen, Push-Gerät
//
// Akku: kein eigenes GPS. Die Live-Position nutzt nur die Punkte, die der Tracker ohnehin aufzeichnet,
// und schickt höchstens alle 30 s eine (nur wenn ≥ 25 m bewegt oder der Zustand wechselt, sonst alle 3 min).

/// Schlüsselbund (Sitzungs-Token) – auch bei gesperrtem iPhone lesbar, damit die Live-Position im Hintergrund weiterläuft
enum KC {
    private static let svc = "de.lasselemmer.metasnow"
    static func get(_ k: String) -> String? {
        var r: AnyObject?
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: svc, kSecAttrAccount as String: k,
                                kSecReturnData as String: true, kSecMatchLimit as String: kSecMatchLimitOne]
        guard SecItemCopyMatching(q as CFDictionary, &r) == errSecSuccess, let d = r as? Data else { return nil }
        return String(data: d, encoding: .utf8)
    }
    static func set(_ v: String?, _ k: String) {
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: svc, kSecAttrAccount as String: k]
        SecItemDelete(base as CFDictionary)
        guard let v, !v.isEmpty else { return }
        var add = base
        add[kSecValueData as String] = Data(v.utf8)
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
        SecItemAdd(add as CFDictionary, nil)
    }
}

/// Kurze Texte für Mitteilungen (de/en/fr/it), unabhängig von der Karten-Übersetzung
func NT(_ k: String) -> String {
    let c = AppLang.code
    return (NTX[k]?[c] ?? NTX[k]?["en"] ?? NTX[k]?["de"]) ?? k
}
private let NTX: [String: [String: String]] = [
    "snowT": ["de": "Yo, let's go! ❄️", "en": "Yo, let's go! ❄️", "fr": "Yo, let's go ! ❄️", "it": "Yo, let's go! ❄️"],
    "snowNow": ["de": "%@ cm Neuschnee heute in %@", "en": "%@ cm of fresh snow today in %@", "fr": "%@ cm de neige fraîche aujourd'hui à %@", "it": "%@ cm di neve fresca oggi a %@"],
    "snowSoon": ["de": "%@ cm Neuschnee in den nächsten Tagen in %@", "en": "%@ cm of fresh snow coming to %@ in the next days", "fr": "%@ cm de neige fraîche attendus à %@ ces prochains jours", "it": "%@ cm di neve fresca in arrivo a %@ nei prossimi giorni"],
    "snowMore": ["de": " – und in %ld weiteren Favoriten", "en": " – and at %ld more favourites", "fr": " – et dans %ld autres favoris", "it": " – e in altri %ld preferiti"],
    "goT": ["de": "📡 Du bist in %@", "en": "📡 You're at %@", "fr": "📡 Tu es à %@", "it": "📡 Sei a %@"],
    "goB": ["de": "Skitag starten, damit deine Freunde dich live sehen?", "en": "Start your ski day so your friends can see you live?", "fr": "Démarrer ta journée de ski pour que tes amis te voient en direct ?", "it": "Avviare la giornata sugli sci così i tuoi amici ti vedono dal vivo?"],
    "goA": ["de": "▶︎ Skitag starten", "en": "▶︎ Start ski day", "fr": "▶︎ Démarrer la journée", "it": "▶︎ Avvia la giornata"],
    "hiT": ["de": "Servus in %@! 🏔", "en": "Welcome to %@! 🏔", "fr": "Bienvenue à %@ ! 🏔", "it": "Benvenuto a %@! 🏔"],
    "hiB": ["de": "Drive safe – und fahr heute mit deinen Freunden. Tracker an und viel Spaß auf der Piste!", "en": "Drive safe – and ski with your friends today. Start the tracker and have fun out there!", "fr": "Roule prudemment – et skie avec tes amis aujourd'hui. Lance le tracker et amuse-toi !", "it": "Guida con prudenza – e scia con i tuoi amici oggi. Avvia il tracker e divertiti!"],
    "byeT": ["de": "Was für ein Tag! 🔥", "en": "What a day! 🔥", "fr": "Quelle journée ! 🔥", "it": "Che giornata! 🔥"],
    "byeStats": ["de": "%ld Abfahrten · %@ Hm in %@. Danke fürs Tracken – komm gut heim 🚗", "en": "%ld runs · %@ m vertical in %@. Thanks for tracking – get home safe 🚗", "fr": "%ld descentes · %@ m de dénivelé à %@. Merci d'avoir suivi ta journée – bon retour 🚗", "it": "%ld discese · %@ m di dislivello a %@. Grazie per il tracking – buon rientro 🚗"],
    "byeB": ["de": "Danke für den Tag in %@! Komm gut heim 🚗", "en": "Thanks for the day in %@! Get home safe 🚗", "fr": "Merci pour cette journée à %@ ! Bon retour 🚗", "it": "Grazie per la giornata a %@! Buon rientro 🚗"],
    "s0T": ["de": "Die Saison ist da! ❄️", "en": "The season is on! ❄️", "fr": "La saison est lancée ! ❄️", "it": "La stagione è iniziata! ❄️"],
    "s0B": ["de": "Pisten checken, Freunde einladen, Tracker an – ski safe und viel Spaß!", "en": "Check the slopes, invite your friends, start tracking – ski safe and have fun!", "fr": "Consulte les pistes, invite tes amis, lance le tracker – skie prudemment et amuse-toi !", "it": "Controlla le piste, invita gli amici, avvia il tracker – scia sicuro e divertiti!"],
    "s1T": ["de": "Danke für eine mega Saison! 🙌", "en": "Thanks for an epic season! 🙌", "fr": "Merci pour une saison géniale ! 🙌", "it": "Grazie per una stagione fantastica! 🙌"],
    "s1B": ["de": "Schau dir deine Skitage nochmal an – bis zum nächsten Schnee. Ski safe ✌️", "en": "Relive your ski days – see you at the next snowfall. Ski safe ✌️", "fr": "Revois tes journées de ski – à la prochaine neige. Skie prudemment ✌️", "it": "Rivivi le tue giornate – alla prossima nevicata. Scia sicuro ✌️"],
]

@MainActor final class Social: NSObject {
    static let shared = Social()
    private let ud = UserDefaults.standard

    var api: String { ud.string(forKey: "ms_api") ?? "https://metasnow.dach-auktionen.de" }
    var token: String? { KC.get("ms_tok") }
    var shareMode: String { ud.string(forKey: "ms_share") ?? "off" }
    var shareUntil: Double { ud.double(forKey: "ms_until") }      // ms seit 1970
    var liveOn: Bool { token != nil && (shareMode == "always" || (shareMode == "today" && shareUntil > Date().timeIntervalSince1970 * 1000)) }

    /// Skript für die Karte: Token + Server vor dem Laden setzen
    var bootScript: String {
        let j = (try? JSONSerialization.data(withJSONObject: [token ?? "", api])).flatMap { String(data: $0, encoding: .utf8) } ?? "[\"\",\"\"]"
        return "(function(a){if(a[0])window.__msToken=a[0];window.__msApi=a[1]})(\(j));"
    }

    func js(_ s: String) { SharedWeb.shared.view?.evaluateJavaScript(s, completionHandler: nil) }

    // MARK: Nachrichten aus der Karte

    func handle(_ name: String, _ body: Any) {
        let d = body as? [String: Any] ?? [:]
        switch name {
        case "skiAuth":
            switch d["a"] as? String {
            case "apple": signIn()
            case "history": uploadHistory()
            case "tab": NotificationCenter.default.post(name: .msGoTab, object: (d["t"] as? Int) ?? 1)   // Ski-Knopf in der Karte → nativer Tracker
            case "store":
                if let a = d["api"] as? String, a.hasPrefix("https://") { ud.set(a, forKey: "ms_api") }
                let t = (d["token"] as? String) ?? ""
                KC.set(t.isEmpty ? nil : t, "ms_tok")
                if t.isEmpty { ud.set("off", forKey: "ms_share"); unregisterPush() } else { Notifier.shared.ensurePush() }
            case "share":
                ud.set((d["mode"] as? String) ?? "off", forKey: "ms_share")
                ud.set((d["until"] as? Double) ?? 0, forKey: "ms_until")
                lastLive = nil
                Notifier.shared.geoChanged()
                if liveOn, let p = Recorder.shared.points.last, Recorder.shared.recording { sendLive(p, state: Recorder.shared.live, force: true) }
            default: break
            }
        case "skiShare":
            var items: [Any] = []
            if let t = d["text"] as? String { items.append(t) }
            if let u = (d["url"] as? String).flatMap(URL.init(string:)) { items.append(u) }
            guard !items.isEmpty, let wv = SharedWeb.shared.view else { return }
            let vc = UIActivityViewController(activityItems: items, applicationActivities: nil)
            vc.popoverPresentationController?.sourceView = wv
            vc.popoverPresentationController?.sourceRect = CGRect(x: wv.bounds.midX, y: wv.bounds.maxY - 80, width: 1, height: 1)
            top(wv)?.present(vc, animated: true)
        case "skiFav":
            // Favoriten (Name, Lage) für Schneealarm und Begrüßung
            if let a = d["list"] as? [[String: Any]] {
                let l = a.compactMap { x -> [String: Any]? in
                    guard let n = x["n"] as? String, let la = x["lat"] as? Double, let lo = x["lon"] as? Double else { return nil }
                    return ["n": n, "lat": la, "lon": lo]
                }
                ud.set(l, forKey: "ms_favs")
                Notifier.shared.refreshRegions()
            }
        default: break
        }
    }

    private func top(_ v: UIView) -> UIViewController? {
        var t = v.window?.rootViewController
        while let p = t?.presentedViewController { t = p }
        return t
    }

    // MARK: Mit Apple anmelden

    private var appleCtl: ASAuthorizationController?
    func signIn() {
        let rq = ASAuthorizationAppleIDProvider().createRequest()
        rq.requestedScopes = [.fullName]                // nur der Vorname – keine E-Mail
        let c = ASAuthorizationController(authorizationRequests: [rq])
        c.delegate = self; c.presentationContextProvider = self
        appleCtl = c
        c.performRequests()
    }

    // MARK: Server

    @discardableResult
    func call(_ m: String, _ p: String, _ body: [String: Any]? = nil) async -> (Int, Data?) {
        guard let t = token, let u = URL(string: api + p) else { return (0, nil) }
        var rq = URLRequest(url: u, timeoutInterval: 20)
        rq.httpMethod = m
        rq.setValue("Bearer " + t, forHTTPHeaderField: "Authorization")
        if let body { rq.setValue("application/json", forHTTPHeaderField: "Content-Type"); rq.httpBody = try? JSONSerialization.data(withJSONObject: body) }
        guard let res = try? await URLSession.shared.data(for: rq) else { return (0, nil) }
        let (d, r) = res
        let code = (r as? HTTPURLResponse)?.statusCode ?? 0
        if code == 401 { KC.set(nil, "ms_tok") }    // abgemeldet / Konto gelöscht
        return (code, d)
    }

    // MARK: Push-Gerät

    func gotDeviceToken(_ d: Data) {
        let hex = d.map { String(format: "%02x", $0) }.joined()
        ud.set(hex, forKey: "ms_push")
        Task { await registerDevice() }
    }
    func registerDevice() async {
        guard token != nil, let hex = ud.string(forKey: "ms_push") else { return }
        #if DEBUG
        let env = "sandbox"
        #else
        let env = "prod"
        #endif
        // ausgeschaltete Freunde-Mitteilungen (Einstellungen → Mitteilungen von Freunden)
        let off = FriendNotifView.kinds.map(\.0).filter { (ud.object(forKey: "nf_" + $0) as? Bool) == false }
        await call("PUT", "/v1/devices", ["token": hex, "env": env, "lang": AppLang.code, "off": off])
    }
    func unregisterPush() {
        guard let hex = ud.string(forKey: "ms_push") else { return }
        Task { await call("DELETE", "/v1/devices/" + hex) }
    }

    // MARK: Live-Position (aus den Tracker-Punkten, kein zusätzliches GPS)

    private var lastLive: (la: Double, lo: Double, t: Double, st: SegKind)?
    private var liveBusy = false
    func onPoint(_ p: TP, state: SegKind) {
        guard liveOn else { return }
        sendLive(p, state: state, force: false)
    }
    private func sendLive(_ p: TP, state: SegKind, force: Bool) {
        let now = Date().timeIntervalSince1970
        if !force, let l = lastLive {
            let dt = now - l.t
            let moved = CLLocation(latitude: l.la, longitude: l.lo).distance(from: CLLocation(latitude: p.la, longitude: p.lo))
            if dt < 30 { return }
            if moved < 25 && state == l.st && dt < 180 { return }
        }
        guard !liveBusy else { return }
        liveBusy = true
        lastLive = (p.la, p.lo, now, state)
        let body: [String: Any] = ["lat": (p.la * 1e5).rounded() / 1e5, "lon": (p.lo * 1e5).rounded() / 1e5, "alt": p.al.rounded(),
                                   "spd": max(0, p.sp), "acc": p.ha.rounded(), "state": state.rawValue, "resort": Notifier.shared.resortNear(p.la, p.lo) ?? "",
                                   "stats": Social.liveStats(Recorder.shared)]
        Task { await call("POST", "/v1/live", body); liveBusy = false }
    }

    /// Kennzahlen des laufenden Tages für die Live-Ansicht der Freunde (wer ist heute am schnellsten …)
    static func liveStats(_ rec: Recorder) -> [String: Any] {
        let st = rec.result.stats
        let lastV = rec.result.segments.last(where: { $0.kind == .run })?.vmax ?? 0
        let date = rec.points.first.map { DayStore.id(for: Date(timeIntervalSince1970: $0.t)) } ?? DayStore.id(for: Date())
        return ["runs": st.runs, "km": (st.skiDist / 100).rounded() / 10, "vert": st.vertDown.rounded(), "vmax": (st.vmax * 3.6).rounded(),
                "lastV": (lastV * 3.6).rounded(), "lifts": st.lifts, "date": date]
    }

    // MARK: Skitag teilen

    private var lastDayUp = Date.distantPast
    /// während des Tages (Freigabe heute/immer) höchstens alle 15 min, am Ende immer
    func maybeUploadDay(_ rec: Recorder, final: Bool) {
        guard token != nil, shareMode != "off" else { return }
        if !final && (!liveOn || Date().timeIntervalSince(lastDayUp) < 15 * 60) { return }
        let st = rec.result.stats
        guard st.runs > 0, let first = rec.points.first else { return }
        lastDayUp = Date()
        let date = DayStore.id(for: Date(timeIntervalSince1970: first.t))
        let stats = Social.statsDict(rec.result)
        let track = Social.polyline(rec.points)
        let resort = Notifier.shared.resortNear(first.la, first.lo) ?? rec.points.last.flatMap { Notifier.shared.resortNear($0.la, $0.lo) } ?? ""
        Task { await call("PUT", "/v1/days/" + date, ["stats": stats, "track": track, "shared": true, "resort": resort, "final": final]) }
    }

    /// Tageskennzahlen für Vergleich und Rangliste, inkl. Kilometer je Pistenfarbe (grün/blau/rot/schwarz/Skiroute)
    nonisolated static func statsDict(_ r: Segmenter.Result) -> [String: Any] {
        let st = r.stats
        var km: [String: Double] = ["kmN": 0, "kmB": 0, "kmR": 0, "kmS": 0, "kmF": 0]
        for s in r.segments where s.kind == .run {
            let k: String? = switch (s.diff ?? "").lowercased() {
                case "novice": "kmN"
                case "easy": "kmB"
                case "intermediate": "kmR"
                case "advanced", "expert", "extreme": "kmS"
                case "freeride": "kmF"
                default: nil
            }
            if let k { km[k, default: 0] += s.dist / 1000 }
        }
        var d: [String: Any] = ["runs": st.runs, "km": (st.skiDist / 100).rounded() / 10, "vert": st.vertDown.rounded(),
                                "vmax": (st.vmax * 3.6).rounded(), "lifts": st.lifts, "maxAlt": st.maxAlt.rounded(),
                                // Zeiten in Minuten: netto gefahren, Abfahrt brutto, Lift, Anstehen, Pausen
                                "tNet": (st.netTime / 60).rounded(), "tRun": (st.skiTime / 60).rounded(), "tLift": (st.liftTime / 60).rounded(),
                                "tQueue": (st.queueTime / 60).rounded(), "tPause": (st.pauseTime / 60).rounded(),
                                "climb": st.climbUp.rounded(), "tClimb": (st.climbTime / 60).rounded(),
                                "longRun": (st.longestRun / 100).rounded() / 10,
                                "tDay": ((st.last?.timeIntervalSince(st.first ?? st.last!) ?? 0) / 60).rounded()]
        for (k, v) in km { d[k] = (v * 10).rounded() / 10 }
        return d
    }

    /// Alle bisherigen Skitage (nur Kennzahlen, keine Strecken) für die Rangliste teilen – auf ausdrücklichen Wunsch
    func uploadHistory() {
        guard token != nil else { return }
        Task.detached(priority: .utility) {
            let files = (try? FileManager.default.contentsOfDirectory(at: DayStore.dir, includingPropertiesForKeys: nil)) ?? []
            var n = 0
            for f in files where f.pathExtension == "csv" {
                let id = f.deletingPathExtension().lastPathComponent
                guard id != DemoDay.id else { continue }
                let pts = DayStore.loadPoints(id)
                guard pts.count > 10 else { continue }
                let r = Segmenter.run(pts)
                guard r.stats.runs > 0 else { continue }
                let stats = Social.statsDict(r)
                let resort = await MainActor.run { Notifier.shared.resortNear(pts[pts.count / 2].la, pts[pts.count / 2].lo) ?? "" }
                let (code, _) = await Social.shared.call("PUT", "/v1/days/" + id, ["stats": stats, "shared": true, "resort": resort, "final": false])
                if code == 200 { n += 1 }
            }
            let done = n
            await MainActor.run { Social.shared.deliver("window.msHistoryDone", [done]) }
        }
    }

    /// Spur als Polyline (1e-5 Grad), Punkte nur alle ≥ 15 m – hält die Datei klein
    static func polyline(_ pts: [TP]) -> String {
        var out = "", pla = 0, plo = 0
        var last: CLLocation?
        func enc(_ v: Int) { var x = v < 0 ? ~(v << 1) : v << 1; while x >= 0x20 { out.unicodeScalars.append(UnicodeScalar(UInt8((0x20 | (x & 0x1f)) + 63))); x >>= 5 }; out.unicodeScalars.append(UnicodeScalar(UInt8(x + 63))) }
        for p in pts where p.ac != 4 {
            let c = CLLocation(latitude: p.la, longitude: p.lo)
            if let l = last, l.distance(from: c) < 15 { continue }
            last = c
            let la = Int((p.la * 1e5).rounded()), lo = Int((p.lo * 1e5).rounded())
            enc(la - pla); enc(lo - plo); pla = la; plo = lo
        }
        return out
    }

    // MARK: Einladungs-Link metasnow://invite?c=CODE

    func openURL(_ u: URL) {
        guard let c = URLComponents(url: u, resolvingAgainstBaseURL: false)?.queryItems?.first(where: { $0.name == "c" })?.value,
              c.range(of: "^[A-Za-z0-9_-]{4,40}$", options: .regularExpression) != nil else { return }
        NotificationCenter.default.post(name: .msGoMap, object: nil)
        deliver("window.msInvite", [c])
    }
    /// Ruft eine Karten-Funktion auf, sobald die Karte bereit ist (bis 15 s)
    func deliver(_ fn: String, _ args: [Any], tries: Int = 30) {
        let a = (try? JSONSerialization.data(withJSONObject: args)).flatMap { String(data: $0, encoding: .utf8) } ?? "[]"
        SharedWeb.shared.view?.evaluateJavaScript("(function(a){if(!(\(fn))||!window.__KO||!__KO.map)return 0;\(fn).apply(null,a);return 1})(\(a))") { [weak self] r, _ in
            let ok = (r as? Int) == 1 || (r as? Bool) == true
            guard !ok, tries > 0 else { return }
            Task { @MainActor in try? await Task.sleep(nanoseconds: 500_000_000); self?.deliver(fn, args, tries: tries - 1) }
        }
    }
}

extension Notification.Name { static let msGoMap = Notification.Name("msGoMap") }

extension Social: ASAuthorizationControllerDelegate, ASAuthorizationControllerPresentationContextProviding {
    nonisolated func authorizationController(controller: ASAuthorizationController, didCompleteWithAuthorization auth: ASAuthorization) {
        guard let c = auth.credential as? ASAuthorizationAppleIDCredential, let d = c.identityToken, let tok = String(data: d, encoding: .utf8) else { return }
        let name = c.fullName?.givenName ?? ""
        Task { @MainActor in
            self.deliver("window.msAppleDone", [tok, name])
            self.appleCtl = nil
        }
    }
    nonisolated func authorizationController(controller: ASAuthorizationController, didCompleteWithError error: Error) {
        let cancelled = (error as? ASAuthorizationError)?.code == .canceled
        let m = error.localizedDescription
        Task { @MainActor in
            if !cancelled { self.deliver("window.msAppleFail", [m]) }
            self.appleCtl = nil
        }
    }
    nonisolated func presentationAnchor(for controller: ASAuthorizationController) -> ASPresentationAnchor {
        MainActor.assumeIsolated { SharedWeb.shared.view?.window ?? UIWindow() }
    }
}

/// Nimmt skiAuth / skiShare / skiFav aus der Karte entgegen
final class SocialHandler: NSObject, WKScriptMessageHandler {
    static let shared = SocialHandler()
    func userContentController(_ uc: WKUserContentController, didReceive m: WKScriptMessage) {
        let n = m.name, b = m.body
        Task { @MainActor in Social.shared.handle(n, b) }
    }
}

// MARK: - Mitteilungen: Schneealarm, Saisonstart/-ende, Begrüßung am Skigebiet, Freunde-Push

@MainActor final class Notifier: NSObject, CLLocationManagerDelegate, UNUserNotificationCenterDelegate {
    static let shared = Notifier()
    static let bgId = "de.lasselemmer.skiradar.schnee"
    private let ud = UserDefaults.standard
    private let lm = CLLocationManager()          // nur Gebiets-Überwachung und Besuche (Funkzellen/WLAN, kaum Akku) – nie Dauer-GPS

    // Einstellungen (Info-Tab)
    var snowOn: Bool { get { ud.object(forKey: "n_snow") as? Bool ?? true } set { ud.set(newValue, forKey: "n_snow") } }
    var seasonOn: Bool { get { ud.object(forKey: "n_season") as? Bool ?? true } set { ud.set(newValue, forKey: "n_season"); scheduleSeason() } }
    var greetOn: Bool { get { ud.bool(forKey: "n_greet") } set { ud.set(newValue, forKey: "n_greet"); geoChanged() } }
    /// Bei „Dauerhaft teilen“ ebenfalls Skigebiete überwachen → Erinnerung „Skitag starten“ mit Start-Knopf
    var remindOn: Bool { (ud.object(forKey: "n_go") as? Bool ?? true) && Social.shared.token != nil && Social.shared.shareMode == "always" }
    var geoOn: Bool { greetOn || remindOn }
    func geoChanged() { geoOn ? startGeo() : stopGeo() }

    override init() {
        super.init()
        lm.delegate = self
        lm.allowsBackgroundLocationUpdates = false
    }

    /// beim App-Start (vor dem Ende von didFinishLaunching)
    func setup() {
        UNUserNotificationCenter.current().delegate = self
        let go = UNNotificationAction(identifier: "ms_go", title: NT("goA"), options: [.foreground])
        UNUserNotificationCenter.current().setNotificationCategories([UNNotificationCategory(identifier: "ms_start", actions: [go], intentIdentifiers: [])])
        BGTaskScheduler.shared.register(forTaskWithIdentifier: Notifier.bgId, using: nil) { task in
            Task { @MainActor in
                Notifier.shared.scheduleBG()
                task.expirationHandler = { task.setTaskCompleted(success: false) }
                await Notifier.shared.checkSnow()
                task.setTaskCompleted(success: true)
            }
        }
        NotificationCenter.default.addObserver(forName: UIApplication.didBecomeActiveNotification, object: nil, queue: .main) { _ in
            Task { @MainActor in Notifier.shared.becameActive() }
        }
        NotificationCenter.default.addObserver(forName: UIApplication.didEnterBackgroundNotification, object: nil, queue: .main) { _ in
            Task { @MainActor in Notifier.shared.scheduleBG() }
        }
    }

    private func becameActive() {
        scheduleSeason()
        if geoOn { startGeo() }
        // Standort, den iOS ohnehin schon kennt (kein neues GPS), als „Herkunft“ merken
        if let l = lm.location, Date().timeIntervalSince(l.timestamp) < 3600 { noteAnchor(l.coordinate, l.timestamp) }
        if Date().timeIntervalSince1970 - ud.double(forKey: "n_lastSnowCheck") > 3 * 3600 { Task { await checkSnow() } }
        Task { await Social.shared.registerDevice() }
    }

    /// Mitteilungen erlauben (einmal fragen) und fürs Freunde-Push registrieren
    @discardableResult func ensurePush() -> Bool {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { ok, _ in
            if ok { Task { @MainActor in UIApplication.shared.registerForRemoteNotifications() } }
        }
        return true
    }

    // MARK: Saison

    func scheduleSeason() {
        let c = UNUserNotificationCenter.current()
        c.removePendingNotificationRequests(withIdentifiers: ["season0", "season1"])
        guard seasonOn else { return }
        c.getNotificationSettings { s in
            guard s.authorizationStatus == .authorized || s.authorizationStatus == .provisional else { return }
            DispatchQueue.main.async {
                for (id, m, d, t, b) in [("season0", 12, 14, "s0T", "s0B"), ("season1", 3, 31, "s1T", "s1B")] {
                    let n = UNMutableNotificationContent(); n.title = NT(t); n.body = NT(b); n.sound = .default; n.userInfo = ["link": id == "season0" ? "map" : "days"]
                    let tr = UNCalendarNotificationTrigger(dateMatching: DateComponents(month: m, day: d, hour: 18, minute: 0), repeats: true)
                    c.add(UNNotificationRequest(identifier: id, content: n, trigger: tr))
                }
            }
        }
    }

    // MARK: Schneealarm (Favoriten, aus widget.json – dieselben Zahlen wie im Widget)

    struct Ort: Codable { let n: String; let lat: Double; let lon: Double; let d: [Double]? }
    private var orte: [Ort] = {
        guard let d = UserDefaults.standard.data(forKey: "n_orte"), let o = try? JSONDecoder().decode([Ort].self, from: d) else { return [] }
        return o
    }()

    func scheduleBG() {
        guard snowOn else { return }
        let r = BGAppRefreshTaskRequest(identifier: Notifier.bgId)
        r.earliestBeginDate = Date(timeIntervalSinceNow: 4 * 3600)
        try? BGTaskScheduler.shared.submit(r)
    }

    func checkSnow() async {
        ud.set(Date().timeIntervalSince1970, forKey: "n_lastSnowCheck")
        guard let base = Bundle.main.object(forInfoDictionaryKey: "WetterBaseURL") as? String, let u = URL(string: base + "widget.json"),
              let res = try? await URLSession.shared.data(from: u),
              let j = try? JSONSerialization.jsonObject(with: res.0) as? [String: Any], let rs = j["r"] as? [[String: Any]] else { return }
        let list: [Ort] = rs.compactMap { x in
            guard let n = x["n"] as? String, let la = x["lat"] as? Double, let lo = x["lon"] as? Double else { return nil }
            return Ort(n: n, lat: la, lon: lo, d: (x["d"] as? [Any])?.map { ($0 as? Double) ?? Double(($0 as? Int) ?? 0) })
        }
        if !list.isEmpty { orte = list; ud.set(try? JSONEncoder().encode(list.map { Ort(n: $0.n, lat: $0.lat, lon: $0.lon, d: nil) }), forKey: "n_orte") }
        guard snowOn else { return }
        let favs = (ud.array(forKey: "ms_favs") as? [[String: Any]] ?? []).compactMap { $0["n"] as? String }
        guard !favs.isEmpty else { return }
        var hits: [(n: String, cm: Int, now: Bool)] = []
        var sent = ud.dictionary(forKey: "n_snowSent") as? [String: [Double]] ?? [:]     // Ort → [Zeit, cm]
        let now = Date().timeIntervalSince1970
        for f in favs {
            guard let o = list.first(where: { $0.n == f }), let d = o.d, d.count >= 4 else { continue }
            let today = d[0], soon = d[1] + d[2] + d[3]
            let (cm, isNow): (Double, Bool) = today >= 20 ? (today, true) : soon >= 40 ? (soon, false) : (0, false)
            guard cm > 0 else { continue }
            // pro Ort höchstens alle 3 Tage – außer es kommt deutlich mehr
            if let s = sent[f], now - s[0] < 3 * 86400, cm < s[1] * 1.5 { continue }
            hits.append((f, Int(cm.rounded()), isNow)); sent[f] = [now, cm]
        }
        guard let h = hits.max(by: { $0.cm < $1.cm }) else { return }
        ud.set(sent, forKey: "n_snowSent")
        let n = UNMutableNotificationContent()
        n.title = NT("snowT")
        n.body = String(format: NT(h.now ? "snowNow" : "snowSoon"), "\(h.cm)", h.n) + (hits.count > 1 ? String(format: NT("snowMore"), hits.count - 1) : "")
        n.sound = .default; n.threadIdentifier = "snow"; n.userInfo = ["link": "resort:" + h.n]
        // nachts nicht wecken: zwischen 21 und 7 Uhr erst um 7:30 zeigen
        let hr = Calendar.current.component(.hour, from: Date())
        var trig: UNNotificationTrigger? = nil
        if hr >= 21 || hr < 7 {
            var dc = DateComponents(hour: 7, minute: 30)
            if hr >= 21 { let t = Calendar.current.date(byAdding: .day, value: 1, to: Date())!; dc.year = Calendar.current.component(.year, from: t); dc.month = Calendar.current.component(.month, from: t); dc.day = Calendar.current.component(.day, from: t) }
            trig = UNCalendarNotificationTrigger(dateMatching: dc, repeats: false)
        }
        try? await UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "snow", content: n, trigger: trig))
    }

    func resortNear(_ la: Double, _ lo: Double, km: Double = 8) -> String? {
        let c = CLLocation(latitude: la, longitude: lo)
        var best: (String, Double)?
        for o in orte { let d = c.distance(from: CLLocation(latitude: o.lat, longitude: o.lon)); if d < km * 1000, d < (best?.1 ?? .infinity) { best = (o.n, d) } }
        return best?.0
    }

    // MARK: Begrüßung am Skigebiet (nur Saison, nur wenn man von weiter weg kommt)

    private var inSeason: Bool { let m = Calendar.current.component(.month, from: Date()); return m >= 11 || m <= 4 }

    func startGeo() {
        switch lm.authorizationStatus {
        case .notDetermined: lm.requestWhenInUseAuthorization()
        case .authorizedWhenInUse: lm.requestAlwaysAuthorization()       // iOS fragt einmal nach „Immer“
        case .authorizedAlways:
            lm.startMonitoringVisits()
            refreshRegions()
        default: break
        }
    }
    func stopGeo() {
        lm.stopMonitoringVisits()
        for r in lm.monitoredRegions where r.identifier.hasPrefix("ort:") { lm.stopMonitoring(for: r) }
    }

    /// Bis zu 20 Gebiete überwachen: alle Favoriten + die nächsten Skiorte
    func refreshRegions() {
        guard geoOn, lm.authorizationStatus == .authorizedAlways, CLLocationManager.isMonitoringAvailable(for: CLCircularRegion.self) else { return }
        let favs = (ud.array(forKey: "ms_favs") as? [[String: Any]] ?? []).compactMap { x -> Ort? in
            guard let n = x["n"] as? String, let la = x["lat"] as? Double, let lo = x["lon"] as? Double else { return nil }
            return Ort(n: n, lat: la, lon: lo, d: nil)
        }
        var pick = Array(favs.prefix(20))
        if let ref = lm.location ?? anchor.map({ CLLocation(latitude: $0.la, longitude: $0.lo) }) {
            let near = orte.filter { o in !pick.contains(where: { $0.n == o.n }) }
                .sorted { ref.distance(from: CLLocation(latitude: $0.lat, longitude: $0.lon)) < ref.distance(from: CLLocation(latitude: $1.lat, longitude: $1.lon)) }
            pick += near.prefix(max(0, 20 - pick.count))
        }
        let want = Set(pick.map { "ort:" + $0.n })
        for r in lm.monitoredRegions where r.identifier.hasPrefix("ort:") && !want.contains(r.identifier) { lm.stopMonitoring(for: r) }
        let have = Set(lm.monitoredRegions.map(\.identifier))
        for o in pick where !have.contains("ort:" + o.n) {
            let r = CLCircularRegion(center: CLLocationCoordinate2D(latitude: o.lat, longitude: o.lon), radius: 5000, identifier: "ort:" + o.n)
            r.notifyOnEntry = true; r.notifyOnExit = true
            lm.startMonitoring(for: r)
        }
    }

    /// „Herkunft“: letzter bekannter Ort abseits der Skigebiete
    private var anchor: (la: Double, lo: Double, t: Double)? {
        guard let a = ud.array(forKey: "n_anchor") as? [Double], a.count == 3 else { return nil }
        return (a[0], a[1], a[2])
    }
    private func noteAnchor(_ c: CLLocationCoordinate2D, _ t: Date) {
        guard resortNear(c.latitude, c.longitude, km: 20) == nil, t.timeIntervalSince1970 >= (anchor?.t ?? 0) else { return }
        ud.set([c.latitude, c.longitude, t.timeIntervalSince1970], forKey: "n_anchor")
    }

    private func notify(_ id: String, _ title: String, _ body: String, link: String, start: Bool = false) {
        let n = UNMutableNotificationContent(); n.title = title; n.body = body; n.sound = .default; n.userInfo = ["link": link]
        if start { n.categoryIdentifier = "ms_start" }
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: id, content: n, trigger: nil))
    }

    private func entered(_ name: String) {
        guard inSeason else { return }
        let day = DayStore.id(for: Date())
        var log = ud.dictionary(forKey: "n_greet_log") as? [String: String] ?? [:]
        guard log["in:" + name] != day else { return }
        ud.set(Date().timeIntervalSince1970, forKey: "n_in:" + name)
        let rec = Recorder.shared.recording
        // „Dauerhaft teilen“ an, aber noch nicht aufgezeichnet → einmal am Tag erinnern (egal wie weit man gefahren ist)
        if remindOn, !rec, ud.string(forKey: "n_goDay") != day, (6...15).contains(Calendar.current.component(.hour, from: Date())) {
            ud.set(day, forKey: "n_goDay"); log["in:" + name] = day; ud.set(log, forKey: "n_greet_log")
            notify("go", String(format: NT("goT"), name), NT("goB"), link: "tracker", start: true)
            return
        }
        guard greetOn else { return }
        // nur wenn man von weiter weg kommt (≈ 1–2 h Fahrt): Herkunft > 70 km und aus den letzten 36 h
        if let a = anchor, Date().timeIntervalSince1970 - a.t < 36 * 3600, let o = orte.first(where: { $0.n == name }) {
            let km = CLLocation(latitude: a.la, longitude: a.lo).distance(from: CLLocation(latitude: o.lat, longitude: o.lon)) / 1000
            guard km > 70 else { return }
        } else if anchor != nil { return }
        log["in:" + name] = day; ud.set(log, forKey: "n_greet_log")
        notify("hi", String(format: NT("hiT"), name), NT("hiB"), link: "tracker", start: !rec)
    }

    private func left(_ name: String) {
        guard inSeason, greetOn else { return }
        let t0 = ud.double(forKey: "n_in:" + name), now = Date().timeIntervalSince1970
        guard t0 > 0, now - t0 > 3600, now - t0 < 14 * 3600 else { return }
        let day = DayStore.id(for: Date())
        var log = ud.dictionary(forKey: "n_greet_log") as? [String: String] ?? [:]
        guard log["out:" + name] != day else { return }
        log["out:" + name] = day; ud.set(log, forKey: "n_greet_log")
        ud.removeObject(forKey: "n_in:" + name)
        let st = Recorder.shared.result.stats
        let recToday = (Recorder.shared.points.last.map { now - $0.t < 6 * 3600 } ?? false) && st.runs > 0
        let body = recToday ? String(format: NT("byeStats"), st.runs, Int(st.vertDown.rounded()).formatted(.number.locale(AppLang.locale)), name)
                            : String(format: NT("byeB"), name)
        notify("bye", NT("byeT"), body, link: recToday ? "days" : "map")
    }

    nonisolated func locationManager(_ manager: CLLocationManager, didEnterRegion region: CLRegion) {
        let id = region.identifier
        Task { @MainActor in if id.hasPrefix("ort:") { self.entered(String(id.dropFirst(4))) } }
    }
    nonisolated func locationManager(_ manager: CLLocationManager, didExitRegion region: CLRegion) {
        let id = region.identifier
        Task { @MainActor in if id.hasPrefix("ort:") { self.left(String(id.dropFirst(4))); self.refreshRegions() } }
    }
    nonisolated func locationManager(_ manager: CLLocationManager, didVisit visit: CLVisit) {
        let c = visit.coordinate, t = visit.departureDate == .distantFuture ? visit.arrivalDate : visit.departureDate
        Task { @MainActor in self.noteAnchor(c, t); self.refreshRegions() }
    }
    nonisolated func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {
        Task { @MainActor in if self.geoOn && manager.authorizationStatus == .authorizedAlways { self.startGeo() } }
    }
    nonisolated func locationManager(_ manager: CLLocationManager, didFailWithError error: Error) {}

    // MARK: Mitteilung angetippt / im Vordergrund

    nonisolated func userNotificationCenter(_ c: UNUserNotificationCenter, willPresent n: UNNotification) async -> UNNotificationPresentationOptions {
        [.banner, .sound, .list]
    }
    nonisolated func userNotificationCenter(_ c: UNUserNotificationCenter, didReceive r: UNNotificationResponse) async {
        let link = r.notification.request.content.userInfo["link"] as? String ?? ""
        let go = r.actionIdentifier == "ms_go"
        await MainActor.run {
            if go, !Recorder.shared.recording { Recorder.shared.start() }
            Notifier.shared.open(link)
        }
    }
    func open(_ link: String) {
        switch link {
        case "tracker": NotificationCenter.default.post(name: .msGoTab, object: 1)
        case "days": NotificationCenter.default.post(name: .msGoTab, object: 2)
        case "friends", "feed":
            NotificationCenter.default.post(name: .msGoTab, object: 0)
            Social.shared.deliver("window.msOpenFriends", [link == "feed" ? "feed" : "freunde"])
        default:
            NotificationCenter.default.post(name: .msGoTab, object: 0)
            if link.hasPrefix("day:") { Social.shared.deliver("window.msOpenFriends", ["tag:" + String(link.dropFirst(4))]) }
            if link.hasPrefix("pb:") { Social.shared.deliver("window.msOpenFriends", [link]) }
            if link.hasPrefix("resort:") { Social.shared.deliver("window.msOpenResort", [String(link.dropFirst(7))]) }
        }
    }
}

extension Notification.Name { static let msGoTab = Notification.Name("msGoTab") }

/// App-Delegate: Push-Gerätekennung, Hintergrund-Aufgabe anmelden
final class AppDelegate: NSObject, UIApplicationDelegate {
    func application(_ app: UIApplication, didFinishLaunchingWithOptions o: [UIApplication.LaunchOptionsKey: Any]? = nil) -> Bool {
        MainActor.assumeIsolated {
            Notifier.shared.setup()
            if Social.shared.token != nil { Notifier.shared.ensurePush() }
        }
        return true
    }
    func application(_ app: UIApplication, didRegisterForRemoteNotificationsWithDeviceToken d: Data) {
        MainActor.assumeIsolated { Social.shared.gotDeviceToken(d) }
    }
    func application(_ app: UIApplication, didFailToRegisterForRemoteNotificationsWithError e: Error) {}
}
