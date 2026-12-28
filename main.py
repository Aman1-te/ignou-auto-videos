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
def fmt(t): return t.strftime('%d %b %Y, %I:%M %p')

# ---------- Google Sheet (through the Apps Script in the sheet) ----------
WEBAPP = 'https://script.google.com/macros/s/AKfycbxbdW3Fi_NN6G9ostC6MTrl5GSBxP3ILFzpj7doQ75RjvP9DKVKPKW1eIeLXd-vL1ur/exec'
def sheet_key():
    k = os.environ['SHEET_URL'].strip().split('key=')[-1]
    if os.environ.get('GITHUB_ACTIONS'): print('::add-mask::' + k, flush=True)
    return k
def sheet_read():
    for i in range(3):
        try: d = requests.get(WEBAPP, params={'key': sheet_key()}, timeout=60).json(); break
        except Exception as x: log('sheet read:', type(x).__name__); time.sleep(5)
    else: raise SystemExit('Sheet nahi khuli. Apps Script ki deployment me "Who has access: Anyone" check karo.')
    if d.get('error'): raise SystemExit('Sheet: ' + d['error'])
    return d
def sheet_write(cells=(), rows=()):
    if DRY: log('dry run, sheet not changed:', cells, rows); return
    for i in range(3):
        try:
            r = requests.post(WEBAPP, params={'key': sheet_key()}, json={'cells': list(cells), 'log': list(rows)}, timeout=60)
            if r.ok and r.json().get('ok'): return
            log('sheet write:', r.text[:200])
        except Exception as x: log('sheet write:', type(x).__name__)
        time.sleep(5)
    log('WARNING: sheet was not updated')
def cell(r, i): return str(r[i]).strip() if len(r) > i else ''

# ---------- YouTube ----------
def youtube():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    yt = build('youtube', 'v3', cache_discovery=False, credentials=Credentials(None, refresh_token=os.environ['YT_REFRESH_TOKEN'],
        token_uri='https://oauth2.googleapis.com/token', client_id=os.environ['YT_CLIENT_ID'], client_secret=os.environ['YT_CLIENT_SECRET']))
    me = yt.channels().list(part='id,snippet,contentDetails', mine=True).execute().get('items', [])
    if not me or me[0]['id'] != CHANNEL:
        raise SystemExit('STOP: this login is for "%s", not IGNOU Important Questions. Nothing was uploaded.' % (me[0]['snippet']['title'] if me else 'no channel'))
    return yt, me[0]['contentDetails']['relatedPlaylists']['uploads']
def channel_videos(yt, playlist):
    ids, page = [], None
    while len(ids) < 1000:
        r = yt.playlistItems().list(part='contentDetails', playlistId=playlist, maxResults=50, pageToken=page).execute()
        ids += [x['contentDetails']['videoId'] for x in r['items']]; page = r.get('nextPageToken')
        if not page: break
    out = []
    for i in range(0, len(ids), 50):
        for v in yt.videos().list(part='snippet,status', id=','.join(ids[i:i + 50])).execute()['items']:
            t = v['status'].get('publishAt') or v['snippet']['publishedAt']
            out.append({'id': v['id'], 'title': v['snippet']['title'], 'privacy': v['status']['privacyStatus'], 'planned': bool(v['status'].get('publishAt')),
                        'time': dt.datetime.fromisoformat(t.replace('Z', '+00:00')).astimezone(IST)})
    return out
def free_slot(videos, extra=(), t=None):
    t = t or now(); busy = [v['time'] for v in videos if v['planned'] or v['privacy'] == 'public'] + list(extra)
    for d in range(3):
        for h in SLOTS:
            s = (t + dt.timedelta(days=d)).replace(hour=h, minute=0, second=0, microsecond=0)
            if s - t < dt.timedelta(hours=1, minutes=30) or s - t > dt.timedelta(hours=26): continue
            if all(abs((s - b).total_seconds()) > 7200 for b in busy): return s
def upload(yt, path, thumb, m, slot):
    from googleapiclient.http import MediaFileUpload
    body = {'snippet': {'title': m['title'], 'description': m['description'], 'tags': m['tags'], 'categoryId': '27', 'defaultLanguage': 'hi', 'defaultAudioLanguage': 'hi'},
            'status': {'privacyStatus': 'private', 'publishAt': slot.astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'selfDeclaredMadeForKids': False}}
    req = yt.videos().insert(part='snippet,status', body=body, media_body=MediaFileUpload(path, chunksize=8 << 20, resumable=True)); r = None
    while r is None: _, r = req.next_chunk(num_retries=5)
    try: yt.thumbnails().set(videoId=r['id'], media_body=MediaFileUpload(thumb)).execute()
    except Exception as x: log('thumbnail not set (the channel may need phone verification):', str(x)[:150])
    return r['id']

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
def gemini(prompt, pdfs=(), search=False, want_json=True):
    parts = [{'inline_data': {'mime_type': 'application/pdf', 'data': base64.b64encode(p).decode()}} for p in pdfs] + [{'text': prompt}]
    body = {'contents': [{'role': 'user', 'parts': parts}], 'generationConfig': {'temperature': 0.5}}
    if search: body['tools'] = [{'google_search': {}}]
    elif want_json: body['generationConfig']['responseMimeType'] = 'application/json'
    why = ''
    for turn in range(5):
        for m in list(models()):
            try: r = requests.post(f'{GEM}models/{m}:generateContent', json=body, headers={'x-goog-api-key': os.environ['GEMINI_API_KEY']}, timeout=300)
            except requests.RequestException as x: why = type(x).__name__; continue
            if r.ok:
                c = (r.json().get('candidates') or [{}])[0]
                t = ''.join(p.get('text', '') for p in c.get('content', {}).get('parts', []) if not p.get('thought'))
                if t.strip():
                    if search: return t, [w.get('web', {}).get('title', '') + ' ' + w.get('web', {}).get('uri', '') for w in c.get('groundingMetadata', {}).get('groundingChunks', [])]
                    if not want_json: return t
                    try: return json.loads(re.sub(r'^```(?:json)?|```$', '', t.strip()).strip())
                    except ValueError: why = m + ': bad JSON'; continue
            why = f'{m}: {r.status_code} {r.text[:120]}'; log('Gemini', why.split('{')[0])
            if r.status_code == 404: models().remove(m)
        time.sleep(40 + 40 * turn)
    raise RuntimeError('Gemini did not answer: ' + why)

# ---------- question papers ----------
def papers(code):
    a, b = CODE.search(code).groups(); n = f'{a}-{b}'; base = 'https://www.ignou.ac.in/viewFile/ldd/'
    y = now().year; sets = []
    for yr in (y, y - 1):
        sets += [(f'December {yr}', f'{base}qpdec{yr}/{n}.pdf'), (f'June {yr}', f'{base}qpjune{yr}/{n}.pdf')]
    sets.append(('December 2024', f'{base}downloads/{n}.pdf'))
    for s in ('June 2024', 'December 2023', 'June 2023', 'December 2022', 'June 2022'):
        sets.append((s, f'https://webservices.ignou.ac.in/Pre-Question/Question%20Paper%20{s.replace(" ", "%20")}/CBCS/BAG-BCOMG-BSCG/{n}.pdf'))
    got = []
    for name, url in sets:
        if len(got) == 5: break
        for i in range(2):
            try:
                r = requests.get(url, headers=UA, timeout=60)
                if r.ok and r.content[:5] == b'%PDF-' and len(r.content) < 6_000_000: got.append((name, r.content))
                elif r.status_code not in (404, 410): log(name, r.status_code)
                break
            except requests.RequestException as x: log(name, type(x).__name__); time.sleep(4)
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
            if m: out.append({'row': i, 'col': c, 'raw': cell(r, c), 'code': f'{m[1]} {m[2]}', 'name': cell(r, c + 1), 'status': cell(r, 4), 'exam': exam_day(cell(r, 6)), 'note': cell(r, 7)}); break
    return out
def urdu(c): return c['code'].startswith('BUD') or c['code'] == 'BHDAE 182'
def on_channel(code, videos):
    k = code.replace(' ', ''); return next((v for v in videos if k in re.sub(r'[\s-]', '', v['title'].upper())), None)
def order(cs, slot):
    todo = [c for c in cs if not c['status'] and not c['note'] and not urdu(c)]
    dated = [c for c in todo if c['exam'] and dt.datetime.combine(c['exam'], dt.time(9), IST) > slot]
    big = [c for c in dated if c['code'] == 'BEVAE 181']; near = sorted((c for c in dated if c not in big), key=lambda c: c['exam'])
    urgent = [c for c in near if (c['exam'] - slot.date()).days <= 1]
    return urgent + big + [c for c in near if c not in urgent] + [c for c in todo if not c['exam'] or c['exam'] < slot.date()]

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
"title": under 90 characters, starts with what students search. "summary": 3 or 4 sentences. "tags": 8 to 12. "thumbnail": top max 12, main max 20, sub max 24, pill max 18 characters.
HONESTY: only facts you are sure of; leave out the rest. Never say 100%, guaranteed, pakka, confirm aayega or leaked. Do not write any web address. Do not claim to be IGNOU."""
def course_prompt(c, got):
    ex = f'The exam is on {c["exam"].strftime("%d %B %Y")}.' if c['exam'] and c['exam'] >= now().date() else 'Do not mention an exam date.'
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
        for k in ('top', 'main', 'sub', 'pill'): p['thumbnail'][k]
        text = json.dumps(p, ensure_ascii=False)
        for x in ('100%', 'guarantee', 'pakka', 'leaked', 'http', 'ignou.ac.in', 'गारंटी', 'पक्का'):
            if x in text.lower(): bad.append(f'remove "{x}"')
        p['summary'], p['questions'], p['tags'], p['ticker']
    except (KeyError, TypeError, AttributeError, IndexError) as x: bad.append(f'JSON shape is wrong: {type(x).__name__} {x}')
    return bad
def config(p, source):
    brand = {'name': 'IGNOU Important Questions', 'mark': 'IQ', 'photo': 'photo.jpg' if os.path.exists('photo.jpg') else '',
             'ticker': ['IGNOU Important Questions ko SUBSCRIBE kijiye'] + [str(x)[:60] for x in p['ticker'][:2]] + ['Guides: ideasforstartups.co']}
    sl = norm(p)['slides']
    for s in sl:
        s['heading'] = s.get('heading') or s.get('chapter') or ''
        if s['type'] in ('qa', 'cards'): s['source'] = source
        else: s.pop('source', None)
    if all(len(x) <= 16 for x in sl[-1].get('lines', [])): sl[-1]['photo'] = True
    return {'file': 'video', 'speed': 1.3, 'voice': 'hm_omega', 'brand': brand, 'thumbnail': p['thumbnail'], 'slides': sl}
def frames(cfg, *a):
    json.dump(cfg, open('video.json', 'w', encoding='utf-8'), ensure_ascii=False)
    return subprocess.run([sys.executable, 'make_video.py', 'video.json', WORK, *a], capture_output=True, text=True)
def write_script(prompt, pdfs, source):
    fix, p = '', None
    if SHORT: prompt += '\nTHIS IS A SHORT SAMPLE. Ignore the slide count, the order and the word count above: exactly 4 slides (cover, cards, one qa with 3 points, closing dark statement) and 110 to 160 spoken words in total.'
    for i in range(4):
        p = gemini(prompt + fix, pdfs); bad = check(p)
        if not bad:
            r = frames(config(p, source), '--stills')
            if r.returncode: bad = [r.stderr.strip()[-700:]]
        if not bad:
            q = gemini('You are a strict subject teacher. Check every factual statement in this video script against the attached material and your own knowledge. '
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
def researched(topic):
    """Facts for a typed topic, only when Google Search through Gemini gives sources."""
    t, src = gemini(f'Today is {now():%d %B %Y}. Research this for IGNOU students: "{topic}". List only facts found in the search results, each with its date and source site. Prefer official IGNOU pages. If there is nothing reliable, answer NOTHING.', search=True)
    return None if len(src) < 2 or t.strip().upper().startswith('NOTHING') else t
def notice(done):
    t, src = gemini(f'Today is {now():%d %B %Y}. Find ONE important new IGNOU notice published in the last 3 days on ignou.ac.in (date sheet change, last date extension, hall ticket, result, assignment, re-registration). '
                    f'Not these: {done[-25:]}. First line: a short topic name. Then the facts with dates, exactly as in the notice. If there is none, or no official IGNOU page confirms it, answer NOTHING.', search=True)
    if t.strip().upper().startswith('NOTHING') or not any('ignou.ac.in' in s for s in src): return None
    return t.strip().split('\n')[0].strip('*# ')[:90], t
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
    # 1. videos that have gone live since the last run
    cells = []
    for i, r in enumerate(lg, 1):
        v = next((v for v in videos if cell(r, 5) == 'Scheduled' and (v['id'] in cell(r, 6) or v['title'] == cell(r, 2))), None)
        if v and v['privacy'] == 'public':
            link = 'https://www.youtube.com/watch?v=' + v['id']; cells += [['Log', i, 6, 'Posted'], ['Log', i, 7, link]]
            c = next((c for c in cs if c['code'] == cell(r, 1)), None)
            if c: cells += [['Sheet1', c['row'], 5, 'Posted'], ['Sheet1', c['row'], 6, link]]
            j = next((j for j, t in enumerate(topics, 1) if j > 1 and cell(t, 0) == cell(r, 1)), None)
            if j: cells += [['Topics', j, 3, 'Posted'], ['Topics', j, 4, link]]
    if cells: sheet_write(cells)
    planned = []                                     # posts another tool has scheduled, as written in Log
    for r in lg:
        for f in ('%d %b %Y, %I:%M %p', '%d %b %Y, %H:%M'):
            try:
                if cell(r, 5) == 'Scheduled': planned.append(dt.datetime.strptime(cell(r, 3), f).replace(tzinfo=IST)); break
            except ValueError: pass
    slot = free_slot(videos, planned)
    if only_check:
        due = bool(slot or DRY or FORCE); log('Video due:', due)
        if os.environ.get('GITHUB_OUTPUT'): open(os.environ['GITHUB_OUTPUT'], 'a').write(f'due={str(due).lower()}\n')
        return
    if not slot and not (DRY or FORCE): log('Next slots are already filled. Nothing to do.'); return
    slot = slot or now() + dt.timedelta(hours=2); log('Slot:', fmt(slot))
    # 2. what to make
    jobs = []
    def add_code(code, row=None):
        c = next((c for c in cs if c['code'] == code), None) or {'code': code, 'name': '', 'exam': None, 'row': None}
        jobs.append(('course', c, row))
    def add_topic(t, row=None):
        m = CODE.search(t.upper()); add_code(f'{m[1]} {m[2]}', row) if m else jobs.append(('topic', t, row))
    if FORCE: add_topic(FORCE)
    else:
        rows = {}                                    # course codes listed in Topics wait for their exam date; own topics and rows with a "needed by" go first
        for i, r in enumerate(topics, 1):
            if i < 2 or not cell(r, 0) or cell(r, 2): continue
            m = CODE.search(cell(r, 0).upper())
            if m and not cell(r, 1): rows.setdefault(f'{m[1]} {m[2]}', i)
            else: add_topic(cell(r, 0), i)
        if not any(cell(r, 0) == now().strftime('%d %b %Y') and cell(r, 4).endswith('news') for r in lg): jobs.append(('news', None, None))
        rest = order(cs, slot); known = {c['code'] for c in rest}
        extra = [c for c in rest if not (c['exam'] and c['exam'] >= slot.date())]
        for c in rest:
            if c not in extra: jobs.append(('course', c, rows.get(c['code'])))
        for k, i in rows.items():
            if k not in known and not urdu({'code': k}): add_code(k, i)
        for c in sorted(extra, key=lambda c: c['code'] not in rows): jobs.append(('course', c, rows.get(c['code'])))
    # 3. make the first one that works
    fails = 0
    for kind, x, row in jobs:
        try:
            if kind == 'course':
                name = x['code']; v = None if FORCE or (row and cell(topics[row - 1], 1)) else on_channel(name, videos)
                if v:
                    st, link = 'Posted' if v['privacy'] == 'public' else 'Scheduled', 'https://www.youtube.com/watch?v=' + v['id']
                    if x['row']: sheet_write([['Sheet1', x['row'], 5, st], ['Sheet1', x['row'], 6, link], ['Sheet1', x['row'], 8, 'Channel par pehle se hai']])
                    if row: sheet_write([['Topics', row, 3, st], ['Topics', row, 4, link], ['Topics', row, 5, 'Channel par pehle se hai']])
                    continue
                got = papers(name)
                if len(got) < 3:
                    log(name, 'skipped: fewer than 3 papers'); fails += 1
                    if x['row'] and got: sheet_write([['Sheet1', x['row'], 8, f'Sirf {len(got)} papers mile, video nahi bani']])
                    if row: sheet_write([['Topics', row, 5, 'Is code ke 3 purane papers nahi mile']]); sheet_write([['Topics', row, 3, 'Skip']])
                    if fails > 6: raise SystemExit('Too many courses without papers. Is ignou.ac.in reachable?')
                    continue
                p = write_script(course_prompt(x, got), [g[1] for g in got], 'Source: IGNOU question papers: ' + ', '.join(g[0] for g in got))
            else:
                if kind == 'news':
                    n = notice([cell(r, 1) for r in lg])
                    if not n: log('No new official notice'); continue
                    name, facts = n
                else:
                    name, facts = x, researched(x)
                    if not facts: sheet_write([['Topics', row, 3, 'Skip'], ['Topics', row, 5, 'Bharosemand source nahi mila']]) if row else None; continue
                p = write_script(topic_prompt(name, facts), [], f'Jaankari {now():%d %b %Y} ko check ki gayi.')
            source = json.load(open('video.json'))
            r = frames(source); log(r.stdout[-1500:])
            if r.returncode: raise RuntimeError('render: ' + r.stderr[-500:])
        except (RuntimeError, requests.RequestException) as e:
            log(kind, x if isinstance(x, str) else (x or {}).get('code'), 'failed:', e); fails += 1
            if kind == 'news': fails -= 1
            if fails >= 3: raise SystemExit('Three topics failed, stopping. The next run tries again.')
            continue
        out = os.path.join(WORK, 'out'); m = {'title': re.sub(r'[<>]', '', p['title'])[:98], 'description': description(p, open(f'{out}/chapters.txt', encoding='utf-8').read()), 'tags': tags(p)}
        json.dump(m, open(f'{out}/youtube.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
        if DRY: log('DRY RUN done:', m['title']); return
        if slot - now() < dt.timedelta(minutes=20): slot = now() + dt.timedelta(minutes=30)
        vid = upload(yt, f'{out}/video.mp4', f'{out}/thumbnail.png', m, slot); link = 'https://www.youtube.com/watch?v=' + vid
        cells = []
        if kind == 'course' and x['row']: cells += [['Sheet1', x['row'], 5, 'Scheduled'], ['Sheet1', x['row'], 6, link], ['Sheet1', x['row'], 8, fmt(slot)]]
        if row: cells += [['Topics', row, 3, 'Scheduled'], ['Topics', row, 4, link], ['Topics', row, 5, fmt(slot)]]
        logname = cell(topics[row - 1], 0) if row else name
        sheet_write(cells, [[now().strftime('%d %b %Y'), logname, m['title'], fmt(slot), 'GitHub news' if kind == 'news' else 'GitHub', 'Scheduled', link]])
        log('SCHEDULED', link, fmt(slot)); return
    log('No topic left to make.')
if __name__ == '__main__': main('check' in sys.argv[1:])
