import Foundation
import CoreLocation

/// Ein aufgezeichneter GPS-Punkt (kompakt, wird als CSV-Zeile gespeichert)
struct TP {
    var t: Double      // Unix-Zeit (s)
    var la: Double     // Breite
    var lo: Double     // Länge
    var al: Double     // GPS-Höhe (m)
    var ba: Double?    // Barometer, relative Höhe seit Sessionstart (m)
    var ha: Double     // horizontale Genauigkeit (m)
    var va: Double     // vertikale Genauigkeit (m)
    var sp: Double     // GPS-Geschwindigkeit (m/s), -1 = unbekannt
    var ac: Int        // Bewegungsart: 0 ?, 1 steht, 2 geht, 3 läuft, 4 Auto, 5 Rad

    var coord: CLLocationCoordinate2D { .init(latitude: la, longitude: lo) }
    var date: Date { Date(timeIntervalSince1970: t) }

    var csv: String {
        let b = ba.map { String(format: "%.2f", $0) } ?? ""
        return String(format: "%.1f,%.6f,%.6f,%.1f,", t, la, lo, al) + b + String(format: ",%.0f,%.0f,%.2f,%d", ha, va, sp, ac)
    }

    init(t: Double, la: Double, lo: Double, al: Double, ba: Double?, ha: Double, va: Double, sp: Double, ac: Int) {
        self.t = t; self.la = la; self.lo = lo; self.al = al; self.ba = ba; self.ha = ha; self.va = va; self.sp = sp; self.ac = ac
    }

    init?(csv line: Substring) {
        let f = line.split(separator: ",", omittingEmptySubsequences: false)
        guard f.count >= 9, let t = Double(f[0]), let la = Double(f[1]), let lo = Double(f[2]), let al = Double(f[3]) else { return nil }
        self.t = t; self.la = la; self.lo = lo; self.al = al
        self.ba = f[4].isEmpty ? nil : Double(f[4])
        self.ha = Double(f[5]) ?? 30; self.va = Double(f[6]) ?? 30
        self.sp = Double(f[7]) ?? -1; self.ac = Int(f[8]) ?? 0
    }
}

enum SegKind: String, Codable {
    case run, lift, climb, pause, drive

    var label: String {
        switch self {
        case .run: return L("Abfahrt")
        case .lift: return L("Lift")
        case .climb: return L("Aufstieg")
        case .pause: return L("Pause")
        case .drive: return L("Auto")
        }
    }
    var icon: String {
        switch self {
        case .run: return "figure.skiing.downhill"
        case .lift: return "cablecar"
        case .climb: return "figure.hiking"
        case .pause: return "pause.circle"
        case .drive: return "car"
        }
    }
}

struct Segment: Identifiable {
    let id: Int
    var kind: SegKind
    var i0: Int
    var i1: Int
    var start: Date
    var end: Date
    var dist: Double = 0        // horizontal (m)
    var up: Double = 0          // Höhenmeter hoch (m)
    var down: Double = 0        // Höhenmeter runter (m)
    var altStart: Double = 0
    var altEnd: Double = 0
    var vmax: Double = 0        // m/s
    var vavg: Double = 0        // m/s (nur Bewegungszeit)
    var isQueue = false         // Pause direkt vor einem Lift = Anstehen
    var name: String?           // Piste/Lift aus OpenStreetMap
    var diff: String?           // piste:difficulty bzw. Lifttyp
    var number = 0              // Abfahrt Nr. / Lift Nr.

    var duration: TimeInterval { end.timeIntervalSince(start) }
}

struct DayStats {
    var runs = 0, lifts = 0
    var skiDist = 0.0, liftDist = 0.0, climbDist = 0.0
    var vertDown = 0.0, liftUp = 0.0, climbUp = 0.0
    var skiTime = 0.0, liftTime = 0.0, queueTime = 0.0, pauseTime = 0.0, climbTime = 0.0
    var netTime = 0.0          // Netto-Abfahrtzeit: nur in Bewegung (ohne Stehen auf der Piste)
    var standTime: Double { max(0, skiTime - netTime) }   // in Abfahrten gestanden
    var vmax = 0.0, vavgRuns = 0.0
    var longestRun = 0.0, longestDrop = 0.0
    var maxAlt = 0.0, minAlt = 0.0
    var first: Date?, last: Date?

    init() {}

    init(segments: [Segment], alt: [Double]) {
        var movingRunTime = 0.0
        for s in segments {
            switch s.kind {
            case .run:
                runs += 1; skiDist += s.dist; vertDown += s.down; skiTime += s.duration
                vmax = max(vmax, s.vmax); longestRun = max(longestRun, s.dist); longestDrop = max(longestDrop, s.down)
                if s.vavg > 0 { movingRunTime += s.dist / s.vavg }
            case .lift:
                lifts += 1; liftDist += s.dist; liftUp += s.up; liftTime += s.duration
            case .climb:
                climbDist += s.dist; climbUp += s.up; climbTime += s.duration
            case .pause:
                if s.isQueue { queueTime += s.duration } else { pauseTime += s.duration }
            case .drive: break
            }
        }
        vavgRuns = movingRunTime > 0 ? skiDist / movingRunTime : 0
        netTime = min(movingRunTime, skiTime)
        let active = segments.filter { $0.kind != .drive }
        first = active.first?.start; last = active.last?.end
        var idx: [Int] = []
        for s in active { idx.append(contentsOf: s.i0...s.i1) }
        if let mx = idx.map({ alt[$0] }).max(), let mn = idx.map({ alt[$0] }).min() { maxAlt = mx; minAlt = mn }
    }
}

// MARK: - Formatierung

enum Fmt {
    static func km(_ m: Double) -> String { m >= 10000 ? String(format: "%.0f km", m / 1000) : (m / 1000).formatted(.number.precision(.fractionLength(1)).locale(AppLang.locale)) + " km" }
    static func kmh(_ ms: Double) -> String { String(format: "%.0f km/h", ms * 3.6) }
    static func hm(_ m: Double) -> String { "\(Int(m.rounded()).formatted(.number.locale(AppLang.locale))) m" }
    static func dur(_ s: Double) -> String {
        let m = Int(s / 60)
        return m >= 60 ? "\(m / 60) h \(String(format: "%02d", m % 60)) min" : "\(m) min"
    }
    // Formatierer je Sprache zwischengespeichert, damit ein Sprachwechsel im Info-Tab sofort greift
    private static var cache: [String: DateFormatter] = [:]
    private static func fmt(_ k: String, _ make: (DateFormatter) -> Void) -> DateFormatter {
        let key = k + AppLang.code
        if let f = cache[key] { return f }
        let f = DateFormatter(); f.locale = AppLang.locale; make(f); cache[key] = f; return f
    }
    static var time: DateFormatter { fmt("t") { $0.dateFormat = "HH:mm" } }
    static var day: DateFormatter { fmt("d") { $0.setLocalizedDateFormatFromTemplate("EEEEdMMMMyyyy") } }
    static let id: DateFormatter = { let f = DateFormatter(); f.locale = Locale(identifier: "en_US_POSIX"); f.dateFormat = "yyyy-MM-dd"; return f }()
}

// MARK: - Geometrie

enum Geo {
    static func dist(_ a: TP, _ b: TP) -> Double { dist(a.la, a.lo, b.la, b.lo) }
    static func dist(_ la1: Double, _ lo1: Double, _ la2: Double, _ lo2: Double) -> Double {
        let r = 6371000.0, k = Double.pi / 180
        let dla = (la2 - la1) * k, dlo = (lo2 - lo1) * k
        let x = sin(dla / 2) * sin(dla / 2) + cos(la1 * k) * cos(la2 * k) * sin(dlo / 2) * sin(dlo / 2)
        return 2 * r * asin(min(1, sqrt(x)))
    }
}
