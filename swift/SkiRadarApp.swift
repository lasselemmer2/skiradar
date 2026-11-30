import SwiftUI

let accent = Color(red: 0.49, green: 0.77, blue: 1.0)
let night = Color(red: 0.043, green: 0.09, blue: 0.15)

@main
struct SkiRadarApp: App {
    @StateObject private var rec = Recorder.shared
    @StateObject private var store = DayStore.shared
    @UIApplicationDelegateAdaptor(AppDelegate.self) private var appDelegate

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(rec)
                .environmentObject(store)
                .preferredColorScheme(.dark)
                .onAppear { store.reload() }
                .task(priority: .background) { await PisteData.update() }
                .onOpenURL { Social.shared.openURL($0) }      // metasnow://invite?c=… (Einladung von Freunden)
        }
    }
}

struct RootView: View {
    @State private var tab = 0   // Start immer im Schneeradar
    @State private var autoDay: AutoTest.Day?
    @State private var showDisclaimer = !Legal.accepted
    @AppStorage(AppLang.storageKey) private var lang = ""   // Sprachwahl im Info-Tab
    #if DEBUG
    @State private var shotStep = 0
    #endif
    var body: some View {
        TabView(selection: $tab) {
            MapTab()
                .tabItem { Label(L("Schneeradar"), systemImage: "mountain.2") }.tag(0)
            TrackerView()
                .tabItem { Label(L("Tracker"), systemImage: "figure.skiing.downhill") }.tag(1)
            DaysView()
                .tabItem { Label(L("Skitage"), systemImage: "list.bullet.rectangle") }.tag(2)
            InfoView()
                .tabItem { Label(L("Info"), systemImage: "info.circle") }.tag(3)
        }
        .tint(accent)
        .environment(\.locale, AppLang.locale)
        .id(lang)                                            // Sprache gewechselt → alles neu aufbauen
        .fullScreenCover(item: $autoDay) { _ in NavigationStack { DayDetailView(dayId: DemoDay.id, autoPlay: AutoTest.on) } }
        .background(Color.clear.fullScreenCover(isPresented: $showDisclaimer) { DisclaimerView { showDisclaimer = false } })
        .task { if AutoTest.on { await AutoTest.run(tab: $tab, day: $autoDay) } }
        // Mitteilung angetippt / Einladung geöffnet → passenden Tab zeigen
        .onReceive(NotificationCenter.default.publisher(for: .msGoTab)) { n in autoDay = nil; tab = (n.object as? Int) ?? 0 }
        .onReceive(NotificationCenter.default.publisher(for: .msGoMap)) { _ in autoDay = nil; tab = 0 }
        #if DEBUG
        .task {
            guard ShotMode.on else { return }
            Legal.accept(); showDisclaimer = false; if ShotMode.order.contains(4) { DemoDay.install(); DayStore.shared.reload() }; tab = 0
            // automatisch alle `interval` Sekunden zur nächsten Szene (1 … 8, dann von vorn)
            try? await Task.sleep(nanoseconds: 20_000_000_000)
            while !Task.isCancelled {
                NotificationCenter.default.post(name: ShotMode.shake, object: nil)
                try? await Task.sleep(nanoseconds: UInt64(ShotMode.interval) * 1_000_000_000)
            }
        }
        // Zusätzlich: Doppeltipp ganz oben links schaltet weiter (für iPad und echte Geräte)
        .overlay(alignment: .topLeading) {
            if ShotMode.on { Color.clear.frame(width: 64, height: 64).contentShape(Rectangle())
                .onTapGesture(count: 2) { NotificationCenter.default.post(name: ShotMode.shake, object: nil) } }
        }
        .onReceive(NotificationCenter.default.publisher(for: ShotMode.shake)) { _ in
            guard ShotMode.on else { return }
            shotStep = shotStep >= ShotMode.order.count ? 1 : shotStep + 1
            let s = ShotMode.order[shotStep - 1]
            switch s {
            case 4: tab = 2; autoDay = AutoTest.Day()
            case 7: autoDay = nil; tab = 1
            default: autoDay = nil; tab = 0
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.6) { SharedWeb.shared.view?.evaluateJavaScript("window.__shot&&__shot(\(s))", completionHandler: nil) }
            }
        }
        #endif
    }
}

#if DEBUG
/// Screenshot-Modus für den App Store: `on = true` setzen, im Simulator starten,
/// dann mit „Gerät › Schütteln“ (⌃⌘Z) oder Doppeltipp oben links durch die Szenen 1–8 schalten und jeweils ⌘S drücken.
enum ShotMode {
    static let on = false
    static let shake = Notification.Name("SkiRadarShake")
    static let interval = 120
    /// Reihenfolge der Szenen (für Nachaufnahmen einzelne Szenen auswählen)
    static let order = [1, 2, 3, 9, 5, 6]
}
extension UIWindow {
    open override func motionEnded(_ motion: UIEvent.EventSubtype, with event: UIEvent?) {
        if motion == .motionShake { NotificationCenter.default.post(name: ShotMode.shake, object: nil) }
        super.motionEnded(motion, with: event)
    }
}
#endif

/// Farbe je Pistenschwierigkeit (wie auf dem Pistenplan)
func pisteColor(_ d: String?) -> Color {
    switch d ?? "" {
    case "novice": return Color(red: 0.18, green: 0.8, blue: 0.44)
    case "easy": return Color(red: 0.18, green: 0.48, blue: 1)
    case "intermediate": return Color(red: 0.91, green: 0.13, blue: 0.17)
    case "advanced", "expert": return Color(white: 0.08)
    case "freeride": return .orange
    default: return Color(red: 1, green: 0.62, blue: 0.1)
    }
}

func isBlackPiste(_ d: String?) -> Bool { d == "advanced" || d == "expert" }

func pisteLabel(_ d: String?) -> String? {
    switch d ?? "" {
    case "novice": return L("Übung")
    case "easy": return L("blau")
    case "intermediate": return L("rot")
    case "advanced": return L("schwarz")
    case "expert": return L("schwarz (Experte)")
    case "freeride": return L("Skiroute")
    default: return nil
    }
}

struct StatTile: View {
    let value: String
    let label: String
    var icon: String? = nil
    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 4) {
                if let icon { Image(systemName: icon).font(.caption).foregroundStyle(accent) }
                Text(L(label)).font(.caption).foregroundStyle(.secondary)
            }
            Text(value).font(.system(size: 24, weight: .bold, design: .rounded)).minimumScaleFactor(0.6).lineLimit(1)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 14))
    }
}


/// Zeitaufteilung des Tages: Netto-Abfahrt · gestanden in Abfahrten · Lift · Anstehen · Pausen
struct TimeSplit: View {
    let st: DayStats
    var body: some View {
        let parts: [(String, Double, Color)] = [
            ("Netto-Abfahrt", st.netTime, Color(red: 0.25, green: 0.82, blue: 0.48)),
            ("Gestanden", st.standTime, Color(red: 0.25, green: 0.82, blue: 0.48).opacity(0.4)),
            ("Aufstieg", st.climbTime, Color(red: 0.75, green: 0.45, blue: 1.0)),
            ("Lift", st.liftTime, Color(red: 0.39, green: 0.66, blue: 1.0)),
            ("Anstehen", st.queueTime, Color.orange),
            ("Pausen", st.pauseTime, Color.gray),
        ].filter { $0.1 >= 30 }
        let total = max(1, parts.map(\.1).reduce(0, +))
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text(L("Zeitaufteilung")).font(.headline)
                Spacer()
                Text("\(Int((st.netTime / total * 100).rounded())) % " + L("in Fahrt")).font(.caption).foregroundStyle(.secondary)
            }
            GeometryReader { g in
                HStack(spacing: 2) {
                    ForEach(parts.indices, id: \.self) { i in
                        RoundedRectangle(cornerRadius: 3).fill(parts[i].2)
                            .frame(width: max(3, (g.size.width - CGFloat(parts.count - 1) * 2) * parts[i].1 / total))
                    }
                }
            }.frame(height: 14)
            LazyVGrid(columns: [GridItem(.flexible(), alignment: .leading), GridItem(.flexible(), alignment: .leading)], spacing: 4) {
                ForEach(parts.indices, id: \.self) { i in
                    HStack(spacing: 5) {
                        Circle().fill(parts[i].2).frame(width: 8, height: 8)
                        Text(L(parts[i].0)).font(.caption)
                        Text(Fmt.dur(parts[i].1)).font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                    }
                }
            }
        }
        .padding(12)
        .background(.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 14))
    }
}
