#!/usr/bin/env python3
"""Holt Team, Termine und Videoliste aus Google Sheets (und die zugehörigen Fotos aus Google Drive)
und legt sie als feste Dateien im Ordner data/ ab. Die Website liest nur noch diese Dateien,
Besucher haben dadurch keinen Kontakt mehr zu Google.

Läuft automatisch über .github/workflows/sync-daten.yml (nur Python-Standardbibliothek).
Datenschutz: Die E-Mail-Adressen aus dem Termin-Formular (Spalte B) und alle nicht benötigten
Spalten werden NICHT übernommen.
"""
import datetime, json, os, re, sys, urllib.parse, urllib.request

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
DATA = os.path.join(ROOT, 'data')
IMG = os.path.join(DATA, 'img')
GVIZ = os.environ.get('GVIZ_BASE', 'https://docs.google.com/spreadsheets/d')
DRIVE = os.environ.get('DRIVE_BASE', 'https://drive.google.com')

ABOUT_SHEET_ID = '1lBDxbKKC5cGMT1FcwX_Nt1vn6yRoThiDZH3PY6hjh_0'     # Tabs "Team" und "Videos"
OFFSEASON_SHEET_ID = '13Yr0KSwwBefM3jZM0QxqGlbxc8BWn8B458hm6TCe_iM'  # Formular-Antworten (Termine)
OFFSEASON_GID = '134675467'

warnings = []

def get(url, binary=False):
    req = urllib.request.Request(url, headers={'User-Agent': 'adevantgarde-sync/1.0'})
    with urllib.request.urlopen(req, timeout=60) as r:
        body = r.read()
        return (body, r.headers.get('Content-Type', '')) if binary else body.decode('utf-8')

def gviz_rows(url):
    text = get(url)
    obj = json.loads(text[text.index('{'): text.rindex('}') + 1])
    if obj.get('status') == 'error':
        raise ValueError(str(obj.get('errors')))
    return obj['table'].get('rows') or []

def cell_v(r, i):
    c = r['c'][i] if i < len(r['c']) else None
    return str(c['v']).strip() if c and c.get('v') is not None else ''

def cell_f(r, i):   # bevorzugt den im Sheet sichtbaren Text (wie bisher auf der Website)
    c = r['c'][i] if i < len(r['c']) else None
    if not c: return ''
    if c.get('f') is not None: return str(c['f']).strip()
    return str(c['v']).strip() if c.get('v') is not None else ''

def checked(r, i):
    c = r['c'][i] if i < len(r['c']) else None
    if not c or c.get('v') is None: return False
    if isinstance(c['v'], bool): return c['v']
    return bool(re.match(r'^(bestätigt|wahr|true|ja|x)$', str(c['v']).strip(), re.I))

def drive_id(link):
    m = re.search(r'[-\w]{25,}', link or '')
    return m.group(0) if m else ''

used_images = set()

def fetch_photo(link):
    """Lädt ein Drive-Foto nach data/img/<id>.jpg und gibt den Pfad für die Website zurück ('' wenn nicht möglich)."""
    fid = drive_id(link)
    if not fid:
        return ''
    name = fid + '.jpg'
    path = os.path.join(IMG, name)
    used_images.add(name)
    try:
        body, ctype = get(f'{DRIVE}/thumbnail?id={fid}&sz=w800', binary=True)
        if not ctype.startswith('image/') or len(body) < 500:
            raise ValueError('keine Bilddatei: ' + ctype)
        os.makedirs(IMG, exist_ok=True)
        with open(path, 'wb') as f: f.write(body)
    except Exception as e:
        warnings.append(f'Foto {fid} nicht geladen: {e}')
        if not os.path.exists(path):      # gar kein altes Foto vorhanden -> Platzhalter auf der Website
            used_images.discard(name)
            return ''
    return 'data/img/' + name

def write_json(name, obj):
    os.makedirs(DATA, exist_ok=True)
    new = json.dumps(obj, ensure_ascii=False, indent=1) + '\n'
    path = os.path.join(DATA, name)
    if os.path.exists(path) and open(path, encoding='utf-8').read() == new:
        return
    with open(path, 'w', encoding='utf-8') as f: f.write(new)
    print('geschrieben:', name)

def event_day(datum, raw):
    m = re.search(r'(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4}|\d{2})\b', datum or '')
    if m:
        y = int(m.group(3)); y += 2000 if y < 100 else 0
        return datetime.date(y, int(m.group(2)), int(m.group(1)))
    m = re.search(r'(\d{4})-(\d{2})-(\d{2})', datum or '')
    if m: return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.search(r'Date\((\d{4}),\s*(\d{1,2}),\s*(\d{1,2})', raw or '')
    if m: return datetime.date(int(m.group(1)), int(m.group(2)) + 1, int(m.group(3)))   # gviz-Monat ist 0-basiert
    return None

def sync_team():
    rows = gviz_rows(f'{GVIZ}/{ABOUT_SHEET_ID}/gviz/tq?tqx=out:json&sheet=Team')
    team = []
    for r in rows:
        name = cell_v(r, 0)
        if not name: continue
        team.append({'name': name, 'funktion': cell_v(r, 1), 'bild': fetch_photo(cell_v(r, 2)),
                     'website': cell_v(r, 3), 'credit': cell_v(r, 4), 'funktionEn': cell_v(r, 5)})
    if not team: raise ValueError('Team-Tab ist leer – alte Daten bleiben erhalten')
    write_json('team.json', team)

def sync_events():
    rows = gviz_rows(f'{GVIZ}/{OFFSEASON_SHEET_ID}/gviz/tq?tqx=out:json&gid={OFFSEASON_GID}')
    today = datetime.date.today()
    events = []
    for r in rows:
        titel = cell_f(r, 2)
        if not titel or not checked(r, 9): continue
        datum, raw = cell_f(r, 3), cell_v(r, 3)
        day = event_day(datum, raw)
        if day and day < today - datetime.timedelta(days=1): continue     # vorbei -> nicht mehr übernehmen
        events.append({'titel': titel, 'datum': datum, 'zeit': cell_f(r, 4), 'beschreibung': cell_f(r, 5),
                       'link': cell_f(r, 6), 'foto': fetch_photo(cell_f(r, 7)), 'ort': cell_f(r, 8),
                       'bestaetigt': True, 'eigen': checked(r, 10), 'datumRaw': raw})
    write_json('events.json', events)     # Spalte B (E-Mail) und A (Zeitstempel) werden bewusst nicht übernommen

def sync_videos():
    rows = gviz_rows(f'{GVIZ}/{ABOUT_SHEET_ID}/gviz/tq?tqx=out:json&sheet=Videos')
    ids = []
    for r in rows:
        m = re.search(r'(?:youtu\.be/|youtube\.com/(?:watch\?v=|embed/|shorts/))([a-zA-Z0-9_-]{11})', cell_v(r, 0))
        if m and m.group(1) not in ids: ids.append(m.group(1))
    write_json('videos.json', [{'id': i} for i in ids])

failed = 0
for fn in (sync_team, sync_events, sync_videos):
    try:
        fn()
    except Exception as e:       # bei Fehlern bleiben die bisherigen Dateien unverändert
        failed += 1
        print(f'FEHLER in {fn.__name__}: {e}', file=sys.stderr)

if os.path.isdir(IMG) and failed == 0:    # nicht mehr verwendete Fotos entfernen
    for f in os.listdir(IMG):
        if f not in used_images: os.remove(os.path.join(IMG, f))

write_json('stand.json', {'zuletzt_geprueft': datetime.date.today().isoformat()})   # hält das Repo aktiv (siehe Workflow)
for w in warnings: print('Hinweis:', w)
sys.exit(1 if failed == 3 else 0)
