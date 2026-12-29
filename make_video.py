"""Usage: python3 make_video.py VIDEO.json WORKDIR [--stills]
Turns one JSON file into a narrated, branded 1080p MP4, a thumbnail and YouTube chapters."""
import asyncio, glob, hashlib, html, json, math, os, re, shutil, subprocess, sys
import cv2, numpy as np, soundfile as sf

V = json.load(open(sys.argv[1], encoding='utf-8')); W = os.path.abspath(sys.argv[2]); STILLS = '--stills' in sys.argv; THUMB = '--thumb' in sys.argv      # --thumb: only the thumbnail
BASE = os.path.dirname(os.path.abspath(sys.argv[1]))
B = V['brand']; SPEED = V.get('speed', 1.3); VOICE = V.get('voice', 'hm_omega'); FPS = 30
C = {'dark': '#10243E', 'light': '#FAF6EC', 'accent': '#F2A922', 'card': '#FFFDF7', **B.get('colors', {})}
OUT = os.path.join(W, 'out'); TMP = os.path.join(W, 'tmp'); os.makedirs(OUT, exist_ok=True); os.makedirs(TMP, exist_ok=True)
e = html.escape
# The phonemizer drops a vowel in 31; add other fixes here.
FIX = {'ˌɪktːˈiːs': 'ɪkˌʌtːˈiːs'}

def photo():
    p = B.get('photo')
    if not p: return ''
    p = p if os.path.isabs(p) else os.path.join(BASE, p)
    return 'file://' + p

FONT = ''.join(f"@font-face{{font-family:'{n}';font-weight:{w};src:url('file://{W}/node_modules/@fontsource/{f}/files/{f}-{s}-{w}-normal.woff2');unicode-range:{r}}}"
    for f, n, ws in (('baloo-2', 'Baloo 2', (700, 800)), ('mukta', 'Mukta', (400, 700))) for w in ws
    for s, r in (('latin', 'U+0000-00FF,U+2000-206F,U+20B9'), ('devanagari', 'U+0900-097F,U+200C-200D')))
CSS = FONT + f"""
*{{box-sizing:border-box;margin:0}}body{{width:1920px;height:1080px;overflow:hidden}}
section{{width:1920px;height:1080px;position:relative;padding:136px 128px 180px;display:flex;flex-direction:column;background:{C['light']};color:{C['dark']};font-family:'Mukta',Arial;font-size:46px;line-height:1.35}}
.dark{{background:{C['dark']};color:{C['light']}}}.sun{{background:{C['accent']}}}
h1,h2,h3,.big,.n,.badge,.tick{{font-family:'Baloo 2',Arial;line-height:1.1}}
h1{{font-size:156px;font-weight:800}}h2{{font-size:84px;font-weight:700}}h3{{font-size:54px;font-weight:700}}
.big{{font-size:120px;font-weight:800;line-height:1.08}}.acc{{color:{C['accent']}}}.sp{{flex:1}}.note{{font-size:52px}}
.row{{display:flex;gap:40px;margin-top:52px;flex:1;max-height:480px}}
.card{{flex:1;padding:52px;border-radius:24px;background:{C['card']};border:3px solid {C['dark']};display:flex;flex-direction:column;gap:22px;color:{C['dark']}}}
.card.dk{{background:{C['dark']};color:{C['light']}}}.card.dk h3{{color:{C['accent']}}}
.step{{display:flex;align-items:center;gap:40px;padding:14px 40px;border-radius:20px;background:{C['card']};border:3px solid {C['dark']}}}
.steps{{display:flex;flex-direction:column;gap:18px;margin-top:44px}}.n{{font-size:52px;font-weight:800;width:56px}}.step.now{{background:{C['accent']}}}
.pill{{align-self:flex-start;background:{C['accent']};color:{C['dark']};font-weight:700;font-size:60px;padding:16px 44px;border-radius:20px}}
.qn{{align-self:flex-start;background:{C['accent']};color:{C['dark']};font-weight:700;font-size:40px;padding:8px 32px;border-radius:16px;margin-bottom:24px}}.q{{font-size:64px;line-height:1.18}}
.pts{{margin-top:34px;gap:14px;font-size:43px}}.pts .step{{padding:9px 36px}}.pts .n{{font-size:46px}}
.src{{position:absolute;left:128px;bottom:92px;font-size:26px}}.off{{visibility:hidden}}
.badge{{position:absolute;top:40px;right:48px;display:flex;align-items:center;gap:18px;background:{C['dark']};color:{C['light']};border:3px solid {C['accent']};border-radius:60px;padding:10px 32px 10px 14px;font-size:32px;font-weight:700}}
.badge .m,.badge img{{width:60px;height:60px;border-radius:50%;object-fit:cover;background:{C['accent']};color:{C['dark']};display:flex;align-items:center;justify-content:center;font-size:32px;font-weight:800;padding-top:4px}}.badge img{{padding:0}}
.me{{position:absolute;right:128px;top:270px;width:460px;height:460px;border-radius:50%;object-fit:cover;border:10px solid {C['accent']}}}
.tick{{position:absolute;left:0;top:0;height:64px;white-space:nowrap;background:{C['accent']};color:{C['dark']};font-size:34px;font-weight:700;padding-top:14px}}
"""
def badge():
    ph = photo(); m = f'<img src="{ph}">' if ph else f'<span class="m">{e(B.get("mark", B["name"][:1]))}</span>'
    return f'<div class="badge">{m}<span>{e(B["name"])}</span></div>'
def k(i, n): return min(i, n - 1)

def slide(s):
    n = len(s['say']); t = s['type']; th = s.get('theme', 'dark' if t == 'cover' else ''); r = lambda i: f'data-r="{k(i, n)}"'
    me = f'<img class="me" src="{photo()}">' if photo() and (t == 'cover' or s.get('photo')) else ''
    src = f'<p class="src">{e(s["source"])}</p>' if s.get('source') else ''
    hd = f'<h2 class="{"acc" if th == "dark" else ""}">{e(s.get("heading", ""))}</h2>'
    if t == 'cover':
        b = f'<p class="note acc">{e(s["kicker"])}</p><div class="sp"></div><h1>{"<br>".join(map(e, s["title"]))}</h1><div class="sp"></div><p class="pill" {r(n - 1)}>{e(s["pill"])}</p>'
    elif t == 'cards':
        cs = s['cards']
        b = hd + '<div class="row">' + ''.join(f'<div class="card {"dk" if c.get("dark") else ""}" {r(i)}><h3>{e(c["h"])}</h3>' + (f'<p class="big">{e(c["big"])}</p>' if c.get('big') else '') + ''.join(f'<p>{e(l)}</p>' for l in c.get('lines', [])) + '</div>' for i, c in enumerate(cs)) + '</div>'
        b += '<div class="sp"></div>' + (f'<p class="note" {r(len(cs))}>{e(s["note"])}</p>' if s.get('note') else '')
    elif t == 'steps':
        b = hd + '<div class="steps">' + ''.join(f'<div class="step" {r(i)}><p class="n">{i + 1}</p><p>{e(x)}</p></div>' for i, x in enumerate(s['steps'])) + '</div>'
    elif t == 'statement':
        o = 1 if n >= 3 else 0
        b = hd + f'<div class="sp"></div><p class="big" {r(o)}>{"<br>".join(map(e, s["lines"]))}</p><div class="sp"></div>' + (f'<p class="note" {r(o + 1)}>{e(s["note"])}</p>' if s.get('note') else '')
    elif t == 'qa':
        b = f'<p class="qn">{e(s["heading"])}</p><h2 class="q">{e(s["question"])}</h2><div class="steps pts">' + ''.join(f'<div class="step" {r(i + 1)}><p class="n">{i + 1}</p><p>{e(x)}</p></div>' for i, x in enumerate(s['points'])) + '</div>'
    else: raise SystemExit(f'Unknown slide type: {t}')
    return f'<section class="{th}">{me}{b}{src}{badge()}</section>'

JS = """i=>{document.querySelectorAll('[data-r]').forEach(x=>{x.classList.toggle('off',+x.dataset.r>i);x.classList.toggle('now',+x.dataset.r==i)});
const bad=[];document.querySelectorAll('section *').forEach(x=>{if(x.closest('.badge')||x.matches('.src,.sp,.me'))return;const q=x.getBoundingClientRect();if(q.bottom>972||q.right>1830||x.scrollWidth>x.clientWidth+3&&x.clientWidth)bad.push(x.textContent.slice(0,50))});return bad}"""

def thumb(t, mark, name, ph):
    """The channel's own thumbnail look: white bar with the code, blue panel, white-red-green lines, red strip."""
    sh = lambda c, d: f'color:{c};text-shadow:' + ','.join(f'{i}px {i}px 0 {d}' for i in range(1, 6)) + ',7px 9px 8px rgba(0,0,30,.45)'
    red = "color:#F00D0D;-webkit-text-stroke:14px #fff;paint-order:stroke fill;filter:drop-shadow(5px 6px 0 #7d0000)"
    line = ''.join(f'<span style="{red if i == 1 else sh("#fff", "#8d94a8")}">{e(x)}</span>' for i, x in enumerate(t['hook']) if x)
    who = f'<img src="{ph}" style="width:150px;height:150px;border-radius:50%;object-fit:cover;border:7px solid #E31212">' if ph else f'<div style="width:112px;height:112px;border-radius:50%;background:#1F3FC4;border:7px solid #F2A922;color:#fff;font-size:62px;display:flex;align-items:center;justify-content:center;padding-top:10px">{e(mark)}</div><div style="font-size:33px;line-height:1;color:#1F3FC4">IMPORTANT<br><span style="color:#E31212">QUESTIONS</span></div>'
    seal = f'''<svg width="196" height="176" viewBox="0 0 196 176"><path d="M0 104l58-12v46l-58 10 18-24zM196 104l-58-12v46l58 10-18-24z" fill="#B30909"/><polygon points="{' '.join(f"{98 + r * math.cos(a * 3.14159 / 20):.0f},{84 + r * math.sin(a * 3.14159 / 20):.0f}" for a in range(40) for r in [82 if a % 2 else 73])}" fill="#F2A922"/><circle cx="98" cy="84" r="60" fill="#8E0B0B" stroke="#FFE08A" stroke-width="4"/><text x="98" y="{80 if len(t['seal']) > 1 else 100}" text-anchor="middle" font-size="{58 if len(t['seal'][0]) < 3 else 44}" fill="#fff">{e(t['seal'][0])}</text>{f'<text x="98" y="114" text-anchor="middle" font-size="27" fill="#FFE08A">{e(t["seal"][1])}</text>' if len(t['seal']) > 1 else ''}</svg>'''
    F = "font-family:'Baloo 2';font-weight:800;line-height:1;white-space:nowrap"
    return f'''<div style="width:1280px;height:720px;position:relative;overflow:hidden;background:#fff;{F}">
<div style="position:absolute;left:22px;top:0;height:182px;width:310px;display:flex;align-items:center;gap:12px">{who}</div>
<div style="position:absolute;left:336px;top:0;width:716px;height:182px;display:flex;align-items:center;justify-content:center"><span class="fit" data-w="700" style="font-size:172px;padding-top:26px;color:#2F55E8;-webkit-text-stroke:3px #C81E1E;paint-order:stroke fill;text-shadow:3px 3px 0 #1b2f91,5px 5px 0 #1b2f91,8px 9px 6px rgba(0,0,0,.3)">{e(t['top'])}</span></div>
<div style="position:absolute;right:14px;top:4px">{seal}</div>
<div style="position:absolute;left:0;top:182px;width:1280px;height:408px;background:linear-gradient(#4A74F2,#3558DE);display:flex;flex-direction:column;align-items:center;justify-content:center">
<span class="fit" data-w="1210" style="font-size:176px;height:196px;padding-top:28px;display:inline-flex;gap:34px">{line}</span>
<span class="fit" data-w="1210" style="font-size:146px;height:176px;padding-top:30px;{sh('#1CFF2E', '#0a6b12')}">{e(t['green'])}</span></div>
<div style="position:absolute;left:0;top:602px;width:1280px;height:118px;background:#FFE11A;display:flex;align-items:center;justify-content:center"><span class="fit" data-w="1010" style="font-size:106px;padding-top:20px;color:#E00B0B;text-shadow:2px 2px 0 #7d0000">{e(t['strip'])}</span></div></div>'''
THUMB_FIT = "()=>document.querySelectorAll('.fit').forEach(x=>{let s=parseFloat(getComputedStyle(x).fontSize);while(x.getBoundingClientRect().width>+x.dataset.w&&s>40)x.style.fontSize=(s-=2)+'px'})"

async def draw():
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        ch = shutil.which('google-chrome') or shutil.which('chromium')
        b = await p.chromium.launch(args=['--no-sandbox'], **({'executable_path': ch} if ch else {}))
        pg = await b.new_page(viewport={'width': 1920, 'height': 1080}); bad = []
        async def load(h, extra=''):
            f = os.path.join(TMP, 'p.html'); open(f, 'w', encoding='utf-8').write(f'<meta charset="utf-8"><style>{CSS}{extra}</style>{h}')
            await pg.goto('file://' + f); await pg.evaluate('document.fonts.ready')
        if not THUMB:
            for a, s in enumerate(V['slides']):
                await load(slide(s))
                for i in range(len(s['say'])):
                    bad += [f'slide {a + 1}: {x}' for x in await pg.evaluate(JS, i)]
                    await pg.screenshot(path=f'{TMP}/s{a}_{i}.png')
            # The strip holds the text enough times to cover the screen plus one repeat.
            one = ''.join(f'<span style="padding:0 36px">{e(x)}</span>●' for x in B['ticker'])
            await load(f'<div class="tick"><span id="u" style="display:inline-block">{one}</span></div>')
            u = round(await pg.evaluate("document.getElementById('u').getBoundingClientRect().width"))
            await pg.set_viewport_size({'width': u, 'height': 64}); await pg.screenshot(path=f'{TMP}/tick.png')
        t = V['thumbnail']; ph = photo(); await pg.set_viewport_size({'width': 1280, 'height': 720})
        await load(thumb(t, B.get('mark', 'IQ'), B['name'], ph)); await pg.evaluate(THUMB_FIT)
        await pg.screenshot(path=f'{OUT}/thumbnail.png'); await b.close()
    if bad: raise SystemExit('Text does not fit, shorten it:\n' + '\n'.join(dict.fromkeys(bad)))

# ---------- lively voice: Gemini TTS (free). If it is not available, the built-in voice below speaks the whole video ----------
DIRECT = """Read the Hindi transcript aloud as a warm, lively young Indian teacher who is explaining it to one student on YouTube. Never flat, never robotic, no shouting.
Change the pace and the energy with the meaning: start bright and quick; ask every question a little slowly, with curiosity; go fairly fast through easy explanation; slow down and put stress on key terms, names, numbers and definitions; sound excited when something came again and again in the papers; sound caring in the exam tip; end with a friendly smile. The overall pace is brisk.
Say English words the Indian way. Make a clear pause at every blank line. Read only the text below the line TRANSCRIPT, nothing else.

TRANSCRIPT
"""
GEM = 'https://generativelanguage.googleapis.com/v1beta/'
def cuts(w, sr, texts):
    """Splits one recording into the given paragraphs: real pauses, chosen so that each part is as long as its text suggests."""
    h = sr // 100; e = np.sqrt(np.convolve((w[:len(w) // h * h].reshape(-1, h) ** 2).mean(1), np.ones(3) / 3, 'same')); q = e < max(.004, e.max() * .02)
    on = np.where(~q)[0]; s0, s1 = on[0], on[-1] + 1; runs, i = [], s0
    while i < s1:
        if q[i]:
            j = i
            while j < s1 and q[j]: j += 1
            if j - i >= 10: runs.append((i, j))
            i = j
        else: i += 1
    n = len(texts); L = np.array([len(t) + 4 for t in texts], float); E = L / L.sum() * (s1 - s0)
    if len(runs) < n - 1: raise RuntimeError('too few pauses')
    P = [(s0, s0)] + runs + [(s1, s1)]; m = len(P); best = np.full((n + 1, m), 1e9); back = np.zeros((n + 1, m), int); best[0, 0] = 0
    for k in range(1, n + 1):
        for j in range(k, m):
            if (k == n) != (j == m - 1): continue
            d = P[j][0] - np.array([P[i][1] for i in range(j)]); c = best[k - 1, :j] + ((d - E[k - 1]) / (.3 * E[k - 1] + 40)) ** 2 - .04 * min(P[j][1] - P[j][0], 90)
            back[k, j] = int(np.argmin(c)); best[k, j] = c.min()
    out, j = [], m - 1
    for k in range(n, 0, -1): i = back[k, j]; out.append((P[i][1], P[j][0], P[j][1])); j = i
    parts = []
    for a, b, c in reversed(out):
        x = w[max(0, a - 4) * h:min(max(b + 10, min(c, b + 28)) * h, len(w))].copy(); f = min(len(x) // 2, sr // 100); x[:f] *= np.linspace(0, 1, f); x[-f:] *= np.linspace(1, 0, f); parts.append(x)
    return parts
def lively():
    import base64, difflib, io, requests, time
    key = os.environ.get('GEMINI_API_KEY')
    if not key or V.get('lively') is False: return False
    H = {'x-goog-api-key': key}; items = [(a, i, t) for a, s in enumerate(V['slides']) for i, t in enumerate(s['say'])]
    try: names = [x['name'].split('/')[-1] for x in requests.get(GEM + 'models', params={'pageSize': 200}, headers=H, timeout=60).json().get('models', [])]
    except Exception as x: print('lively voice not used:', type(x).__name__, flush=True); return False
    tts = sorted([n for n in names if 'tts' in n], key=lambda n: ('pro' in n, 'lite' in n, '2.5' not in n, n)); ears = sorted([n for n in names if re.fullmatch(r'gemini-[3-9][\d.]*-flash(-lite)?', n)], reverse=True)[:5]
    total = sum(len(t) for *_, t in items); size = total / max(1, round(total / 1500)) + 120; chunks = [[]]
    for x in items:
        if chunks[-1] and x[1] == 0 and sum(len(t) for *_, t in chunks[-1]) + sum(len(t) for t in V['slides'][x[0]]['say']) > size: chunks.append([])
        chunks[-1].append(x)
    plain = lambda t: re.sub(r'[^\u0900-\u097F]', '', t).replace('\u093c', '').replace('ँ', 'ं')
    def record(texts):
        for turn in range(2):
            for m in tts[:5]:
                try:
                    r = requests.post(f'{GEM}models/{m}:generateContent', headers=H, timeout=300, json={'contents': [{'parts': [{'text': DIRECT + '\n\n'.join(texts)}]}],
                        'generationConfig': {'responseModalities': ['AUDIO'], 'speechConfig': {'voiceConfig': {'prebuiltVoiceConfig': {'voiceName': os.environ.get('GEMINI_VOICE', 'Puck')}}}}})
                    if not r.ok: print('voice', m, r.status_code, ', '.join(sorted(set(re.findall(r'"quotaId": *"([^"]+)"', r.text)))), flush=True); continue
                    d = base64.b64decode(next(p['inlineData']['data'] for p in r.json()['candidates'][0]['content']['parts'] if 'inlineData' in p))
                    w, sr = sf.read(io.BytesIO(d), dtype='float32') if d[:4] == b'RIFF' else (np.frombuffer(d[:len(d) // 2 * 2], '<i2').astype(np.float32) / 32768, 24000)
                    pace = sum(len(t.split()) for t in texts) / (len(w) / sr); print(f'voice {m}: {len(w) / sr:.0f}s, {pace:.2f} words a second', flush=True)
                    if sr != 24000 or not 1.5 < pace < 4.2: continue
                    # A second model writes down what it hears: catches skipped lines and stage directions read aloud.
                    sf.write(f'{TMP}/ear.wav', w, sr); subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', f'{TMP}/ear.wav', '-b:a', '48k', f'{TMP}/ear.mp3'], check=True); ok = None
                    for n in ears:
                        q = requests.post(f'{GEM}models/{n}:generateContent', headers=H, timeout=180, json={'contents': [{'parts': [{'inline_data': {'mime_type': 'audio/mp3', 'data': base64.b64encode(open(f'{TMP}/ear.mp3', 'rb').read()).decode()}}, {'text': 'Write down exactly what is said, word for word, in Devanagari script only, also the English words. No other text.'}]}], 'generationConfig': {'temperature': 0}})
                        if not q.ok: continue
                        heard = ''.join(p.get('text', '') for p in q.json()['candidates'][0].get('content', {}).get('parts', []) if not p.get('thought'))
                        ok = difflib.SequenceMatcher(None, plain(' '.join(texts)), plain(heard), autojunk=False).ratio(); print(f'voice check: {ok:.2f} of the text heard', flush=True); break
                    if ok is None or ok > .72: return cuts(w, sr, texts), sr
                except Exception as x: print('voice', m, type(x).__name__, str(x)[:120], flush=True)
            time.sleep(35)
        raise RuntimeError('no recording')
    done = []
    try:
        for c in chunks:
            texts = [t for *_, t in c]; f = f"{TMP}/{hashlib.sha1((DIRECT + '|'.join(texts)).encode()).hexdigest()}.npz"
            if os.path.exists(f): z = np.load(f); p = [z[f'arr_{i}'] for i in range(len(texts))]
            else: p, _ = record(texts); np.savez(f, *p)
            done += list(zip(c, p))
    except Exception as x: print('lively voice not used:', x, flush=True); return False
    for (a, i, _), w in done: sf.write(f'{TMP}/s{a}_{i}.wav', w, 24000)
    return True

def speak():
    if lively(): return
    K = None
    for a, s in enumerate(V['slides']):
        for i, t in enumerate(s['say']):
            if re.search(r'[0-9A-Za-z]', t): raise SystemExit(f'Slide {a + 1}: write numbers and English words in Devanagari in "say": {t}')
            c = f"{TMP}/{hashlib.sha1(f'{t}|{SPEED}|{VOICE}|{FIX}|v4'.encode()).hexdigest()}.wav"
            if not os.path.exists(c):
                if K is None:
                    from kokoro_onnx import Kokoro
                    K = Kokoro(f'{W}/kokoro-v1.0.onnx', f'{W}/voices-v1.0.bin')
                # Whole groups of sentences are spoken in one breath (the model takes about 500 sounds), so the voice flows.
                g = ['']
                for q in re.findall(r'[^।?!]+[।?!]?', t):
                    if not q.strip(): continue
                    p = K.tokenizer.phonemize(q.strip(), 'hi').strip()
                    for x, y in FIX.items(): p = p.replace(x, y)
                    if g[-1] and len(g[-1]) + len(p) > 380: g.append('')
                    g[-1] = (g[-1] + ' ' + p).strip()
                o = []
                for p in g:
                    w, sr = K.create(p, voice=VOICE, speed=SPEED, is_phonemes=True, trim=False)
                    k = np.where(np.abs(w) > .002)[0]; w = w[max(0, k[0] - int(sr * .08)):k[-1] + int(sr * .08)].copy() if len(k) else w
                    f = min(len(w) // 2, int(sr * .01)); w[:f] *= np.linspace(0, 1, f); w[-f:] *= np.linspace(1, 0, f)
                    o += [w, np.zeros(int(sr * .1), np.float32)]
                sf.write(c, np.concatenate(o), sr)
            shutil.copy(c, f'{TMP}/s{a}_{i}.wav')

def render():
    tick = cv2.imread(f'{TMP}/tick.png'); u = tick.shape[1]; tick = np.hstack([tick] * (1920 // u + 2))
    A, parts, chap, prev, g = [], [], [], None, 0
    for a, s in enumerate(V['slides']):
        chap.append(f"{g // FPS // 60}:{g // FPS % 60:02d} {s.get('chapter') or s.get('heading') or 'Intro'}"); f = f'{TMP}/part{a}.mp4'; n = len(s['say'])
        p = subprocess.Popen(['ffmpeg', '-y', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', '1920x1080', '-r', str(FPS), '-i', '-', '-vf', 'scale=out_color_matrix=bt709', '-c:v', 'libx264', '-crf', '20', '-preset', 'veryfast', '-pix_fmt', 'yuv420p', '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', f + '.tmp.mp4'], stdin=subprocess.PIPE)
        for i in range(n):
            w, sr = sf.read(f'{TMP}/s{a}_{i}.wav', dtype='float32'); last = i == n - 1
            lead = .15 if i == 0 else .02; tail = .04 + (.14 if last else 0) + (1.2 if last and a == len(V['slides']) - 1 else 0)
            N = round((lead + len(w) / sr + tail) * FPS); buf = np.zeros(N * sr // FPS, np.float32); o = int(lead * sr); w = w[:len(buf) - o]; buf[o:o + len(w)] = w; A.append(buf)
            im = cv2.imread(f'{TMP}/s{a}_{i}.png')
            for x in range(N):
                if prev is not None and x < 9:
                    z = (x + 1) / 10; z = z * z * (3 - 2 * z); fr = cv2.addWeighted(prev, 1 - z, im, z, 0)
                else: fr = im.copy() if x in (0, 9) or prev is None and x == 0 else fr
                d = g * 4 % u; fr[1016:1080] = tick[:, d:d + 1920]; p.stdin.write(fr.tobytes()); g += 1
            prev = im
        p.stdin.close()
        if p.wait(): raise SystemExit('ffmpeg failed')
        os.replace(f + '.tmp.mp4', f); parts.append(f"file '{f}'")
    open(f'{TMP}/l.txt', 'w').write('\n'.join(parts)); sf.write(f'{TMP}/a.wav', np.concatenate(A), sr)
    o = f"{OUT}/{V['file']}.mp4"
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'concat', '-safe', '0', '-i', f'{TMP}/l.txt', '-i', f'{TMP}/a.wav', '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-af', 'loudnorm=I=-14:TP=-1.5:LRA=11', '-ar', '48000', '-c:a', 'aac', '-b:a', '192k', '-movflags', '+faststart', o], check=True)
    open(f'{OUT}/chapters.txt', 'w', encoding='utf-8').write('\n'.join(chap)); print(o, f'{g / FPS:.1f}s'); print('\n'.join(chap))

asyncio.run(draw())
if THUMB: sys.exit()
n = [cv2.resize(cv2.imread(f"{TMP}/s{a}_{len(s['say']) - 1}.png"), (960, 540), interpolation=cv2.INTER_AREA) for a, s in enumerate(V['slides'])]
n.append(cv2.resize(cv2.imread(f'{OUT}/thumbnail.png'), (960, 540)));  n += [np.zeros_like(n[0])] * (len(n) % 2)
cv2.imwrite(f'{OUT}/check.jpg', np.vstack([np.hstack(n[i:i + 2]) for i in range(0, len(n), 2)]))
if not STILLS: speak(); render()
