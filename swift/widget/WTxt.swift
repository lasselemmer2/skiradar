import Foundation

/// Kleine Texte des Widgets in den vier App-Sprachen (Sprache des iPhones).
enum WTxt {
    static let lang: String = {
        for p in Locale.preferredLanguages { let c = String(p.prefix(2)); if ["de", "en", "fr", "it"].contains(c) { return c } }
        return "en"
    }()
    private static let T: [String: [String]] = [
        //            de                         en                       fr                          it
        "new":       ["Neuschnee",               "New snow",              "Neige fraîche",            "Neve fresca"],
        "next3":     ["in 3 Tagen",              "in 3 days",             "en 3 jours",               "in 3 giorni"],
        "next7":     ["in 7 Tagen",              "in 7 days",             "en 7 jours",               "in 7 giorni"],
        "depth":     ["Schneehöhe",              "Snow depth",            "Hauteur de neige",         "Altezza neve"],
        "pick":      ["Skigebiet wählen: Widget gedrückt halten → Bearbeiten", "Choose a resort: press and hold the widget → Edit", "Choisir une station : appui long sur le widget → Modifier", "Scegli un comprensorio: tieni premuto il widget → Modifica"],
        "resort":    ["Skigebiet",               "Ski resort",            "Station",                  "Comprensorio"],
        "nodata":    ["Keine Daten",             "No data",               "Pas de données",           "Nessun dato"],
        "wname":     ["Neuschnee",               "New snow",              "Neige fraîche",            "Neve fresca"],
        "wdesc":     ["Neuschnee in deinem Lieblingsskigebiet – ohne Auswahl der Überblick über die ganzen Alpen.", "New snow at your favourite resort – or, without a choice, an overview of the whole Alps.", "Neige fraîche dans ta station préférée – sans choix, un aperçu de toutes les Alpes.", "Neve fresca nel tuo comprensorio preferito – senza scelta, una panoramica di tutte le Alpi."],
        "runs":      ["Abfahrten",               "Runs",                  "Descentes",                "Discese"],
        "down":      ["Hm ↓",                    "Vert ↓",                "D− ↓",                     "Disl. ↓"],
        "top":       ["Max",                     "Max",                   "Max",                      "Max"],
        "run":       ["Abfahrt",                 "Skiing",                "Descente",                 "Discesa"],
        "lift":      ["Lift",                    "Lift",                  "Remontée",                 "Impianto"],
        "climb":     ["Aufstieg",                "Climbing",              "Montée",                   "Salita"],
        "pause":     ["Pause",                   "Break",                 "Pause",                    "Pausa"],
        "skiday":    ["Skitag",                  "Ski day",               "Journée de ski",           "Giornata sugli sci"],
        "alps":      ["Alpen",                   "Alps",                  "Alpes",                    "Alpi"],
        "d":         ["Tage",                    "days",                  "jours",                    "giorni"],
        "peak":      ["Spitze",                  "Peak",                  "Record",                   "Picco"],
        "coming":    ["Kommt (7 Tage)",          "Coming (7 days)",       "À venir (7 jours)",        "In arrivo (7 giorni)"],
        "fallen":    ["Gefallen (7 Tage)",       "Fallen (7 days)",       "Tombée (7 jours)",         "Caduta (7 giorni)"],
        "deepest":   ["Am meisten",              "Deepest",               "Le plus",                  "Più neve"],
        "top3":      ["Top 3",                   "Top 3",                 "Top 3",                    "Top 3"],
        "dry":       ["Kein Neuschnee in Sicht", "No new snow in sight",  "Pas de neige fraîche en vue", "Nessuna neve fresca in vista"],
    ]
    static func t(_ k: String) -> String {
        let i = ["de": 0, "en": 1, "fr": 2, "it": 3][lang] ?? 1
        return T[k]?[i] ?? k
    }
    static func day(_ iso: String) -> String {
        let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd"; f.timeZone = TimeZone(identifier: "Europe/Zurich")
        guard let d = f.date(from: iso) else { return "" }
        let o = DateFormatter(); o.locale = Locale(identifier: lang); o.setLocalizedDateFormatFromTemplate("EEE")
        return o.string(from: d).replacingOccurrences(of: ".", with: "")
    }
}
