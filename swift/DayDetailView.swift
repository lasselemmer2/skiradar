import SwiftUI
import MapKit

struct DayDetailView: View {
    let dayId: String
    var autoPlay = false
    @EnvironmentObject var store: DayStore
    @Environment(\.dismiss) private var dismiss

    @State private var points: [TP] = []
    @State private var result = Segmenter.Result(segments: [], alt: [], stats: DayStats())
    @State private var segs: [Segment] = []
    @State private var resort: String?
    @State private var osmState = ""
    @State private var position: MapCameraPosition = .automatic
    @State private var selected: Int?
    @State private var replay: Double = 0
    @State private var playing = false
    @State private var show3D = true
    @State private var showPauses = false
    @State private var gpxURL: URL?
    @State private var fitURL: URL?
    @State private var confirmDelete = false
    private let timer = Timer.publish(every: 0.1, on: .main, in: .common).autoconnect()   // 10 Bilder/s reichen, spart Speicher & Akku
    private let coordCache = CoordCache()

    var st: DayStats { result.stats }
    var visible: [Segment] { segs.filter { $0.kind != .drive && (showPauses || $0.kind != .pause) } }

    var body: some View {
        ScrollView {
            VStack(spacing: 14) {
                map.frame(height: 430).clipShape(RoundedRectangle(cornerRadius: 18))
                replayBar
                if let resort { Label(resort, systemImage: "mountain.2.fill").font(.headline).foregroundStyle(accent).frame(maxWidth: .infinity, alignment: .leading) }
                stats
                timeline
                if !osmState.isEmpty { Text(osmState).font(.footnote).foregroundStyle(.secondary) }
            }
            .padding()
        }
        .background(night.ignoresSafeArea())
        .navigationTitle(dayId == DemoDay.id ? L("Demo-Skitag (simuliert)") : Fmt.day.string(from: Fmt.id.date(from: dayId) ?? Date()))
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Menu {
                    Toggle(L("3D-Gelände"), isOn: $show3D)
                    Toggle(L("Pausen in der Liste"), isOn: $showPauses)
                    if let fitURL { ShareLink(item: fitURL) { Label(L("Für Strava & Garmin exportieren (FIT)"), systemImage: "square.and.arrow.up") } }
                    if let gpxURL { ShareLink(item: gpxURL) { Label(L("Als GPX exportieren"), systemImage: "square.and.arrow.up") } }
                    Button(L("Pisten-Namen neu laden"), systemImage: "arrow.clockwise") { try? FileManager.default.removeItem(at: OSM.cacheURL(dayId)); Task { await loadOSM() } }
                    Button(L("Tag löschen"), systemImage: "trash", role: .destructive) { confirmDelete = true }
                } label: { Image(systemName: "ellipsis.circle") }
            }
        }
        .confirmationDialog(L("Diesen Skitag endgültig löschen?"), isPresented: $confirmDelete, titleVisibility: .visible) {
            Button(L("Löschen"), role: .destructive) { store.delete(dayId); dismiss() }
        }
        .task { await load() }
        .onReceive(timer) { _ in
            guard playing, !points.isEmpty else { return }
            replay += 0.003
            if AutoTest.on, Int(replay / 0.003) % 30 == 0 { AutoTest.log("Replay \(Int(replay * 100)) %, Speicher \(AutoTest.memMB()) MB") }
            if replay >= 1 { replay = 1; playing = false; if AutoTest.on { AutoTest.log("REPLAY FERTIG ohne Absturz, Speicher \(AutoTest.memMB()) MB") } }
        }
    }

    // MARK: Karte

    var replayIndex: Int? {
        guard !points.isEmpty, replay > 0 else { return nil }
        let t0 = points.first!.t, t1 = points.last!.t, t = t0 + (t1 - t0) * replay
        var lo = 0, hi = points.count - 1
        while lo < hi { let m = (lo + hi) / 2; if points[m].t < t { lo = m + 1 } else { hi = m } }
        return lo
    }

    var map: some View {
        Map(position: $position) {
            ForEach(visible.filter { $0.kind != .pause }) { s in
                let coords = coordinates(s)
                if s.kind == .run, isBlackPiste(s.diff) {
                    MapPolyline(coordinates: coords).stroke(.white.opacity(0.9), lineWidth: selected == s.id ? 9 : 6)
                }
                MapPolyline(coordinates: coords)
                    .stroke(color(s).opacity(selected == nil || selected == s.id ? 1 : 0.35),
                            style: StrokeStyle(lineWidth: s.kind == .run ? (selected == s.id ? 6 : 4) : 3, lineCap: .round, lineJoin: .round,
                                               dash: s.kind == .lift ? [7, 5] : []))
            }
            if let i = replayIndex {
                Annotation("", coordinate: points[i].coord) {
                    ZStack {
                        Circle().fill(accent.opacity(0.3)).frame(width: 30, height: 30)
                        Circle().fill(accent).frame(width: 14, height: 14).overlay(Circle().stroke(.white, lineWidth: 2))
                    }
                }
            }
        }
        .mapStyle(show3D ? .imagery(elevation: .realistic) : .hybrid(elevation: .flat))
        .mapControls { MapCompass(); MapPitchToggle(); MapScaleView() }
    }

    func coordinates(_ s: Segment) -> [CLLocationCoordinate2D] {
        if coordCache.n == points.count, let c = coordCache.c[s.i0 * 1_000_003 + s.i1] { return c }
        if coordCache.n != points.count { coordCache.c = [:]; coordCache.n = points.count }
        let c = buildCoordinates(s); coordCache.c[s.i0 * 1_000_003 + s.i1] = c; return c
    }

    func buildCoordinates(_ s: Segment) -> [CLLocationCoordinate2D] {
        let step = max(1, (s.i1 - s.i0) / 400)
        var c = stride(from: s.i0, through: s.i1, by: step).map { points[$0].coord }
        if c.last.map({ $0.latitude != points[s.i1].la }) ?? false { c.append(points[s.i1].coord) }
        return c
    }

    func color(_ s: Segment) -> Color {
        switch s.kind {
        case .run: return pisteColor(s.diff)
        case .lift: return .white
        case .climb: return .purple
        default: return .gray
        }
    }

    var replayBar: some View {
        HStack(spacing: 12) {
            Button { if replay >= 1 { replay = 0 }; playing.toggle() } label: {
                Image(systemName: playing ? "pause.fill" : "play.fill").frame(width: 40, height: 40)
                    .background(accent, in: Circle()).foregroundStyle(night)
            }
            Slider(value: $replay, in: 0...1)
            Text(replayIndex.map { Fmt.time.string(from: points[$0].date) } ?? "–:–").monospacedDigit().frame(width: 50)
        }
    }

    // MARK: Statistik

    @ViewBuilder var stats: some View {
        LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible()), GridItem(.flexible())], spacing: 8) {
            StatTile(value: Fmt.km(st.skiDist), label: "Ski")
            StatTile(value: Fmt.km(st.liftDist), label: "Lift")
            StatTile(value: "\(st.runs)", label: "Abfahrten")
            StatTile(value: Fmt.hm(st.vertDown), label: "Höhe ↓")
            StatTile(value: Fmt.kmh(st.vmax), label: "Top-Speed")
            StatTile(value: Fmt.kmh(st.vavgRuns), label: "Ø Abfahrt")
            StatTile(value: Fmt.dur(st.netTime), label: "Netto-Abfahrt")
            StatTile(value: Fmt.dur(st.skiTime), label: "Abfahrtzeit")
            StatTile(value: Fmt.dur(st.liftTime), label: "Im Lift")
            StatTile(value: Fmt.dur(st.queueTime), label: "Anstehen")
            StatTile(value: Fmt.dur(st.pauseTime), label: "Pausen")
            if st.climbUp > 0 {
                StatTile(value: Fmt.hm(st.climbUp), label: "Aufstieg ↑")
                StatTile(value: Fmt.dur(st.climbTime), label: "Aufstiegszeit")
                StatTile(value: st.climbTime > 60 ? "\(Int((st.climbUp / st.climbTime * 3600).rounded())) Hm/h" : "–", label: "Ø Aufstieg")
            }
            StatTile(value: Fmt.km(st.longestRun), label: "Längste")
            StatTile(value: Fmt.hm(st.maxAlt), label: "Höchster Pkt.")
            StatTile(value: st.first.map { Fmt.time.string(from: $0) + "–" + Fmt.time.string(from: st.last ?? $0) } ?? "–", label: "Unterwegs")
        }
        if st.skiTime > 0 { TimeSplit(st: st).padding(.top, 6) }
    }

    // MARK: Zeitleiste

    var timeline: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(L("Ablauf")).font(.title3.bold()).padding(.bottom, 8)
            ForEach(visible) { s in
                Button {
                    selected = selected == s.id ? nil : s.id
                    if selected != nil {
                        let c = coordinates(s)
                        let la = c.map(\.latitude), lo = c.map(\.longitude)
                        if let a = la.min(), let b = la.max(), let x = lo.min(), let y = lo.max() {
                            let center = CLLocationCoordinate2D(latitude: (a + b) / 2, longitude: (x + y) / 2)
                            let d = max(Geo.dist(a, x, b, y), 400)
                            withAnimation { position = .camera(MapCamera(centerCoordinate: center, distance: d * 2.2, heading: 0, pitch: 55)) }
                        }
                    }
                } label: { segRow(s) }
                .buttonStyle(.plain)
                Divider().opacity(0.3)
            }
        }
    }

    func segRow(_ s: Segment) -> some View {
        HStack(alignment: .top, spacing: 12) {
            Text(Fmt.time.string(from: s.start)).font(.subheadline.monospacedDigit()).foregroundStyle(.secondary).frame(width: 46, alignment: .leading)
            Image(systemName: s.isQueue ? "person.3" : s.kind.icon)
                .frame(width: 26).foregroundStyle(iconColor(s))
            VStack(alignment: .leading, spacing: 2) {
                Text(title(s)).font(.headline).lineLimit(2)
                Text(detail(s)).font(.subheadline).foregroundStyle(.secondary)
            }
            Spacer(minLength: 0)
        }
        .padding(.vertical, 10)
        .background(selected == s.id ? accent.opacity(0.12) : .clear)
        .contentShape(Rectangle())
    }

    func iconColor(_ s: Segment) -> Color {
        guard s.kind == .run else { return .secondary }
        if s.diff == nil { return accent }
        return isBlackPiste(s.diff) ? .white : pisteColor(s.diff)
    }

    func title(_ s: Segment) -> String {
        switch s.kind {
        case .run:
            var t = String(format: L("Abfahrt %d"), s.number)
            if let n = s.name { t += " · " + n }
            if let l = pisteLabel(s.diff) { t += " (\(l))" }
            return t
        case .lift: return s.name.map { "\($0)" + (s.diff.map { " · \($0)" } ?? "") } ?? String(format: L("Lift %d"), s.number)
        case .climb: return L("Aufstieg")
        case .pause: return s.isQueue ? L("Anstehen") : L("Pause")
        case .drive: return L("Autofahrt")
        }
    }

    func detail(_ s: Segment) -> String {
        let d = Fmt.dur(s.duration)
        switch s.kind {
        case .run: return "\(d) · \(Fmt.km(s.dist)) · −\(Fmt.hm(s.down)) · max \(Fmt.kmh(s.vmax)) · Ø \(Fmt.kmh(s.vavg))"
        case .lift: return "\(d) · +\(Fmt.hm(s.altEnd - s.altStart)) · \(Fmt.km(s.dist)) · \(L("bis")) \(Fmt.hm(s.altEnd))"
        case .climb: return "\(d) · +\(Fmt.hm(s.up)) · \(Fmt.km(s.dist))"
        default: return d
        }
    }

    // MARK: Laden

    func load() async {
        let id = dayId
        let (p, r) = await Task.detached { () -> ([TP], Segmenter.Result) in
            let p = DayStore.loadPoints(id); return (p, Segmenter.run(p))
        }.value
        points = p; result = r; segs = r.segments
        gpxURL = await Task.detached { DayStore.gpx(id) }.value
        fitURL = await Task.detached { FitExport.write(id: id, points: p, result: r) }.value
        if !p.isEmpty {
            let la = p.map(\.la), lo = p.map(\.lo)
            let center = CLLocationCoordinate2D(latitude: (la.min()! + la.max()!) / 2, longitude: (lo.min()! + lo.max()!) / 2)
            let d = max(Geo.dist(la.min()!, lo.min()!, la.max()!, lo.max()!), 1500)
            position = .camera(MapCamera(centerCoordinate: center, distance: min(d * 2.0, 60000), heading: 0, pitch: 50))
        }
        if autoPlay { replay = 0; playing = true; AutoTest.log("REPLAY START, Punkte: \(p.count), Speicher \(AutoTest.memMB()) MB") }
        await loadOSM()
    }

    func loadOSM() async {
        guard !points.isEmpty else { return }
        osmState = L("Lade Pisten- und Liftnamen aus OpenStreetMap …")
        do {
            let c = try await OSM.load(dayId: dayId, points: points.filter { $0.ac != 4 })
            let pts = points, base = result.segments
            segs = await Task.detached { OSM.annotate(base, pts, c.ways) }.value
            resort = c.resort
            osmState = c.ways.isEmpty ? L("Keine Pisten aus OpenStreetMap in diesem Gebiet gefunden.") : ""
        } catch {
            osmState = L("Pisten-Namen gerade nicht ladbar (OpenStreetMap-Server ausgelastet). Über ••• später neu laden.")
        }
    }
}

/// Linien nur einmal berechnen (sonst bei jedem Abspiel-Schritt neu → viel Speicher)
final class CoordCache { var n = -1; var c: [Int: [CLLocationCoordinate2D]] = [:] }
