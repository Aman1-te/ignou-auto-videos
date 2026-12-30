"""IGNOU Important Questions: picks a topic from the Google Sheet, writes the script with Gemini,
makes the video and schedules it on YouTube. Runs on GitHub Actions. No paid service."""
import base64, datetime as dt, json, os, re, subprocess, sys, time
import requests

CHANNEL = 'UCeQ2GCATnWayx7EnK-sYtnw'          # IGNOU Important Questions. Uploads to any other channel are refused.
SITE = 'https://ideasforstartups.co/category/ignou/'
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
SLOTS = [int(x) for x in os.environ.get('SLOTS', '7,18').split(',')]
WORK = os.path.abspath(os.environ.get('WORK', 'work'))
DRY = os.environ.get('DRY_RUN', '0') == '1'
FORCE = os.environ.get('TOPIC', '').strip()
SHORT = FORCE.lower().startswith('test ')          # topic "test BEVAE 181" makes a one-minute sample and never uploads
if SHORT: FORCE, DRY = FORCE[5:].strip(), True
GEM = 'https://generativelanguage.googleapis.com/v1beta/'
UA = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130 Safari/537.36'}
CODE = re.compile(r'\b(B[A-Z]{3,5})[ -]?(\d{3})\b')
MONTHS = {m: i for i, m in enumerate('jan feb mar apr may jun jul aug sep oct nov dec'.split(), 1)}
now = lambda: dt.datetime.now(IST)
def log(*a): print(*a, flush=True)
class Busy(RuntimeError): "Gemini or the IGNOU site is down or over its free limit: stop, change nothing, the next hourly run tries again."
BAD = 'Auto video nahi bani'                       # note on a topic that failed; it goes to the end of the queue instead of blocking it
def fmt(t): return t.strftime('%d %b %Y, %I:%M %p')

# ---------- Google Sheet (through the Apps Script in the sheet) ----------
WEBAPP = 'https://script.google.com/macros/s/AKfycbxbdW3Fi_NN6G9ostC6MTrl5GSBxP3ILFzpj7doQ75RjvP9DKVKPKW1eIeLXd-vL1ur/exec'
def sheet_key():
    k = os.environ['SHEET_URL'].strip().split('key=')[-1]
    if os.environ.get('GITHUB_ACTIONS'): print('::add-mask::' + k, flush=True)
    return k
def sheet_read():
    for i in range(6):
        try: d = requests.get(WEBAPP, params={'key': sheet_key()}, timeout=60).json(); break
        except Exception as x: log('sheet read:', type(x).__name__); time.sleep(10 + 20 * i)
    else: raise SystemExit('Sheet nahi khuli. Apps Script ki deployment me "Who has access: Anyone" check karo.')
    if d.get('error'): raise SystemExit('Sheet: ' + d['error'])
    return d
def sheet_write(cells=(), rows=()):
    if DRY: log('dry run, sheet not changed:', cells, rows); return
    for i in range(6):
        try:
            r = requests.post(WEBAPP, params={'key': sheet_key()}, json={'cells': list(cells), 'log': list(rows)}, timeout=60)
            if r.ok and r.json().get('ok'): return
            log('sheet write:', r.text[:200])
        except Exception as x: log('sheet write:', type(x).__name__)
        time.sleep(5 + 10 * i)
    log('WARNING: sheet was not updated')
def cell(r, i): return str(r[i]).strip() if len(r) > i else ''

# ---------- YouTube ----------
def youtube():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    yt = build('youtube', 'v3', cache_discovery=False, credentials=Credentials(None, refresh_token=os.environ['YT_REFRESH_TOKEN'],
        token_uri='https://oauth2.googleapis.com/token', client_id=os.environ['YT_CLIENT_ID'], client_secret=os.environ['YT_CLIENT_SECRET']))
    me = yt.channels().list(part='id,snippet,contentDetails', mine=True).execute(num_retries=5).get('items', [])
    if not me or me[0]['id'] != CHANNEL:
        raise SystemExit('STOP: this login is for "%s", not IGNOU Important Questions. Nothing was uploaded.' % (me[0]['snippet']['title'] if me else 'no channel'))
    return yt, me[0]['contentDetails']['relatedPlaylists']['uploads']
def channel_videos(yt, playlist):
    ids, page = [], None
    while len(ids) < 1000:
        r = yt.playlistItems().list(part='contentDetails', playlistId=playlist, maxResults=50, pageToken=page).execute(num_retries=5)
        ids += [x['contentDetails']['videoId'] for x in r['items']]; page = r.get('nextPageToken')
        if not page: break
    out = []
    for i in range(0, len(ids), 50):
        for v in yt.videos().list(part='snippet,status,liveStreamingDetails', id=','.join(ids[i:i + 50])).execute(num_retries=5)['items']:
            wait = v['snippet'].get('liveBroadcastContent') == 'upcoming' and v.get('liveStreamingDetails', {}).get('scheduledStartTime')   # a Premiere that has not started
            t = v['status'].get('publishAt') or wait or v['snippet']['publishedAt']
            out.append({'id': v['id'], 'title': v['snippet']['title'], 'privacy': 'scheduled' if wait else v['status']['privacyStatus'], 'planned': bool(v['status'].get('publishAt') or wait),
                        'time': dt.datetime.fromisoformat(t.replace('Z', '+00:00')).astimezone(IST)})
    return out
def free_slot(videos, extra=(), t=None):
    t = t or now(); busy = [v['time'] for v in videos if v['planned'] or v['privacy'] == 'public'] + list(extra)
    for d in range(4):                              # keeps about two days of videos ready, so one bad day leaves no gap
        for h in SLOTS:
            s = (t + dt.timedelta(days=d)).replace(hour=h, minute=0, second=0, microsecond=0)
            if s - t < dt.timedelta(hours=1, minutes=30) or s - t > dt.timedelta(hours=50): continue
            if all(abs((s - b).total_seconds()) > 7200 for b in busy): return s
def upload(yt, path, thumb, m, slot):
    from googleapiclient.http import MediaFileUpload
    body = {'snippet': {'title': m['title'], 'description': m['description'], 'tags': m['tags'], 'categoryId': '27', 'defaultLanguage': 'hi', 'defaultAudioLanguage': 'hi'},
            'status': {'privacyStatus': 'private', 'publishAt': slot.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'selfDeclaredMadeForKids': False}}
    req = yt.videos().insert(part='snippet,status', body=body, media_body=MediaFileUpload(path, chunksize=8 << 20, resumable=True)); r = None
    while r is None: _, r = req.next_chunk(num_retries=10)
    try: yt.thumbnails().set(videoId=r['id'], media_body=MediaFileUpload(thumb)).execute(num_retries=5)
    except Exception as x: log('thumbnail not set (the channel may need phone verification):', str(x)[:150]); return r['id'], False
    return r['id'], True

# ---------- Gemini ----------
_models = None
def models():
    global _models
    if _models is None:
        r = requests.get(GEM + 'models', params={'pageSize': 200}, headers={'x-goog-api-key': os.environ['GEMINI_API_KEY']}, timeout=60); r.raise_for_status()
        have = [x['name'].split('/')[-1] for x in r.json().get('models', []) if 'generateContent' in x.get('supportedGenerationMethods', [])]
        ver = lambda n: float((re.search(r'gemini-(\d+(?:\.\d+)?)', n) or [0, 0])[1])
        flash = sorted([n for n in have if re.fullmatch(r'gemini-[\d.]+-(flash|pro)', n)], key=lambda n: (ver(n), 'flash' in n), reverse=True)
        lite = sorted([n for n in have if re.fullmatch(r'gemini-[\d.]+-flash-lite', n)], key=ver, reverse=True)
        want = os.environ.get('GEMINI_MODEL', '')
        _models = ([want] if want else []) + flash[:6] + lite[:2]; log('Gemini models:', _models)
    return _models
def gemini(prompt, pdfs=(), want_json=True):
    parts = [{'inline_data': {'mime_type': 'application/pdf', 'data': base64.b64encode(p).decode()}} for p in pdfs] + [{'text': prompt}]
    body = {'contents': [{'role': 'user', 'parts': parts}], 'generationConfig': {'temperature': 0.5}}
    if want_json: body['generationConfig']['responseMimeType'] = 'application/json'
    why = ''
    for turn in range(5):
        for m in list(models()):
            try: r = requests.post(f'{GEM}models/{m}:generateContent', json=body, headers={'x-goog-api-key': os.environ['GEMINI_API_KEY']}, timeout=300)
            except requests.RequestException as x: why = type(x).__name__; log('Gemini', m, why); continue
            if r.ok:
                c = (r.json().get('candidates') or [{}])[0]
                t = ''.join(p.get('text', '') for p in c.get('content', {}).get('parts', []) if not p.get('thought'))
                if t.strip():
                    if not want_json: return t
                    try: return json.loads(re.sub(r'^```(?:json)?|```$', '', t.strip()).strip())
                    except ValueError: why = m + ': bad JSON'; log('Gemini', why); continue
            quota = ', '.join(sorted(set(re.findall(r'"quotaId": *"([^"]+)"', r.text))))
            why = f'{m}: {r.status_code} {quota}'; log('Gemini', why)
            if r.status_code == 404 or 'PerDay' in quota: models().remove(m)     # gone, or used up for today: go on with the others
        if not models(): break
        if turn < 4: time.sleep(40 + 40 * turn)
    raise Busy('Gemini did not answer: ' + why)

# ---------- question papers ----------
def papers(code):
    a, b = CODE.search(code).groups(); n = f'{a}-{b}'; base = 'https://www.ignou.ac.in/viewFile/ldd/'
    y = now().year; sets = []
    for yr in (y, y - 1):
        sets += [(f'December {yr}', f'{base}qpdec{yr}/{n}.pdf'), (f'June {yr}', f'{base}qpjune{yr}/{n}.pdf')]
    sets.append(('December 2024', f'{base}downloads/{n}.pdf'))
    for s in ('June 2024', 'December 2023', 'June 2023', 'December 2022', 'June 2022'):
        sets.append((s, f'https://webservices.ignou.ac.in/Pre-Question/Question%20Paper%20{s.replace(" ", "%20")}/CBCS/BAG-BCOMG-BSCG/{n}.pdf'))
    def get(url):
        for i in range(3):
            try:
                r = requests.get(url, headers=UA, timeout=60)
                if r.ok or r.status_code in (404, 410): return r.content if r.content[:5] == b'%PDF-' and len(r.content) < 6_000_000 else b''
            except requests.RequestException: pass
            time.sleep(4 + 6 * i)
    got, trouble = [], 0
    for name, url in sets:
        if len(got) == 5: break
        c = get(url)
        if c: got.append((name, c))
        elif c is None: trouble += 1; log(name, 'did not open')
        if trouble == 3 and not get(f'{base}qpjune2026/BEVAE-181.pdf'): raise Busy('ignou.ac.in is not opening')
    if not got and not get(f'{base}qpjune2026/BEVAE-181.pdf'): raise Busy('ignou.ac.in is not opening')      # a known paper: is it the site or the course?
    log(code, 'papers:', [g[0] for g in got]); return got

# ---------- choosing ----------
def exam_day(s):
    m = re.match(r'(\d{1,2})\s+([A-Za-z]{3})[a-z]*\s+(\d{4})', s)
    return dt.date(int(m[3]), MONTHS[m[2].lower()], int(m[1])) if m and m[2].lower() in MONTHS else None
def courses(rows):
    out = []
    for i, r in enumerate(rows, 1):
        for c in (0, 1):
            m = re.fullmatch(r'(B[A-Z]{3,5}) ?(\d{3})', cell(r, c))
            if m: out.append({'row': i, 'col': c, 'raw': cell(r, c), 'code': f'{m[1]} {m[2]}', 'name': cell(r, c + 1), 'status': cell(r, 4), 'exam': exam_day(cell(r, 6)), 'note': cell(r, 7), 'link': cell(r, 5)}); break
    return out
def urdu(c): return c['code'].startswith('BUD') or c['code'] == 'BHDAE 182'
def on_channel(code, videos):
    k = code.replace(' ', ''); return next((v for v in videos if k in re.sub(r'[\s-]', '', v['title'].upper())), None)
def order(cs, slot):
    late = [c for c in cs if not c['status'] and c['note'].startswith(BAD) and not urdu(c)]
    todo = [c for c in cs if not c['status'] and not c['note'] and not urdu(c)]
    dated = [c for c in todo if c['exam'] and dt.datetime.combine(c['exam'], dt.time(9), IST) > slot]
    big = [c for c in dated if c['code'] == 'BEVAE 181']; near = sorted((c for c in dated if c not in big), key=lambda c: c['exam'])
    urgent = [c for c in near if (c['exam'] - slot.date()).days <= 1]
    return urgent + big + [c for c in near if c not in urgent] + [c for c in todo if not c['exam'] or c['exam'] < slot.date()] + late

# ---------- script ----------
RULES = """Write a YouTube video for the Hindi channel "IGNOU Important Questions". Answer with ONE JSON object only.
{"title": str, "summary": str, "questions": [str], "tags": [str], "thumbnail": {"top": str, "main": str, "sub": str, "pill": str}, "ticker": [str, str], "slides": [ ... ]}
SLIDES: 7 to 9, using these types. Every slide has "type" and "chapter" (short); all but cover have "heading" (max 34 characters). Spoken text always sits next to what appears on screen at that moment.
- cover: "kicker", "title" (list of exactly 2 lines, max 16 characters each), "pill" (max 30 characters), "say_title" (who this is for and what they get), "say_pill".
- cards: "cards": 2 or 3 of {"h": max 24 chars, "big": optional, max 7 chars such as "3 hrs" or "31 Jan", "lines": [1 or 2 strings, max 45 chars], "say": spoken text for this card}; optional "note" (max 60 chars) with "say_note".
- steps: "steps": 3 to 5 of {"text": max 52 chars, "say": spoken text}.
- statement: "lines" (2 or 3 strings, max 26 chars), "theme": "dark" or "sun", "say_lines", "note" (max 65 chars), "say_note".
- qa: "heading" (like "Question 1"), "question" (max 95 chars), "say_question", "points": 3 to 5 of {"text": max 52 chars, "say": spoken text}.
The last slide is a dark statement asking viewers to comment and subscribe.
TEXT ON SLIDES, title, summary, ticker: simple Hinglish in Roman script.
Every field that starts with "say": natural spoken Hindi in DEVANAGARI ONLY. No Latin letters and no digits at all: write numbers as words and English words by sound (फ़ॉर्म, एग्ज़ाम, इग्नू). End sentences with the danda. 450 to 600 spoken words in total. Explain each point in 1 or 2 sentences so that a weak student can write the answer.
The first sentence says who the video is for and what they get.
"title": under 90 characters, starts with what students search. "summary": 3 or 4 sentences. "tags": 8 to 12. "thumbnail": top max 12 characters (one or two big words such as RESULT), main max 20, sub max 24, pill max 18.
HONESTY: only facts you are sure of; leave out the rest. Never say 100%, guaranteed, pakka, confirm aayega or leaked. Do not write any web address. Do not claim to be IGNOU."""
def course_prompt(c, got):
    ex = 'Students of later sessions will watch this too, so never mention the date, month, year or session of a coming exam: not in the title, the slides, the ticker or the spoken text. Naming the old papers is fine.'
    return f"""{RULES}
TOPIC: important questions for {c['code']} (sheet name: {c['name']}; if the papers print another name, use the papers' name). {ex}
Attached are {len(got)} real IGNOU papers, in this order: {', '.join(g[0] for g in got)}.
Find the questions or themes that repeat across THESE papers and choose the best 5 or 6. Say how often each came only as you count it here (for example "in paanch papers me teen baar"). If the paper is multiple choice, use its repeating themes and what to revise in each.
Order: cover, one cards slide with 3 cards on the paper pattern exactly as printed (time, marks, how many to attempt, each with "big"), one qa slide per question with correct answer points, one sun statement with the most useful exam tip, closing dark statement. Title starts with "{c['code']} Important Questions". "questions" lists the chosen questions."""
def norm(p):
    """Puts the spoken lines in the order in which make_video.py reveals things."""
    p = json.loads(json.dumps(p))
    for s in p['slides']:
        t = s['type']; S = lambda k: [str(s.pop(k, '') or '')]
        if t == 'cover': s['say'] = S('say_title') + S('say_pill')
        elif t == 'cards':
            s['say'] = [str(c.pop('say', '') or '') for c in s['cards']]; n = S('say_note')
            if s.get('note') and n[0]: s['say'] += n
            else: s.pop('note', None)
        elif t == 'steps': s['say'] = [str(x.get('say') or '') for x in s['steps']]; s['steps'] = [x['text'] for x in s['steps']]
        elif t == 'statement': s['say'] = S('say_lines') + S('say_note')
        elif t == 'qa': s['say'] = S('say_question') + [str(x.get('say') or '') for x in s['points']]; s['points'] = [x['text'] for x in s['points']]
    return p
def check(p):
    bad = []
    try: p = norm(p)
    except (KeyError, TypeError, AttributeError) as x: return [f'JSON shape is wrong: {type(x).__name__} {x}. Follow the slide fields exactly.']
    try:
        for i, s in enumerate(p['slides'], 1):
            n = {'cover': 2, 'cards': len(s.get('cards', [])) + bool(s.get('note')), 'steps': len(s.get('steps', [])), 'statement': 2, 'qa': 1 + len(s.get('points', []))}.get(s['type'])
            if n is None: bad.append(f'slide {i}: unknown type'); continue
            if s['type'] == 'cover':
                if len(s['title']) != 2 or not s.get('kicker') or not s.get('pill'): bad.append(f'slide {i}: cover needs kicker, pill and 2 title lines')
            elif not s.get('heading'): s['heading'] = s.get('chapter') or ''
            if s['type'] == 'qa' and not s.get('question'): bad.append(f'slide {i}: question missing')
            if s['type'] == 'statement' and not s.get('lines'): bad.append(f'slide {i}: lines missing')
            if len(s['say']) != n: bad.append(f'slide {i}: say has {len(s["say"])} entries, needs {n}')
            for t in s['say']:
                if re.search(r'[0-9A-Za-z०-९]', t) or not t.strip(): bad.append(f'slide {i}: say must be Devanagari words only, no digits: {t[:60]}')
        w = sum(len(t.split()) for s in p['slides'] for t in s['say'])
        if not (60 if SHORT else 330) <= w <= (260 if SHORT else 800): bad.append(f'say has {w} words in total, needs 450 to 600')
        if p['slides'][0]['type'] != 'cover': bad.append('first slide must be cover')
        if len(p['title']) > 95: bad.append('title too long')
        if 'important questions' in p['title'].lower() and WHEN.search(p['title']): bad.append('no month or year in the title')
        for k in ('top', 'main', 'sub', 'pill'): p['thumbnail'][k]
        text = json.dumps(p, ensure_ascii=False)
        for x in ('100%', 'guarantee', 'pakka', 'leaked', 'http', 'ignou.ac.in', 'गारंटी', 'पक्का'):
            if x in text.lower(): bad.append(f'remove "{x}"')
        p['summary'], p['questions'], p['tags'], p['ticker']
    except (KeyError, TypeError, AttributeError, IndexError) as x: bad.append(f'JSON shape is wrong: {type(x).__name__} {x}')
    return bad
WHEN = re.compile(r'\s*(?:\bfor\s+)?\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+20\d\d(?:\s+(?:Exam|TEE)\b)?', re.I)
HOOKS = [['इतना', 'ज़रूर', 'पढ़ लो'], ['ये सवाल', 'बार-बार', 'आए'], ['पेपर से', 'पहले', 'देख लो'], ['ये सवाल', 'मत', 'छोड़ना'], ['सबसे', 'ज़रूरी', 'सवाल'], ['कम समय में', 'पूरा', 'रिवीज़न']]
def course_thumb(c):
    """With the exam date until the exam, without it afterwards."""
    d = c['exam'] if c['exam'] and c['exam'] >= now().date() else None
    return {'top': c['code'], 'hook': HOOKS[sum(map(ord, c['code'])) % len(HOOKS)], 'green': 'Important Questions', 'seal': ['PYQ', 'BASED'],
            'strip': f'EXAM: {d.day} {d:%b %Y}'.upper() if d else 'MOST IMPORTANT FOR ALL'}, 'Thumbnail: ' + (f'{d.day} {d:%b %Y}' if d else 'bina date')
def other_thumb(t, news): return {'top': str(t['top'])[:14], 'hook': ['IGNOU का', 'नया', 'अपडेट'] if news else ['ये', 'ज़रूर', 'जान लो'], 'green': str(t['main'])[:24], 'strip': str(t['pill'])[:26], 'seal': ['NEW'] if news else ['TIPS']}
def stale_thumbs(cs, codes, videos):
    """Videos of this system whose thumbnail should now show another date, or none."""
    out = []
    for c in cs:
        v = next((v for v in videos if v['id'] in c['link']), None) if c['link'] and c['code'] in codes and c['status'] in ('Posted', 'Scheduled') else None
        if v and course_thumb(c)[1] not in c['note']: out.append((c, v))
    return out
def fresh_thumbs(yt, todo):
    from googleapiclient.http import MediaFileUpload
    for c, v in todo[:12]:
        try:
            t, state = course_thumb(c); r = frames({**config({'ticker': [], 'slides': []}, ''), 'thumbnail': t}, '--thumb')
            if r.returncode: raise RuntimeError(r.stderr[-300:])
            yt.thumbnails().set(videoId=v['id'], media_body=MediaFileUpload(f'{WORK}/out/thumbnail.png')).execute(num_retries=5)
            if state.endswith('bina date') and WHEN.search(v['title']):       # the title loses the old session too
                sn = yt.videos().list(part='snippet', id=v['id']).execute(num_retries=5)['items'][0]['snippet']
                sn = {k: sn[k] for k in ('title', 'description', 'tags', 'categoryId', 'defaultLanguage', 'defaultAudioLanguage') if k in sn}
                sn['title'] = ' '.join(WHEN.sub('', sn['title']).split()); yt.videos().update(part='snippet', body={'id': v['id'], 'snippet': sn}).execute(num_retries=5)
            old = c['note'].split(' | Thumbnail:')[0]; sheet_write([['Sheet1', c['row'], 8, ' | '.join(x for x in (old if not old.startswith('Thumbnail:') else '', state) if x)]])
            log('thumbnail changed:', c['code'], state)
        except Exception as x: log('thumbnail not changed:', c['code'], type(x).__name__, str(x)[:200])
def config(p, source):
    brand = {'name': 'IGNOU Important Questions', 'mark': 'IQ', 'photo': 'photo.jpg' if os.path.exists('photo.jpg') else '',
             'ticker': ['IGNOU Important Questions ko SUBSCRIBE kijiye'] + [str(x)[:60] for x in p['ticker'][:2]] + ['Guides: ideasforstartups.co']}
    sl = norm(p)['slides']
    for s in sl:
        s['heading'] = s.get('heading') or s.get('chapter') or ''
        if s['type'] in ('qa', 'cards'): s['source'] = source
        else: s.pop('source', None)
    if sl and all(len(x) <= 16 for x in sl[-1].get('lines', [])): sl[-1]['photo'] = True
    return {'file': 'video', 'speed': 1.3, 'voice': 'hm_omega', 'brand': brand, 'thumbnail': p.get('look') or other_thumb({'top': '', 'main': '', 'pill': '', **p.get('thumbnail', {})}, False), 'slides': sl}
def frames(cfg, *a):
    json.dump(cfg, open('video.json', 'w', encoding='utf-8'), ensure_ascii=False)
    for i in range(1 if a else 2):                   # the full render gets a second chance
        r = subprocess.run([sys.executable, 'make_video.py', 'video.json', WORK, *a], capture_output=True, text=True)
        if not r.returncode: break
    return r
YEAR_WORDS = {'बाईस': 2022, 'तेईस': 2023, 'चौबीस': 2024, 'पच्चीस': 2025, 'पचीस': 2025, 'छब्बीस': 2026, 'सत्ताईस': 2027, 'सत्ताइस': 2027, 'अट्ठाईस': 2028, 'अठाईस': 2028, 'अट्ठाइस': 2028}
def wrong_years(p, topic, facts):
    """A topic video may only name years that stand in the topic or in the official notice."""
    text = json.dumps(p, ensure_ascii=False).replace('\u093c', '').replace('\u095b', 'ज'); ok = {int(y) for y in re.findall(r'(?<!\d)20\d\d(?!\d)', topic + ' ' + facts)}
    ok |= {int(y) for a, b in re.findall(r'(?<!\d)(20\d\d)-(\d\d)(?!\d)', facts) for y in (a, '20' + b)}
    seen = {int(y) for y in re.findall(r'(?<!\d)20\d\d(?!\d)', text)} | {YEAR_WORDS[w] for w in re.findall(r'दो\s*हजार\s+(\S+?)(?=[\s,।."])', text) if w in YEAR_WORDS}
    bad = [f'the year {y} is not in the topic or the facts; use only {sorted(ok) or "no year at all"}' for y in sorted(seen - ok)]
    for y in sorted({int(y) for y in re.findall(r'(?<!\d)20\d\d(?!\d)', topic)}):
        if str(y) not in p['title']: bad.append(f'the title must name {y}')
    return bad
def write_script(prompt, pdfs, source, topic='', facts=None):
    check = lambda p: globals()['check'](p) or (wrong_years(p, topic, facts) if facts is not None else [])
    prompt = f'Today is {now():%d %B %Y}.\n' + prompt
    fix, p = '', None
    if SHORT: prompt += '\nTHIS IS A SHORT SAMPLE. Ignore the slide count, the order and the word count above: exactly 4 slides (cover, cards, one qa with 3 points, closing dark statement) and 110 to 160 spoken words in total.'
    for i in range(4):
        p = gemini(prompt + fix, pdfs); bad = check(p)
        if not bad:
            r = frames(config(p, source), '--stills')
            if r.returncode: bad = [r.stderr.strip()[-700:]]
        if not bad:
            q = gemini(f'Today is {now():%d %B %Y}. Your own knowledge may be older than that. ' + ('' if facts is None else f'The official facts below are right and newer than what you know: never change a year, date or session that agrees with them, and never bring in one that is not there.\nTOPIC: {topic}\nFACTS:\n{facts}\n---\n') + 'You are a strict subject teacher. Check every factual statement in this video script against the attached material and your own knowledge. '
                       'Correct or remove anything wrong, doubtful or not in the papers, especially counts, dates, years, names and articles of law. Keep exactly the same JSON structure and fields, and every field that starts with "say" in Devanagari words only. '
                       'Return the whole corrected JSON object only.\n' + json.dumps(p, ensure_ascii=False), pdfs)
            if not check(q) and not frames(config(q, source), '--stills').returncode: return q
            bad = ['the fact check could not keep the format; write it again more simply'] if i < 3 else check(q)
        log('script try', i + 1, bad[:6])
        fix = '\n\nYour last answer was refused. Fix these and send the whole JSON again:\n- ' + '\n- '.join(bad[:15])
    raise RuntimeError('script was not good enough after 4 tries')
def description(p, chapters):
    q = '\n'.join(f'{i}. {x}' for i, x in enumerate(p['questions'][:8], 1))
    d = f"📖 IGNOU guides aur updates:\n{SITE}\n\n{p['summary']}\n\n" + (f'📝 Is video me:\n{q}\n\n' if q else '') + f"⏱ Chapters\n{chapters}\n\n💬 Aapka programme aur subject kaunsa hai? Comment me likhiye, us par bhi video aayegi.\n\n🔔 IGNOU important questions, exam tips aur updates ke liye channel ko SUBSCRIBE kijiye.\n\nNote: Ye channel aur website IGNOU ki official nahi hain. Ye purane papers ke aadhar par taiyari ke liye hai, exam me yahi questions aane ka vaada nahi. Dates IGNOU ki official website par zaroor check karein.\n\n#IGNOU #IGNOUExam #IGNOUImportantQuestions"
    return re.sub(r'[<>]', '', d)[:4900]
def tags(p):
    out, n = [], 0
    for t in dict.fromkeys(re.sub(r'[<>,"]', '', str(x)).strip() for x in p['tags']):
        if t and n + len(t) + 3 < 450: out.append(t); n += len(t) + 3
    return out

# ---------- topics from the web ----------
def notices(days):
    """Official notices from the IGNOU website, newest first."""
    from bs4 import BeautifulSoup
    out = {}
    for nav in (6, 3):
        for i in range(3):
            try: r = requests.get(f'https://www.ignou.ac.in/announcements/0?nav={nav}', headers=UA, timeout=90); r.raise_for_status(); break
            except requests.RequestException as x: log('IGNOU notices:', type(x).__name__); time.sleep(8)
        else: continue
        for tr in BeautifulSoup(r.text, 'html.parser').find_all('tr'):
            td = tr.find_all('td', recursive=False)
            m = len(td) == 4 and re.fullmatch(r'(\d\d)-(\d\d)-(\d{4})', td[3].get_text(strip=True))
            if not m: continue
            day = dt.date(int(m[3]), int(m[2]), int(m[1])); text = ' '.join(td[2].get_text(' ').split())
            if (now().date() - day).days <= days: out.setdefault(text[:150], {'day': day, 'by': td[1].get_text(strip=True), 'text': text[:6000],
                'pdfs': [a['href'] for a in td[2].find_all('a', href=True) if a['href'].startswith('/viewFile/') and a['href'].lower().endswith('.pdf')]})
    return sorted(out.values(), key=lambda n: n['day'], reverse=True)
def facts_of(ns):
    files = []
    for n in ns:
        for u in n['pdfs'][:2]:
            try: r = requests.get('https://www.ignou.ac.in' + u, headers=UA, timeout=60)
            except requests.RequestException: continue
            if r.ok and r.content[:5] == b'%PDF-' and len(r.content) < 3_000_000 and len(files) < 4: files.append(r.content)
    return '\n\n'.join(f'Official IGNOU notice dated {n["day"]:%d %B %Y}, by {n["by"]}: {n["text"]}' for n in ns), files
def listed(ns): return '\n'.join(f'{i}. {n["day"]:%d %b %Y} | {n["by"]} | {n["text"][:220]}' for i, n in enumerate(ns))
def researched(topic):
    """Facts for a typed topic: official notices that match it, or general study advice without any dates or rules."""
    ns = notices(200)[:250]
    a = gemini(f'Today is {now():%d %B %Y}. A YouTube video for IGNOU students is wanted on: "{topic}". Below are official IGNOU notices. Answer JSON {{"notices": [numbers of at most 4 notices that are directly about this topic, newest first], "advice": true only if the topic is general study or exam-writing advice that needs no dates, fees, links or IGNOU rules}}.\n{listed(ns)}')
    pick = [ns[i] for i in a.get('notices', []) if isinstance(i, int) and 0 <= i < len(ns)][:4]
    if pick: return facts_of(pick)
    if a.get('advice') is True: return 'General study advice only. State no date, fee, percentage, marks rule, link or IGNOU rule, and promise no result.', []
def notice(done):
    ns = [n for n in notices(3) if re.search(r'SED|SRD|PIU', n['by']) and not re.search(r'ph\.?d|interview|placement|recruit', n['text'][:200], re.I)][:15]
    if not ns: return None
    a = gemini(f'Below are new official IGNOU notices. Choose the ONE that matters to most BA, BCom, BSc or MA students (date sheet, last date extended, hall ticket, result, assignment, admission, re-registration). These videos exist already, do not repeat their subject: {done[-40:]}. Answer JSON {{"pick": number or null, "topic": short English topic name}}. Use null if none matters to most students.\n{listed(ns)}')
    i = a.get('pick')
    if not isinstance(i, int) or not 0 <= i < len(ns): return None
    return str(a.get('topic') or 'IGNOU update')[:90], *facts_of([ns[i]])
def topic_prompt(topic, facts):
    return f"""{RULES}
TOPIC: {topic}
Use ONLY these facts, and leave out anything they do not say:
---
{facts}
---
Order: cover, 5 to 7 useful slides, closing statement. "questions" lists the points covered."""

def main(only_check=False):
    need = ['SHEET_URL', 'GEMINI_API_KEY'] + ([] if DRY else ['YT_CLIENT_ID', 'YT_CLIENT_SECRET', 'YT_REFRESH_TOKEN'])
    missing = [k for k in need if not os.environ.get(k)]
    if missing:
        log('Setup baaki hai. Ye GitHub Secrets daalo:', ', '.join(missing))
        if os.environ.get('GITHUB_OUTPUT'): open(os.environ['GITHUB_OUTPUT'], 'a').write('due=false\n')
        if os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch': sys.exit(1)
        return
    s = sheet_read(); yt = None; videos = []
    if not DRY or os.environ.get('YT_REFRESH_TOKEN'):
        yt, pl = youtube(); videos = channel_videos(yt, pl)
    cs, topics, lg = courses(s['Sheet1']), s['Topics'], s['Log']
    names = {c['name'].lower(): c['code'] for c in cs if c['name']}
    def code_of(t):                                  # a code, with or without the space, or a course name from Sheet1
        m = CODE.search(t.upper()); return f'{m[1]} {m[2]}' if m else names.get(t.lower())
    # 1. videos that have gone live since the last run
    cells = []
    for i, r in enumerate(lg, 1):
        v = next((v for v in videos if cell(r, 5) == 'Scheduled' and (v['id'] in cell(r, 6) or v['title'] == cell(r, 2))), None)
        if v and v['privacy'] == 'public':
            link = 'https://www.youtube.com/watch?v=' + v['id']; cells += [['Log', i, 6, 'Posted'], ['Log', i, 7, link]]
            c = next((c for c in cs if c['code'] == code_of(cell(r, 1))), None)
            if c: cells += [['Sheet1', c['row'], 5, 'Posted'], ['Sheet1', c['row'], 6, link]]
            j = next((j for j, t in enumerate(topics, 1) if j > 1 and cell(t, 0) and (cell(t, 0) == cell(r, 1) or code_of(cell(t, 0)) and code_of(cell(t, 0)) == code_of(cell(r, 1)))), None)
            if j: cells += [['Topics', j, 3, 'Posted'], ['Topics', j, 4, link]]
    if cells: sheet_write(cells)
    stale = stale_thumbs(cs, {code_of(cell(r, 1)) for r in lg[1:]}, videos) if yt else []
    planned = []                                     # posts another tool has scheduled, as written in Log
    for r in lg:
        for f in ('%d %b %Y, %I:%M %p', '%d %b %Y, %H:%M'):
            try:
                if cell(r, 5) == 'Scheduled': planned.append(dt.datetime.strptime(cell(r, 3), f).replace(tzinfo=IST)); break
            except ValueError: pass
    slot = free_slot(videos, planned)
    if only_check:
        due = bool(slot or DRY or FORCE or stale); log('Video due:', bool(slot), '| thumbnails to change:', len(stale))
        if os.environ.get('GITHUB_OUTPUT'): open(os.environ['GITHUB_OUTPUT'], 'a').write(f'due={str(due).lower()}\n')
        return
    if stale and not DRY and not FORCE: fresh_thumbs(yt, stale)
    if not slot and not (DRY or FORCE): log('Next slots are already filled. Nothing to do.'); return
    slot = slot or now() + dt.timedelta(hours=2); log('Slot:', fmt(slot))
    # 2. what to make
    jobs = []
    def add_code(code, row=None):
        c = next((c for c in cs if c['code'] == code), None) or {'code': code, 'name': '', 'exam': None, 'row': None}
        jobs.append(('course', c, row))
    def add_topic(t, row=None):
        k = code_of(t); add_code(k, row) if k else jobs.append(('topic', t, row))
    if FORCE: add_topic(FORCE)
    else:
        again, rows = [], {}                                    # course codes listed in Topics wait for their exam date; own topics and rows with a "needed by" go first
        for i, r in enumerate(topics, 1):
            if i < 2 or not cell(r, 0) or cell(r, 2): continue
            if cell(r, 0).lower() in ('course code', 'name of the course', 'discipline', 'credits'): continue      # headings copied along
            k = code_of(cell(r, 0))
            if k and not cell(r, 1): rows.setdefault(k, i)
            elif cell(r, 4).startswith(BAD): again.append((cell(r, 0), i))
            else: add_topic(cell(r, 0), i)
        if not any(cell(r, 0) == now().strftime('%d %b %Y') and cell(r, 4).endswith('news') for r in lg): jobs.append(('news', None, None))
        rest = order(cs, slot); known = {c['code'] for c in rest}
        extra = [c for c in rest if not (c['exam'] and c['exam'] >= slot.date())]
        for c in rest:
            if c not in extra: jobs.append(('course', c, rows.get(c['code'])))
        for k, i in rows.items():
            if k not in known and not urdu({'code': k}): add_code(k, i)
        for c in sorted(extra, key=lambda c: c['code'] not in rows): jobs.append(('course', c, rows.get(c['code'])))
        for t, i in again: add_topic(t, i)
    # 3. make the first one that works
    fails = skipped = 0
    for kind, x, row in jobs:
        try:
            if kind == 'course':
                name = x['code']; v = None if FORCE else on_channel(name, videos)
                if v and row and cell(topics[row - 1], 1) and v['time'] < now() - dt.timedelta(days=30): v = None     # asked for again, and the old video is old
                if v:
                    st, link = 'Posted' if v['privacy'] == 'public' else 'Scheduled', 'https://www.youtube.com/watch?v=' + v['id']
                    if x['row']: sheet_write([['Sheet1', x['row'], 5, st], ['Sheet1', x['row'], 6, link], ['Sheet1', x['row'], 8, 'Channel par pehle se hai']])
                    if row: sheet_write([['Topics', row, 3, st], ['Topics', row, 4, link], ['Topics', row, 5, 'Channel par pehle se hai']])
                    continue
                got = papers(name)
                if len(got) < 3:
                    log(name, 'skipped: fewer than 3 papers'); skipped += 1
                    if x['row']: sheet_write([['Sheet1', x['row'], 8, f'Sirf {len(got)} papers mile, video nahi bani']])
                    if row: sheet_write([['Topics', row, 5, 'Is code ke 3 purane papers nahi mile'], ['Topics', row, 3, 'Skip']])
                    if skipped >= 12: break
                    continue
                p = write_script(course_prompt(x, got), [g[1] for g in got], 'Source: IGNOU question papers: ' + ', '.join(g[0] for g in got))
            else:
                if kind == 'news':
                    n = notice([cell(r, 2) for r in lg])
                    if not n: log('No new official notice'); continue
                    name, facts, files = n
                else:
                    name, n = x, researched(x)
                    if not n: sheet_write([['Topics', row, 3, 'Skip'], ['Topics', row, 5, 'IGNOU ki official jaankari nahi mili']]) if row else None; continue
                    facts, files = n
                p = write_script(topic_prompt(name, facts), files, f'Jaankari {now():%d %b %Y} ko check ki gayi.', name, facts)
            source = json.load(open('video.json')); state = ''
            if kind == 'course': source['thumbnail'], state = course_thumb(x)
            else: source['thumbnail'] = other_thumb(p['thumbnail'], kind == 'news')
            r = frames(source); log(r.stdout[-1500:])
            if r.returncode: raise RuntimeError('render: ' + r.stderr[-500:])
        except Busy as e:
            if kind == 'news' and models(): log('News check left out:', e); continue
            log('Stopped for now, the next hourly run tries again:', e)
            sys.exit(1 if FORCE or slot - now() < dt.timedelta(hours=8) else 0)      # red, with an e-mail from GitHub, only when a slot is about to stay empty
        except Exception as e:
            label = x if isinstance(x, str) else (x or {}).get('code'); log(kind, label, 'failed:', type(e).__name__, str(e)[:600])
            if kind == 'news': continue
            fails += 1; note = f'{BAD} ({now():%d %b}), baad me dobara try hogi'
            if row: sheet_write([['Topics', row, 5, note]])
            if kind == 'course' and x['row']: sheet_write([['Sheet1', x['row'], 8, note]])
            if fails >= 3: raise SystemExit('Three topics failed in this run. They moved to the end of the queue; the next run goes on with others.')
            continue
        out = os.path.join(WORK, 'out'); m = {'title': re.sub(r'[<>]', '', p['title'])[:98], 'description': description(p, open(f'{out}/chapters.txt', encoding='utf-8').read()), 'tags': tags(p)}
        json.dump(m, open(f'{out}/youtube.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        if DRY: log('DRY RUN done:', m['title']); return
        if slot - now() < dt.timedelta(minutes=20): slot = now() + dt.timedelta(minutes=30)
        vid, pic = upload(yt, f'{out}/video.mp4', f'{out}/thumbnail.png', m, slot); link = 'https://www.youtube.com/watch?v=' + vid
        cells = []
        if kind == 'course' and x['row']: cells += [['Sheet1', x['row'], 5, 'Scheduled'], ['Sheet1', x['row'], 6, link], ['Sheet1', x['row'], 8, fmt(slot) + (f' | {state}' if pic else '')]]
        if row: cells += [['Topics', row, 3, 'Scheduled'], ['Topics', row, 4, link], ['Topics', row, 5, fmt(slot)]]
        logname = name
        sheet_write(cells, [[now().strftime('%d %b %Y'), logname, m['title'], fmt(slot), 'GitHub news' if kind == 'news' else 'GitHub', 'Scheduled', link]])
        log('SCHEDULED', link, fmt(slot)); return
    log('No topic left to make.')
if __name__ == '__main__': main('check' in sys.argv[1:])
