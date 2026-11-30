import Foundation

/// Zerlegt einen Tages-Track in Abfahrten, Lifte, Aufstiege, Pausen und Autofahrten.
/// Grundidee: Höhe aus Barometer (präzise relativ) + GPS (absolut) fusionieren,
/// dann in einem ±15-s-Fenster Steig-/Sinkrate und Tempo auswerten.
enum Segmenter {

    struct Result {
        var segments: [Segment]
        var alt: [Double]       // fusionierte, geglättete Höhe je Punkt
        var stats: DayStats
    }

    static func run(_ p: [TP]) -> Result {
        guard p.count >= 3 else { return Result(segments: [], alt: p.map { $0.al }, stats: DayStats()) }
        let alt = fusedAltitude(p)
        var labels = classify(p, alt)
        var segs = buildSegments(labels: &labels, p, alt)
        segs = cleanup(segs, p, alt)
        segs = finalize(segs, p, alt)
        return Result(segments: segs, alt: alt, stats: DayStats(segments: segs, alt: alt))
    }

    // MARK: Höhe

    /// Sessions = zusammenhängende Aufzeichnungen (Barometer startet je Session bei 0)
    static func sessions(_ p: [TP]) -> [Range<Int>] {
        var out: [Range<Int>] = []; var s = 0
        for i in 1..<p.count where p[i].t - p[i - 1].t > 600 || (p[i].ba != nil) != (p[i - 1].ba != nil) {
            out.append(s..<i); s = i
        }
        out.append(s..<p.count)
        return out
    }

    static func median(_ a: [Double]) -> Double? {
        guard !a.isEmpty else { return nil }
        let s = a.sorted(); return s[s.count / 2]
    }

    static func fusedAltitude(_ p: [TP]) -> [Double] {
        var a = p.map { $0.al }
        for r in sessions(p) {
            guard p[r.lowerBound].ba != nil else { continue }
            // Offset GPS−Baro an Ankerpunkten (alle 60 Punkte, Fenster ±300 Punkte) → gleicht Wetterdrift aus
            var anchors: [(Int, Double)] = []
            var k = r.lowerBound
            while k < r.upperBound {
                let lo = max(r.lowerBound, k - 300), hi = min(r.upperBound, k + 300)
                var d: [Double] = []
                for j in lo..<hi where p[j].va > 0 && p[j].va < 25 { if let b = p[j].ba { d.append(p[j].al - b) } }
                if let m = median(d) { anchors.append((k, m)) }
                k += 60
            }
            if anchors.isEmpty {
                var d: [Double] = []
                for j in r { if let b = p[j].ba { d.append(p[j].al - b) } }
                if let m = median(d) { anchors = [(r.lowerBound, m)] }
            }
            guard !anchors.isEmpty else { continue }
            var ai = 0
            for j in r {
                guard let b = p[j].ba else { continue }
                while ai + 1 < anchors.count && anchors[ai + 1].0 <= j { ai += 1 }
                let off: Double
                if ai + 1 < anchors.count {
                    let (k0, o0) = anchors[ai], (k1, o1) = anchors[ai + 1]
                    let f = Double(j - k0) / Double(max(1, k1 - k0))
                    off = o0 + (o1 - o0) * min(1, max(0, f))
                } else { off = anchors[ai].1 }
                a[j] = b + off
            }
        }
        // Glätten: gleitender Mittelwert über ±10 s
        var out = a
        var lo = 0, hi = 0, sum = 0.0
        for i in 0..<p.count {
            while hi < p.count && p[hi].t <= p[i].t + 10 { sum += a[hi]; hi += 1 }
            while p[lo].t < p[i].t - 10 { sum -= a[lo]; lo += 1 }
            out[i] = sum / Double(hi - lo)
        }
        return out
    }

    // MARK: Klassifikation je Punkt

    static func classify(_ p: [TP], _ alt: [Double]) -> [SegKind] {
        let n = p.count
        var cum = [Double](repeating: 0, count: n)
        for i in 1..<n { cum[i] = cum[i - 1] + Geo.dist(p[i - 1], p[i]) }
        var lab = [SegKind](repeating: .pause, count: n)
        var lo = 0, hi = 0, lo2 = 0, hi2 = 0
        for i in 0..<n {
            // längeres Fenster (±60 s) für langsame Aufstiege (Skitour: 300–700 Hm/h ≈ 0,08–0,2 m/s – im 15-s-Fenster kaum messbar)
            while hi2 + 1 < n && p[hi2 + 1].t <= p[i].t + 60 { hi2 += 1 }
            while p[lo2].t < p[i].t - 60 { lo2 += 1 }
            while hi + 1 < n && p[hi + 1].t <= p[i].t + 15 { hi += 1 }
            while p[lo].t < p[i].t - 15 { lo += 1 }
            let dt = p[hi].t - p[lo].t
            if dt < 4 { lab[i] = i > 0 ? lab[i - 1] : .pause; continue }
            let vz = (alt[hi] - alt[lo]) / dt
            let v = (cum[hi] - cum[lo]) / dt
            // Bewegungsart im Fenster: überwiegt "Auto"?
            var car = 0, walk = 0
            for j in lo...hi { if p[j].ac == 4 { car += 1 } else if p[j].ac == 2 || p[j].ac == 3 { walk += 1 } }
            let cnt = hi - lo + 1
            let dt2 = p[hi2].t - p[lo2].t
            let vz2 = dt2 > 30 ? (alt[hi2] - alt[lo2]) / dt2 : 0, v2 = dt2 > 30 ? (cum[hi2] - cum[lo2]) / dt2 : 0
            if (Double(car) > Double(cnt) * 0.5 && v > 4) || v > 28 { lab[i] = .drive }
            else if vz > 0.22 {
                // Lifte sind schnell (horizontal meist > 2 m/s, oder steil > 0,45 m/s) – langsam und flacher = zu Fuß / mit Fellen
                lab[i] = ((Double(walk) > Double(cnt) * 0.5 || v < 1.8) && v < 1.8 && vz < 0.45) ? .climb : .lift
            }
            else if vz2 > 0.05 && vz2 < 0.45 && v2 > 0.25 && v2 < 2.0 && vz > -0.1 { lab[i] = .climb }   // Skitour-Aufstieg
            else if vz < -0.25 && v > 1.2 { lab[i] = .run }
            else if v > 3.0 && vz < 0.05 { lab[i] = .run }   // Ziehwege, flache Passagen
            else { lab[i] = .pause }
        }
        return lab
    }

    // MARK: Segmente

    static func buildSegments(labels: inout [SegKind], _ p: [TP], _ alt: [Double]) -> [Segment] {
        var out: [Segment] = []
        var s = 0
        for i in 1...p.count {
            if i == p.count || labels[i] != labels[s] || p[i].t - p[i - 1].t > 300 {
                out.append(Segment(id: out.count, kind: labels[s], i0: s, i1: i - 1, start: p[s].date, end: p[i - 1].date))
                s = i
            }
        }
        return out
    }

    static func gain(_ s: Segment, _ alt: [Double]) -> Double { alt[s.i1] - alt[s.i0] }

    static func merge(_ a: [Segment]) -> [Segment] {
        var out: [Segment] = []
        for s in a {
            if var l = out.last, l.kind == s.kind, s.start.timeIntervalSince(l.end) < 300 {
                l.i1 = s.i1; l.end = s.end; out[out.count - 1] = l
            } else { out.append(s) }
        }
        return out
    }

    static func cleanup(_ input: [Segment], _ p: [TP], _ alt: [Double]) -> [Segment] {
        var segs = roadCheck(merge(input), p, alt)
        for _ in 0..<4 {
            // 1) Sehr kurze Stücke (< 20 s) dem Vorgänger zuschlagen
            var tmp: [Segment] = []
            for s in segs {
                if s.duration < 20, var l = tmp.last, s.start.timeIntervalSince(l.end) < 60 {
                    l.i1 = s.i1; l.end = s.end; tmp[tmp.count - 1] = l
                } else { tmp.append(s) }
            }
            segs = merge(tmp)
            // 2) Plausibilität
            segs = segs.map { s in
                var s = s
                let g = gain(s, alt)
                switch s.kind {
                case .lift where g < 30 || s.duration < 50: s.kind = g < -15 ? .run : .pause
                case .climb where g < 25: s.kind = .pause
                case .run where g > -20: s.kind = .pause
                default: break
                }
                return s
            }
            segs = merge(segs)
            // 3) Abfahrt – kurze Pause (< 90 s, kein Höhengewinn) – Abfahrt → eine Abfahrt
            var tmp2: [Segment] = []
            var i = 0
            while i < segs.count {
                if i + 2 < segs.count, segs[i].kind == .run, segs[i + 1].kind == .pause, segs[i + 2].kind == .run,
                   segs[i + 1].duration < 90, gain(segs[i + 1], alt) < 10 {
                    var r = segs[i]; r.i1 = segs[i + 2].i1; r.end = segs[i + 2].end
                    tmp2.append(r); i += 3
                } else { tmp2.append(segs[i]); i += 1 }
            }
            segs = merge(tmp2)
            // 4) Lift – kurzer Halt – Lift in gleicher Richtung ab gleicher Stelle → ein Lift (Stillstand, Mittelstation)
            var tmp3: [Segment] = []
            i = 0
            while i < segs.count {
                if i + 2 < segs.count, segs[i].kind == .lift, segs[i + 1].kind == .pause, segs[i + 2].kind == .lift,
                   segs[i + 1].duration < 300, Geo.dist(p[segs[i].i1], p[segs[i + 2].i0]) < 60,
                   abs(gain(segs[i + 1], alt)) < 15, sameDirection(p, segs[i], segs[i + 2]) {
                    var r = segs[i]; r.i1 = segs[i + 2].i1; r.end = segs[i + 2].end
                    tmp3.append(r); i += 3
                } else { tmp3.append(segs[i]); i += 1 }
            }
            segs = merge(tmp3)
            // 5) Aufstieg – kurze Rast (< 3 min, kaum Höhenänderung) – Aufstieg → ein Aufstieg (Skitour, Spitzkehren)
            var tmp4: [Segment] = []
            i = 0
            while i < segs.count {
                if i + 2 < segs.count, segs[i].kind == .climb, segs[i + 1].kind == .pause, segs[i + 2].kind == .climb,
                   segs[i + 1].duration < 180, abs(gain(segs[i + 1], alt)) < 15 {
                    var r = segs[i]; r.i1 = segs[i + 2].i1; r.end = segs[i + 2].end
                    tmp4.append(r); i += 3
                } else { tmp4.append(segs[i]); i += 1 }
            }
            segs = merge(tmp4)
        }
        return segs
    }

    static func bearing(_ a: TP, _ b: TP) -> Double {
        let y = (b.lo - a.lo) * cos(a.la * .pi / 180), x = b.la - a.la
        return atan2(y, x) * 180 / .pi
    }

    static func sameDirection(_ p: [TP], _ a: Segment, _ b: Segment) -> Bool {
        let d = bearing(p[a.i0], p[a.i1]) - bearing(p[b.i0], p[b.i1])
        let n = abs((d + 540).truncatingRemainder(dividingBy: 360) - 180)
        return n < 40
    }

    /// Gleitender Mittelwert der Position (±w s) – GPS-Zittern addiert sonst Phantom-Meter
    static func smoothPositions(_ p: [TP], _ w: Double = 4) -> [(la: Double, lo: Double)] {
        var out = [(la: Double, lo: Double)](repeating: (0, 0), count: p.count)
        var lo = 0, hi = 0, sla = 0.0, slo = 0.0
        for i in 0..<p.count {
            while hi < p.count && p[hi].t <= p[i].t + w { sla += p[hi].la; slo += p[hi].lo; hi += 1 }
            while p[lo].t < p[i].t - w { sla -= p[lo].la; slo -= p[lo].lo; lo += 1 }
            let c = Double(hi - lo); out[i] = (sla / c, slo / c)
        }
        return out
    }

    /// Ganze Abschnitte mit Straßencharakter = Auto (falls die Bewegungserkennung nichts liefert):
    /// Lifte steigen steil (>20 %), Straßen flach (<13 %); minutenlang >13 m/s bei <9 % Gefälle ist keine Abfahrt.
    static func roadCheck(_ input: [Segment], _ p: [TP], _ alt: [Double]) -> [Segment] {
        let q = smoothPositions(p, 8)
        let segs = input.map { s -> Segment in
            var s = s
            let T = s.duration
            guard T >= 90, s.kind == .lift || s.kind == .run, s.i1 > s.i0 else { return s }
            var h = 0.0
            for j in (s.i0 + 1)...s.i1 { h += Geo.dist(q[j - 1].la, q[j - 1].lo, q[j].la, q[j].lo) }
            let v = h / T, g = h > 0 ? abs(gain(s, alt)) / h : 1
            if s.kind == .lift && v > 5 && g < 0.13 { s.kind = .drive }
            else if s.kind == .run && v > 13 && g < 0.09 && T > 150 { s.kind = .drive }
            return s
        }
        return merge(segs)
    }

    static func finalize(_ input: [Segment], _ p: [TP], _ alt: [Double]) -> [Segment] {
        var segs = input
        var runNo = 0, liftNo = 0
        let q = smoothPositions(p)
        for k in segs.indices {
            var s = segs[k]
            s = Segment(id: k, kind: s.kind, i0: s.i0, i1: s.i1, start: s.start, end: s.end)
            var dist = 0.0, up = 0.0, down = 0.0, vmax = 0.0, moving = 0.0, movingDist = 0.0
            if s.i1 > s.i0 {
                for j in (s.i0 + 1)...s.i1 {
                    let d = Geo.dist(q[j - 1].la, q[j - 1].lo, q[j].la, q[j].lo); let dt = p[j].t - p[j - 1].t
                    dist += d
                    let dz = alt[j] - alt[j - 1]; if dz > 0 { up += dz } else { down -= dz }
                    let vDerived = dt > 0 ? d / dt : 0
                    if dt > 0 && dt < 30 && vDerived > 1.5 { moving += dt; movingDist += d }
                }
                // Höchsttempo: GPS-Doppler-Speed bei guter Genauigkeit, Ausreißer per 3er-Median gefiltert
                if s.kind == .run && s.i1 - s.i0 >= 2 {
                    for j in (s.i0 + 1)..<s.i1 {
                        let w = [p[j - 1].sp, p[j].sp, p[j + 1].sp].sorted()[1]
                        if p[j].ha <= 25 && w >= 0 && w < 45 { vmax = max(vmax, w) }
                    }
                    if vmax == 0 { vmax = moving > 0 ? movingDist / moving : 0 }
                }
            }
            s.dist = dist; s.up = up; s.down = down
            s.altStart = alt[s.i0]; s.altEnd = alt[s.i1]
            s.vmax = vmax; s.vavg = moving > 0 ? movingDist / moving : 0
            if s.kind == .run { runNo += 1; s.number = runNo }
            if s.kind == .lift { liftNo += 1; s.number = liftNo }
            segs[k] = s
        }
        for k in segs.indices where segs[k].kind == .pause && k + 1 < segs.count && segs[k + 1].kind == .lift && segs[k].duration < 1800 {
            segs[k].isQueue = true
        }
        return segs
    }
}
