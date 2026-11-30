"""Merkmale aus täglichen Wetterwerten – gemeinsam für Training (archivierte Vorhersagen) und Betrieb (aktuelle Vorhersage).

Eingabe: Liste von Tagen (aufsteigend, lückenlos) mit Feldern wie bei Open-Meteo daily:
  temperature_2m_max/min/mean, snowfall_sum (cm), rain_sum, precipitation_sum (mm), wind_speed_10m_max, wind_gusts_10m_max,
  wind_direction_10m_dominant, shortwave_radiation_sum
Ausgabe: je Tag ein Merkmalsvektor (Liste von Zahlen) in der Reihenfolge NAMEN.
"""
import math

NAMEN = ['hn1', 'hn2', 'hn3', 'hn5', 'hn7', 'hn14', 'hn30', 'hnmax3_14', 'rain1', 'rain3', 'rain7',
         'tmax', 'tmin', 'tmean', 'tmax3', 'dtmax', 'tmean7', 'wind1', 'wind3', 'gust1', 'gust3', 'windsnow3',
         'sun1', 'sun3', 'hs', 'hsmax30', 'tage_seit_hn10', 'tage_seit_regen', 'kalt_trocken14', 'kalt_trocken30',
         'kalt_duenn30', 'schmelz7', 'schnee_tage', 'frueh_schnee', 'doy_s', 'doy_c']


def _f(x, d=0.0):
    try:
        return float(x) if x is not None and x == x else d
    except Exception:
        return d


def reihe(days, season_start_month=10):
    """days: Liste von dicts mit 'date' (JJJJ-MM-TT) und den Wetterfeldern. Gibt Liste von Merkmalslisten zurück."""
    n = len(days)
    hn = [_f(d.get('snowfall_sum')) for d in days]
    rain = [_f(d.get('rain_sum')) for d in days]
    tx = [_f(d.get('temperature_2m_max')) for d in days]
    tn = [_f(d.get('temperature_2m_min')) for d in days]
    tm = [_f(d.get('temperature_2m_mean'), (tx[i] + tn[i]) / 2) for i, d in enumerate(days)]
    ws = [_f(d.get('wind_speed_10m_max')) for d in days]
    gu = [_f(d.get('wind_gusts_10m_max')) for d in days]
    sw = [_f(d.get('shortwave_radiation_sum')) for d in days]
    out = []
    hs, hs_hist, last_hn10, last_rain, snow_days, early = 0.0, [], None, None, 0, 0.0
    for i in range(n):
        # einfache Schneedecke: Neuschnee dazu, Setzung, Schmelze (Grad-Tag), Regen auf Schnee
        hs = hs * 0.985 + hn[i]
        if tm[i] > 0:
            hs = max(0.0, hs - 0.6 * tm[i] - 0.15 * rain[i])
        hs_hist.append(hs)
        if hn[i] >= 10:
            last_hn10 = i
        if rain[i] >= 2:
            last_rain = i
        if hs > 5:
            snow_days += 1
            if snow_days <= 30:
                early += hn[i]
        else:
            snow_days, early = 0, 0.0
        s = lambda a, k: sum(a[max(0, i - k + 1):i + 1])
        mx = lambda a, k: max(a[max(0, i - k + 1):i + 1])
        hn3 = [sum(hn[max(0, j - 2):j + 1]) for j in range(max(0, i - 13), i + 1)]
        kt14 = sum(1 for j in range(max(0, i - 13), i + 1) if tn[j] < -6 and hn[j] < 1 and hs_hist[j] > 5)
        kt30 = sum(1 for j in range(max(0, i - 29), i + 1) if tn[j] < -6 and hn[j] < 1 and hs_hist[j] > 5)
        kd30 = sum(1 for j in range(max(0, i - 29), i + 1) if tn[j] < -5 and 5 < hs_hist[j] < 80)
        sch7 = sum(1 for j in range(max(0, i - 6), i + 1) if tx[j] > 2 and tn[j] < -2)
        y, m, dd = (int(x) for x in days[i]['date'].split('-'))
        doy = (m - season_start_month) % 12 * 30.5 + dd
        out.append([s(hn, 1), s(hn, 2), s(hn, 3), s(hn, 5), s(hn, 7), s(hn, 14), s(hn, 30), max(hn3), s(rain, 1), s(rain, 3), s(rain, 7),
                    tx[i], tn[i], tm[i], mx(tx, 3), tx[i] - (sum(tx[max(0, i - 3):i]) / max(1, min(3, i)) if i else tx[i]), s(tm, 7) / min(7, i + 1),
                    ws[i], mx(ws, 3), gu[i], mx(gu, 3), sum(hn[j] * gu[j] for j in range(max(0, i - 2), i + 1)) / 100,
                    sw[i], s(sw, 3), hs, max(hs_hist[max(0, i - 29):i + 1]),
                    (i - last_hn10) if last_hn10 is not None else 99, (i - last_rain) if last_rain is not None else 99,
                    kt14, kt30, kd30, sch7, min(snow_days, 200), early,
                    math.sin(2 * math.pi * doy / 365), math.cos(2 * math.pi * doy / 365)])
    return out
