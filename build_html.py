"""Baut aus der Quelle zwei fertige Dateien ohne Code/Schriften aus dem Netz:
   python3 build_html.py <quelle.html> <app.html> [<web.html> <pisten.json.gz>]
MapLibre, PMTiles und die Barlow-Schriften werden eingebettet (App-Store-Regel 2.5.2, DSGVO, offline-fest)."""
import base64, sys
V = '/home/claude/vendor/'
src, app = sys.argv[1], sys.argv[2]
h = open(src, encoding='utf-8').read()

def r(old, new):
    global h
    assert h.count(old) == 1, old
    h = h.replace(old, new)

css = open(V + 'maplibre-gl-4.7.1/package/dist/maplibre-gl.css', encoding='utf-8').read()
js = open(V + 'maplibre-gl-4.7.1/package/dist/maplibre-gl.js', encoding='utf-8').read()
pm = open(V + 'pmtiles-3.2.1/package/dist/pmtiles.js', encoding='utf-8').read()
mc = open(V + 'maplibre-contour-0.2.0/package/dist/index.min.js', encoding='utf-8').read()
for s in (js, pm, mc):
    assert '</script' not in s
fonts = []
for fam, d, w in [('Barlow', 'fontsource-barlow-5.3.0', 400), ('Barlow', 'fontsource-barlow-5.3.0', 500), ('Barlow', 'fontsource-barlow-5.3.0', 600),
                  ('Barlow Condensed', 'fontsource-barlow-condensed-5.3.0', 500), ('Barlow Condensed', 'fontsource-barlow-condensed-5.3.0', 700)]:
    slug = fam.lower().replace(' ', '-')
    b = base64.b64encode(open(f'{V}{d}/package/files/{slug}-latin-{w}-normal.woff2', 'rb').read()).decode()
    fonts.append(f"@font-face{{font-family:'{fam}';font-style:normal;font-weight:{w};font-display:swap;src:url(data:font/woff2;base64,{b}) format('woff2')}}")

r('<link rel="stylesheet" href="https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.css">', '<style>/* MapLibre GL JS 4.7.1, BSD-3-Clause */\n' + css + '</style>')
r('<link rel="preconnect" href="https://fonts.googleapis.com">\n', '')
r('<link href="https://fonts.googleapis.com/css2?family=Barlow+Condensed:wght@500;700&family=Barlow:wght@400;500;600&display=swap" rel="stylesheet">',
  '<style>/* Barlow & Barlow Condensed, SIL Open Font License 1.1 */\n' + '\n'.join(fonts) + '</style>')
r('<script src="https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.js"></script>', '<script>/* MapLibre GL JS 4.7.1 – BSD-3-Clause, (c) MapLibre contributors */\n' + js + '\n</script>')
r('<script src="https://unpkg.com/pmtiles@3.2.1/dist/pmtiles.js"></script>', '<script>/* PMTiles 3.2.1 – BSD-3-Clause, (c) Protomaps */\n' + pm + '\n</script>')
r('<script src="https://unpkg.com/maplibre-contour@0.2.0/dist/index.min.js"></script>', '<script>/* maplibre-contour 0.2.0 – BSD-3-Clause, (c) Michael Barry / onthegomap */\n' + mc + '\n</script>')
assert 'unpkg.com' not in h and 'fonts.googleapis' not in h

open(app, 'w', encoding='utf-8').write(h)
print('App:', round(len(h.encode()) / 1e6, 2), 'MB')
if len(sys.argv) > 4:
    web, gz = sys.argv[3], sys.argv[4]
    tag = '<script id="pistenData" type="application/octet-stream"></script>'
    assert tag in h
    b64 = base64.b64encode(open(gz, 'rb').read()).decode()
    w = h.replace(tag, '<script id="pistenData" type="application/octet-stream">' + b64 + '</script>')
    open(web, 'w', encoding='utf-8').write(w)
    print('Web:', round(len(w.encode()) / 1e6, 2), 'MB')
