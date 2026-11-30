import SwiftUI
import CoreLocation

struct TrackerView: View {
    @EnvironmentObject var rec: Recorder
    @State private var confirmStop = false

    var st: DayStats { rec.result.stats }

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 16) {
                    liveCard
                    if rec.recording { speedCard }
                    if rec.recording && (rec.auth == .denied || rec.auth == .restricted) { permissionHint }
                    LazyVGrid(columns: [GridItem(.flexible()), GridItem(.flexible())], spacing: 10) {
                        StatTile(value: Fmt.km(st.skiDist), label: "Ski gefahren", icon: "figure.skiing.downhill")
                        StatTile(value: Fmt.km(st.liftDist), label: "Lift gefahren", icon: "cablecar")
                        StatTile(value: "\(st.runs)", label: "Abfahrten", icon: "number")
                        StatTile(value: Fmt.hm(st.vertDown), label: "Höhenmeter ↓", icon: "arrow.down.right")
                        StatTile(value: Fmt.kmh(st.vmax), label: "Top-Speed", icon: "speedometer")
                        StatTile(value: Fmt.kmh(st.vavgRuns), label: "Ø Abfahrt", icon: "gauge.with.dots.needle.33percent")
                        StatTile(value: Fmt.dur(st.netTime), label: "Netto-Abfahrtzeit", icon: "stopwatch")
                        StatTile(value: Fmt.dur(st.skiTime), label: "Abfahrtzeit", icon: "clock")
                        StatTile(value: Fmt.dur(st.liftTime), label: "Zeit im Lift", icon: "clock.arrow.circlepath")
                        StatTile(value: Fmt.dur(st.queueTime), label: "Anstehen", icon: "person.3")
                        StatTile(value: Fmt.dur(st.pauseTime), label: "Pausen", icon: "cup.and.saucer")
                        StatTile(value: Fmt.hm(st.maxAlt), label: "Höchster Punkt", icon: "mountain.2")
                        if st.climbUp > 0 {
                            StatTile(value: Fmt.hm(st.climbUp), label: "Aufstieg ↑", icon: "figure.hiking")
                            StatTile(value: Fmt.km(st.climbDist), label: "Aufstieg Strecke", icon: "figure.hiking")
                            StatTile(value: Fmt.dur(st.climbTime), label: "Aufstiegszeit", icon: "timer")
                            StatTile(value: st.climbTime > 60 ? "\(Int((st.climbUp / st.climbTime * 3600).rounded())) Hm/h" : "–", label: "Ø Aufstieg", icon: "arrow.up.right")
                        }
                    }
                    if st.skiTime > 0 { TimeSplit(st: st) }
                    if !rec.result.segments.isEmpty {
                        NavigationLink {
                            DayDetailView(dayId: DayStore.id(for: Date()))
                        } label: {
                            Label(L("Heutigen Tag auf der Karte ansehen"), systemImage: "map")
                                .frame(maxWidth: .infinity).padding(14)
                                .background(.white.opacity(0.08), in: RoundedRectangle(cornerRadius: 14))
                        }
                    }
                    Text(L("Die App erkennt selbst, ob du Lift fährst, abfährst, aufsteigst oder im Auto sitzt. Einfach morgens starten, Handy in die Tasche, abends stoppen."))
                        .font(.footnote).foregroundStyle(.secondary).multilineTextAlignment(.center).padding(.top, 4)
                }
                .padding()
            }
            .background(night.ignoresSafeArea())
            .navigationTitle(L("Heute"))
            .safeAreaInset(edge: .bottom) { recordButton.padding(.horizontal).padding(.bottom, 8) }
            .confirmationDialog(L("Aufzeichnung beenden?"), isPresented: $confirmStop, titleVisibility: .visible) {
                Button(L("Beenden"), role: .destructive) { rec.stop() }
            }
        }
    }

    var liveCard: some View {
        HStack(spacing: 16) {
            ZStack {
                Circle().fill(rec.recording ? liveColor.opacity(0.25) : .white.opacity(0.06)).frame(width: 84, height: 84)
                Image(systemName: rec.recording ? rec.live.icon : "pause.fill").font(.system(size: 34)).foregroundStyle(rec.recording ? liveColor : .secondary)
            }
            VStack(alignment: .leading, spacing: 4) {
                Text(rec.recording ? rec.live.label : L("Nicht aktiv")).font(.title2.bold())
                if rec.recording {
                    Text(verbatim: "\(Fmt.kmh(rec.speed)) · \(Fmt.hm(rec.altitude))").font(.headline).foregroundStyle(.secondary)
                    if let f = rec.lastFix {
                        Text(verbatim: "GPS ± \(Int(rec.accuracy)) m · \(Fmt.time.string(from: f))").font(.caption).foregroundStyle(.secondary)
                    } else {
                        Text(L("Warte auf GPS …")).font(.caption).foregroundStyle(.secondary)
                    }
                } else {
                    Text(L("Tippe auf Start, wenn du loslegst.")).font(.subheadline).foregroundStyle(.secondary)
                }
            }
            Spacer()
        }
        .padding(16)
        .background(.white.opacity(0.06), in: RoundedRectangle(cornerRadius: 20))
    }

    /// Großer Tacho: aktuelle Geschwindigkeit, dazu Top-Speed heute und Höhe
    var speedCard: some View {
        HStack(alignment: .lastTextBaseline, spacing: 14) {
            VStack(alignment: .leading, spacing: 0) {
                Text(L("Jetzt")).font(.caption).foregroundStyle(.secondary)
                HStack(alignment: .lastTextBaseline, spacing: 4) {
                    Text(verbatim: "\(Int((rec.speed * 3.6).rounded()))")
                        .font(.system(size: 64, weight: .heavy, design: .rounded)).monospacedDigit()
                        .contentTransition(.numericText()).animation(.easeOut(duration: 0.3), value: Int(rec.speed * 3.6))
                    Text(verbatim: "km/h").font(.title3.bold()).foregroundStyle(.secondary)
                }
            }
            Spacer()
            VStack(alignment: .trailing, spacing: 6) {
                VStack(alignment: .trailing, spacing: 0) {
                    Text(L("Top-Speed")).font(.caption).foregroundStyle(.secondary)
                    Text(Fmt.kmh(st.vmax)).font(.title3.bold()).monospacedDigit()
                }
                VStack(alignment: .trailing, spacing: 0) {
                    Text(L("Höhe")).font(.caption).foregroundStyle(.secondary)
                    Text(Fmt.hm(rec.altitude)).font(.title3.bold()).monospacedDigit()
                }
            }
        }
        .padding(16)
        .background(LinearGradient(colors: [accent.opacity(0.22), .white.opacity(0.05)], startPoint: .topLeading, endPoint: .bottomTrailing), in: RoundedRectangle(cornerRadius: 20))
    }

    var liveColor: Color {
        switch rec.live {
        case .run: return accent
        case .lift: return .white
        case .climb: return .purple
        case .drive: return .yellow
        case .pause: return .gray
        }
    }

    var permissionHint: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label(L("Standort ist ausgeschaltet"), systemImage: "exclamationmark.triangle.fill").font(.headline).foregroundStyle(.yellow)
            Text(L("Ohne Standort kann MetaSnow deinen Skitag nicht aufzeichnen. Einstellungen → MetaSnow → Standort → „Beim Verwenden der App“, und „Genauer Standort“ an."))
                .font(.subheadline).foregroundStyle(.secondary)
            Button(L("Einstellungen öffnen")) {
                if let u = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(u) }
            }.buttonStyle(.bordered)
        }
        .padding(14)
        .background(.yellow.opacity(0.1), in: RoundedRectangle(cornerRadius: 14))
    }

    var recordButton: some View {
        Button {
            if rec.recording { confirmStop = true } else { rec.start() }
        } label: {
            Label(rec.recording ? L("Aufzeichnung beenden") : L("Skitag starten"), systemImage: rec.recording ? "stop.fill" : "record.circle")
                .font(.headline).frame(maxWidth: .infinity).padding(.vertical, 16)
                .foregroundStyle(rec.recording ? .white : night)
                .background(rec.recording ? Color.red.opacity(0.85) : accent, in: RoundedRectangle(cornerRadius: 16))
        }
    }
}
