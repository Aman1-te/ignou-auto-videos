// Sheet me Extensions > Apps Script me ye poora code paste karein.
// Phir: Deploy > New deployment > Web app > Execute as: Me > Who has access: Anyone > Deploy.
// Uske baad upar "showUrl" chunkar Run dabayein. Log me jo URL aaye, wahi GitHub secret SHEET_URL hai.
const SHEET_ID = '1hPTyOTWwlRX6TeSSkFtlUWkBiwcFScxcVO3sYhxaLVo';
const ALLOWED = { Sheet1: [5, 6, 8], Topics: [3, 4, 5], Log: [6, 7] };   // sirf ye columns badal sakte hain

function key_() {
  const p = PropertiesService.getScriptProperties();
  if (!p.getProperty('KEY')) p.setProperty('KEY', Utilities.getUuid() + Utilities.getUuid());
  return p.getProperty('KEY');
}
function showUrl() { Logger.log(ScriptApp.getService().getUrl() + '?key=' + key_()); }
function json_(o) { return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON); }
function book_() { return SpreadsheetApp.openById(SHEET_ID); }

function doGet(e) {
  if (e.parameter.key !== key_()) return json_({ error: 'wrong key' });
  const out = {};
  ['Sheet1', 'Topics', 'Log'].forEach(n => { out[n] = book_().getSheetByName(n).getDataRange().getDisplayValues(); });
  return json_(out);
}
function doPost(e) {
  if (e.parameter.key !== key_()) return json_({ error: 'wrong key' });
  const lock = LockService.getScriptLock(); lock.waitLock(20000);
  try {
    const d = JSON.parse(e.postData.contents), b = book_();
    (d.cells || []).forEach(([s, r, c, v]) => {
      if (ALLOWED[s] && ALLOWED[s].includes(c) && r > 1) b.getSheetByName(s).getRange(r, c).setNumberFormat('@').setValue(String(v));
    });
    (d.log || []).forEach(row => {
      const s = b.getSheetByName('Log'), r = s.getLastRow() + 1;
      s.getRange(r, 1, 1, 7).setNumberFormat('@').setValues([row.slice(0, 7).map(String)]);
    });
    return json_({ ok: true });
  } finally { lock.releaseLock(); }
}
