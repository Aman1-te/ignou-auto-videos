# IGNOU auto videos

Google Sheet se topic leta hai, IGNOU ke purane papers padhkar Hindi video banata hai aur
"IGNOU Important Questions" channel par subah 7 aur shaam 6 baje ke liye schedule karta hai.
Claude, Metricool ya kisi paid tool ki zarurat nahi. RTU wale repo se iska koi connection nahi hai.

## Setup (ek hi baar)

Kisi bhi key ya token ko chat, sheet ya code me mat likhna. Sirf GitHub Secrets me daalna.

### 1. Repo
GitHub par naya **public** repo banao: `ignou-auto-videos`. "uploading an existing file" par jaakar
is folder ke andar ki saari files aur `.github` folder drag karo, phir Commit.

### 2. Sheet ka connection -> `SHEET_URL`
1. Sheet kholo > Extensions > Apps Script. `sheet-script.gs` ka poora code paste karke Save.
2. Deploy > New deployment > Web app. Execute as: **Me**. Who has access: **Anyone**. Deploy > Authorize.
3. Upar function me `showUrl` chuno > Run. Neeche log me jo URL aaye (`?key=` ke saath), wahi `SHEET_URL` hai.

### 3. Gemini -> `GEMINI_API_KEY`
https://aistudio.google.com/apikey > Create API key > **naya project** chuno `ignou-videos` (RTU wala nahi, taaki uski limit alag rahe).
Billing on mat karna.

### 4. YouTube -> `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`
RTU ka project bilkul mat kholna. Yahan sab naya banega. Naya Gmail bhi chalega.
1. https://console.cloud.google.com/projectcreate > naya project `ignou-videos`. Aage ke steps me upar yahi project chuna ho.
2. https://console.cloud.google.com/apis/library/youtube.googleapis.com > Enable.
3. https://console.cloud.google.com/auth/overview > Get started: App name `IGNOU videos`, Audience **External**. Phir Audience > **Publish app** (In production). Testing me token 7 din me band ho jata hai.
   Clients > Create client > Web application, redirect URI `https://developers.google.com/oauthplayground`. ID aur Secret copy karo.
4. https://developers.google.com/oauthplayground > gear icon > "Use your own OAuth credentials" > ID aur Secret daalo.
5. Left me ye scope likho: `https://www.googleapis.com/auth/youtube` > Authorize APIs.
6. Login us Gmail se karo jisme IGNOU channel hai (naye Gmail se nahi). "Google hasn't verified this app" aaye to Advanced > Go to IGNOU videos. Channel puchhe to **IGNOU Important Questions** chuno.
7. "Exchange authorization code for tokens" > Refresh token copy karo.

### 5. Secrets
Naye repo me Settings > Secrets and variables > Actions > New repository secret. Upar ke paanch naam se paanch secrets banao.

### 6. Test
Actions > IGNOU videos > Run workflow > dry_run = 1, topic = `BEVAE 181`. Video neeche "test-video" me milegi, upload nahi hogi.
Sab theek ho to dry_run = 0 se ek asli video schedule karo. Uske baad sab apne aap chalega.

## Roz ka use
- Apna topic: sheet ke **Topics** tab me likho.
- Apni photo: `photo.jpg` naam se repo me daal do, cover aur thumbnail par lag jayegi.
- Roz 1 video: `.github/workflows/ignou-videos.yml` me `SLOTS: "18"` kar do.
- Band karna: Actions > IGNOU videos > ... > Disable workflow.
- Video publish hone se pehle YouTube Studio me dekh sakte ho. Galat ho to wahin delete kar do.

Voice: Kokoro (Apache 2.0). Fonts: Baloo 2, Mukta (OFL).
