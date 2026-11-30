import WidgetKit
import SwiftUI
import AppIntents

// MARK: - Skigebiete (aus orte.json im Widget)

struct Ort: Codable { let n: String; let lat: Double; let lon: Double; let el: Int }
enum Orte {
    static let all: [Ort] = {
        guard let u = Bundle.main.url(forResource: "orte", withExtension: "json"), let d = try? Data(contentsOf: u),
              let a = try? JSONDecoder().decode([Ort].self, from: d) else { return [] }
        return a.sorted { $0.n.localizedCompare($1.n) == .orderedAscending }
    }()
}

struct OrtEntity: AppEntity {
    let id: String
    static var typeDisplayRepresentation: TypeDisplayRepresentation = "Skigebiet"
    static var defaultQuery = OrtQuery()
    var displayRepresentation: DisplayRepresentation { DisplayRepresentation(title: "\(id)") }
}

struct OrtQuery: EntityStringQuery {
    func entities(for identifiers: [String]) async throws -> [OrtEntity] { identifiers.map { OrtEntity(id: $0) } }
    func entities(matching string: String) async throws -> [OrtEntity] {
        Orte.all.filter { $0.n.localizedCaseInsensitiveContains(string) }.map { OrtEntity(id: $0.n) }
    }
    func suggestedEntities() async throws -> [OrtEntity] { Orte.all.map { OrtEntity(id: $0.n) } }
}

struct NeuschneeIntent: WidgetConfigurationIntent {
    static var title: LocalizedStringResource = "Skigebiet"
    static var description = IntentDescription("Neuschnee der nächsten Tage")
    @Parameter(title: "Skigebiet") var ort: OrtEntity?
}

// MARK: - Daten (widget.json, zweimal täglich vom selben GitHub-Job wie das Wetterpaket der App)

struct WData: Codable {
    struct R: Codable { let n: String; let d: [Double?]; let hs: Double?; let p: Double? }
    let ts: Double; let tage: [String]; let r: [R]
}
enum WLoad {
    static let url = URL(string: "https://github.com/lasselemmer2/skiradar/releases/download/wetter/widget.json")!
    static var cache: URL { FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask)[0].appendingPathComponent("widget.json") }
    static func get() async -> WData? {
        var req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20)
        req.setValue("MetaSnow-Widget", forHTTPHeaderField: "User-Agent")
        if let (d, r) = try? await URLSession.shared.data(for: req), (r as? HTTPURLResponse)?.statusCode == 200,
           let w = try? JSONDecoder().decode(WData.self, from: d) {
            try? d.write(to: cache); return w
        }
        if let d = try? Data(contentsOf: cache) { return try? JSONDecoder().decode(WData.self, from: d) }
        return nil
    }
}

/// Alpen-Überblick, solange kein Skigebiet gewählt ist
struct Alpen {
    var peakN = "", peak = 0.0          // meister Neuschnee nächste 7 Tage
    var avg = 0.0, over20 = 0, count = 0 // Ø je Gebiet, Gebiete mit ≥ 20 cm
    var top: [(String, Double)] = []
    var pastPeakN = "", pastPeak = 0.0, pastAvg = 0.0, hasPast = false   // schon gefallen (letzte 7 Tage inkl. heute)
    var depthN = "", depth = 0.0        // größte Schneehöhe
    var days: [Double] = []             // Ø je Tag (für die Balken)
}

struct NSEntry: TimelineEntry {
    let date: Date
    let name: String?
    let tage: [String]
    let d: [Double]
    let hs: Double?
    let ok: Bool
    var alpen: Alpen? = nil
}

struct NSProvider: AppIntentTimelineProvider {
    func placeholder(in context: Context) -> NSEntry {
        NSEntry(date: .now, name: "St. Anton", tage: ["", "", "", "", "", "", ""], d: [12, 25, 4, 0, 0, 8, 15], hs: 85, ok: true)
    }
    func snapshot(for c: NeuschneeIntent, in context: Context) async -> NSEntry {
        context.isPreview ? placeholder(in: context) : await entry(c)
    }
    func timeline(for c: NeuschneeIntent, in context: Context) async -> Timeline<NSEntry> {
        let e = await entry(c)
        return Timeline(entries: [e], policy: .after(Date().addingTimeInterval(3 * 3600)))
    }
    static func k0(_ w: WData) -> Int {
        let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd"; f.timeZone = TimeZone(identifier: "Europe/Zurich")
        let today = f.string(from: Date())
        return w.tage.firstIndex(where: { $0 >= today }) ?? 0
    }
    private func entry(_ c: NeuschneeIntent) async -> NSEntry {
        guard let name = c.ort?.id else {
            guard let w = await WLoad.get() else { return NSEntry(date: .now, name: nil, tage: [], d: [], hs: nil, ok: false) }
            let k0 = Self.k0(w)
            var a = Alpen(), sums: [(String, Double)] = [], past: [(String, Double)] = []
            var perDay = [Double](repeating: 0, count: max(0, w.tage.count - k0)), nDay = [Int](repeating: 0, count: perDay.count)
            for r in w.r {
                let d = r.d[k0...].map { $0 ?? 0 }
                guard !d.isEmpty else { continue }
                let s7 = d.prefix(7).reduce(0, +); sums.append((r.n, s7))
                for (i, v) in d.prefix(perDay.count).enumerated() { perDay[i] += v; nDay[i] += 1 }
                if let p = r.p { past.append((r.n, p + (d.first ?? 0))) }
                if let hs = r.hs, hs > a.depth { a.depth = hs; a.depthN = r.n }
            }
            sums.sort { $0.1 > $1.1 }
            a.count = sums.count; a.avg = sums.isEmpty ? 0 : sums.map { $0.1 }.reduce(0, +) / Double(sums.count)
            a.over20 = sums.filter { $0.1 >= 20 }.count; a.top = Array(sums.prefix(3))
            if let f = sums.first { a.peakN = f.0; a.peak = f.1 }
            if !past.isEmpty { past.sort { $0.1 > $1.1 }; a.hasPast = true; a.pastPeakN = past[0].0; a.pastPeak = past[0].1; a.pastAvg = past.map { $0.1 }.reduce(0, +) / Double(past.count) }
            a.days = zip(perDay, nDay).map { $1 > 0 ? $0 / Double($1) : 0 }
            return NSEntry(date: .now, name: nil, tage: Array(w.tage[k0...]), d: a.days, hs: nil, ok: true, alpen: a)
        }
        guard let w = await WLoad.get(), let r = w.r.first(where: { $0.n == name }) else {
            return NSEntry(date: .now, name: name, tage: [], d: [], hs: nil, ok: false)
        }
        // Tage vor heute (älteres Paket) überspringen
        let k0 = Self.k0(w)
        let tage = Array(w.tage[k0...]), d = r.d[k0...].map { $0 ?? 0 }
        return NSEntry(date: .now, name: name, tage: tage, d: Array(d), hs: r.hs, ok: true)
    }
}

// MARK: - Ansicht

private let snowBlue = Color(red: 0.35, green: 0.66, blue: 1.0)
private func cm(_ x: Double) -> String { "\(Int(x.rounded())) cm" }

struct NeuschneeView: View {
    @Environment(\.widgetFamily) var fam
    let e: NSEntry
    var sum3: Double { e.d.prefix(3).reduce(0, +) }
    var sum7: Double { e.d.prefix(7).reduce(0, +) }
    var body: some View {
        if e.name == nil, let a = e.alpen {
            alpenView(a)
        } else if e.name == nil {
            Text(WTxt.t("pick")).font(.caption).foregroundStyle(.secondary).multilineTextAlignment(.center)
        } else if !e.ok || e.d.isEmpty {
            VStack { Text(e.name ?? "").font(.headline); Text(WTxt.t("nodata")).font(.caption).foregroundStyle(.secondary) }
        } else {
            switch fam {
            case .accessoryInline:
                Text("❄︎ \(e.name!) +\(cm(sum3))")
            case .accessoryRectangular:
                VStack(alignment: .leading, spacing: 1) {
                    Text(e.name!).font(.headline).lineLimit(1)
                    Text("❄︎ +\(cm(sum3)) \(WTxt.t("next3"))").font(.caption)
                    bars(n: 7, h: 14, labels: false)
                }
            case .accessoryCircular:
                VStack(spacing: 0) { Text("❄︎").font(.caption2); Text("\(Int(sum3.rounded()))").font(.title3).bold(); Text("cm").font(.caption2) }
            case .systemSmall:
                VStack(alignment: .leading, spacing: 4) {
                    Text(e.name!).font(.headline).lineLimit(1).minimumScaleFactor(0.7)
                    Text("+\(cm(sum3))").font(.system(size: 30, weight: .bold, design: .rounded)).foregroundStyle(snowBlue)
                    Text("\(WTxt.t("new")) \(WTxt.t("next3"))").font(.caption2).foregroundStyle(.secondary)
                    Spacer(minLength: 2)
                    bars(n: 5, h: 34, labels: true)
                }
            default:
                VStack(alignment: .leading, spacing: 6) {
                    HStack(alignment: .firstTextBaseline) {
                        Text(e.name!).font(.headline).lineLimit(1)
                        Spacer()
                        if let hs = e.hs { Text("\(WTxt.t("depth")) \(Int(hs)) cm").font(.caption).foregroundStyle(.secondary) }
                    }
                    HStack(alignment: .firstTextBaseline, spacing: 6) {
                        Text("+\(cm(sum7))").font(.system(size: 26, weight: .bold, design: .rounded)).foregroundStyle(snowBlue)
                        Text("\(WTxt.t("new")) \(WTxt.t("next7"))").font(.caption).foregroundStyle(.secondary)
                    }
                    bars(n: 7, h: 52, labels: true)
                }
            }
        }
    }
    @ViewBuilder func alpenView(_ a: Alpen) -> some View {
        switch fam {
        case .accessoryInline:
            Text(a.peak < 1 ? "❄︎ \(WTxt.t("dry"))" : "❄︎ \(a.peakN) +\(cm(a.peak))")
        case .accessoryCircular:
            VStack(spacing: 0) { Text("❄︎").font(.caption2); Text("\(Int(a.peak.rounded()))").font(.title3).bold(); Text("cm").font(.caption2) }
        case .accessoryRectangular:
            VStack(alignment: .leading, spacing: 1) {
                Text("❄︎ \(WTxt.t("alps")) · 7 \(WTxt.t("d"))").font(.headline).lineLimit(1)
                Text("\(WTxt.t("peak")): \(a.peakN) +\(cm(a.peak))").font(.caption).lineLimit(1)
                Text("Ø +\(cm(a.avg)) · \(a.over20)× ≥ 20 cm").font(.caption2).lineLimit(1)
            }
        case .systemSmall where a.peak < 1:
            VStack(alignment: .leading, spacing: 4) {
                Text("❄︎ \(WTxt.t("alps")) · 7 \(WTxt.t("d"))").font(.caption).foregroundStyle(.secondary)
                Text(WTxt.t("dry")).font(.headline).lineLimit(2).minimumScaleFactor(0.7)
                Spacer(minLength: 2)
                if a.depth > 0 { Text("\(WTxt.t("deepest")):").font(.caption2).foregroundStyle(.secondary); Text("\(a.depthN) \(Int(a.depth)) cm").font(.caption).bold().lineLimit(1) }
            }
        case .systemSmall:
            VStack(alignment: .leading, spacing: 3) {
                Text("❄︎ \(WTxt.t("alps")) · 7 \(WTxt.t("d"))").font(.caption).foregroundStyle(.secondary)
                Text(a.peakN).font(.headline).lineLimit(1).minimumScaleFactor(0.7)
                Text("+\(cm(a.peak))").font(.system(size: 28, weight: .bold, design: .rounded)).foregroundStyle(snowBlue)
                Text("Ø +\(cm(a.avg)) · \(a.over20)× ≥ 20").font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                Spacer(minLength: 2)
                bars(n: 5, h: 26, labels: true)
            }
        default:
            VStack(alignment: .leading, spacing: 5) {
                HStack(alignment: .firstTextBaseline) {
                    Text("❄︎ \(WTxt.t("alps"))").font(.headline)
                    Spacer()
                    if a.depth > 0 { Text("\(WTxt.t("deepest")): \(a.depthN) \(Int(a.depth)) cm").font(.caption2).foregroundStyle(.secondary).lineLimit(1) }
                }
                HStack(alignment: .top, spacing: 12) {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(WTxt.t("coming")).font(.caption2).foregroundStyle(.secondary)
                        if a.peak < 1 { Text(WTxt.t("dry")).font(.subheadline).bold().lineLimit(2) } else {
                        Text("+\(cm(a.peak))").font(.system(size: 22, weight: .bold, design: .rounded)).foregroundStyle(snowBlue)
                        Text(a.peakN).font(.caption).lineLimit(1) }
                        Text("Ø +\(cm(a.avg)) · \(a.over20)× ≥ 20 cm").font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                    }
                    if a.hasPast {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(WTxt.t("fallen")).font(.caption2).foregroundStyle(.secondary)
                            Text("+\(cm(a.pastPeak))").font(.system(size: 22, weight: .bold, design: .rounded)).foregroundStyle(.white.opacity(0.9))
                            Text(a.pastPeakN).font(.caption).lineLimit(1)
                            Text("Ø +\(cm(a.pastAvg))").font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                        }
                    } else {
                        VStack(alignment: .leading, spacing: 2) {
                            Text(WTxt.t("top3")).font(.caption2).foregroundStyle(.secondary)
                            ForEach(a.top.indices, id: \.self) { i in Text("\(a.top[i].0) +\(Int(a.top[i].1.rounded()))").font(.caption).lineLimit(1) }
                        }
                    }
                }
                bars(n: 7, h: 22, labels: true)
            }
        }
    }
    func bars(n: Int, h: CGFloat, labels: Bool) -> some View {
        let v = Array(e.d.prefix(n)), mx = max(10, v.max() ?? 0)
        return HStack(alignment: .bottom, spacing: 4) {
            ForEach(v.indices, id: \.self) { i in
                VStack(spacing: 2) {
                    if labels { Text(v[i] >= 1 ? "\(Int(v[i].rounded()))" : "–").font(.system(size: 9, weight: .semibold)).foregroundStyle(v[i] >= 1 ? Color.primary : Color.secondary) }
                    RoundedRectangle(cornerRadius: 2).fill(v[i] >= 1 ? snowBlue : Color.secondary.opacity(0.25))
                        .frame(height: max(2, h * CGFloat(v[i] / mx)))
                    if labels, i < e.tage.count { Text(WTxt.day(e.tage[i])).font(.system(size: 9)).foregroundStyle(.secondary) }
                }.frame(maxWidth: .infinity)
            }
        }.frame(height: h + (labels ? 26 : 0), alignment: .bottom)
    }
}

struct NeuschneeWidget: Widget {
    var body: some WidgetConfiguration {
        AppIntentConfiguration(kind: "Neuschnee", intent: NeuschneeIntent.self, provider: NSProvider()) { e in
            NeuschneeView(e: e).containerBackground(for: .widget) {
                LinearGradient(colors: [Color(red: 0.05, green: 0.1, blue: 0.18), Color(red: 0.08, green: 0.16, blue: 0.28)], startPoint: .top, endPoint: .bottom)
            }
        }
        .configurationDisplayName(WTxt.t("wname"))
        .description(WTxt.t("wdesc"))
        .supportedFamilies([.systemSmall, .systemMedium, .accessoryRectangular, .accessoryInline, .accessoryCircular])
    }
}
