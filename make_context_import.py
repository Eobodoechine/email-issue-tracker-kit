"""Builds out/import_context.js: paste/run on your SharePoint site to load the filled-in templates
(templates/clients_template.csv, templates/agent_context_template.csv) into the Clients and Agent Context lists.

Code decides, row by row (same rules as rules.py):
  * a Clients row is skipped when Company is blank or starts with '#'; rejected (with the reason) when it has no valid
    domain or a Priority that is not blank/Low/Medium/High/Urgent;
  * a Clients row is also rejected when its Domains text is over 255 characters (the column limit), when its Company
    already appeared earlier in the file, or when one of its domains is already claimed by an earlier row
    (the flow takes the first match, so a shared domain would silently go to one client);
  * an Agent Context row is skipped when Text is blank or still starts with 'TODO'; rejected when Section is blank,
    repeats an earlier Section, or SortOrder is not a whole number of 0 or more (blank means 0);
  * warnings (not errors): more active rows than the flow reads, or active context text longer than the
    character cap (the flow keeps only the first part, in SortOrder);
  * rows are upserted by Title (Company / Section), so running it twice changes nothing.
window.importContext({dryRun: true}) reports what it would do without writing.
Run: python3 make_context_import.py   (tests: node tests/test_import_context.js)"""
import json, os

ROOT = os.path.dirname(os.path.abspath(__file__))
VOCAB = json.load(open(os.path.join(ROOT, "vocab.json")))
RULES = {"priorities": VOCAB["priorities"], "category_max": VOCAB["clients"]["category_max_chars"],
         "clients_max_rows": VOCAB["clients"]["max_rows"], "context_max": VOCAB["context"]["max_chars"],
         "context_max_rows": VOCAB["context"]["max_rows"], "text_max": 255}

JS = r"""(() => {
const RULES = __RULES__;
// RFC 4180 CSV: quotes, doubled quotes, commas and line breaks inside quotes, CRLF, a UTF-8 BOM.
const parseCSV = text => {
  const t = text.replace(/^\uFEFF/, ''); const rows = []; let row = [], cell = '', q = false;
  for (let i = 0; i < t.length; i++) {
    const c = t[i];
    if (q) { if (c === '"') { if (t[i + 1] === '"') { cell += '"'; i++; } else q = false; } else cell += c; continue; }
    if (c === '"') q = true; else if (c === ',') { row.push(cell); cell = ''; }
    else if (c === '\n' || c === '\r') { if (c === '\r' && t[i + 1] === '\n') i++; row.push(cell); rows.push(row); row = []; cell = ''; }
    else cell += c; }
  if (cell !== '' || row.length) { row.push(cell); rows.push(row); }
  const head = (rows.shift() || []).map(h => h.trim().toLowerCase());
  return rows.map((r, i) => [r, i + 2]).filter(([r]) => r.some(x => x.trim() !== ''))
    .map(([r, n]) => Object.assign(Object.fromEntries(head.map((h, i) => [h, (r[i] || '').trim()])), {__row: n}));
};
const yes = v => !/^(no|false|0|n)$/i.test((v || '').trim());
const domains = v => (v || '').toLowerCase().replace(/ /g, '').replace(/,/g, ';').replace(/@/g, '').split(';').filter(Boolean);
const DOMAIN_RE = /^[a-z0-9-]+(\.[a-z0-9-]+)+$/;
const canonPri = p => { const x = (p || '').trim().toLowerCase(); return RULES.priorities.find(v => v.toLowerCase() === x); };
const checkClient = (r, seen) => {
  const s = seen || {titles: {}, domains: {}};
  const company = (r.company || '').trim();
  if (!company || company.startsWith('#')) return {skip: 'blank or example row'};
  const ds = domains(r.domains); const badD = ds.filter(d => !DOMAIN_RE.test(d));
  if (!ds.length) return {reject: 'no domain'};
  if (badD.length) return {reject: 'not a domain: ' + badD.join(', ')};
  if (ds.join('; ').length > RULES.text_max) return {reject: 'Domains is over ' + RULES.text_max + ' characters; split the client into two rows'};
  if ((r.priority || '').trim() && !canonPri(r.priority)) return {reject: 'priority must be blank or ' + RULES.priorities.join('/')};
  const title = company.slice(0, RULES.text_max);
  if (s.titles[title.toLowerCase()]) return {reject: 'Company repeats row ' + s.titles[title.toLowerCase()]};
  const taken = ds.filter(d => s.domains[d]);
  if (taken.length) return {reject: 'domain already used by row ' + s.domains[taken[0]] + ': ' + taken.join(', ')};
  return {item: {Title: title, Domains: ds.join('; '), Priority: canonPri(r.priority) || '',
                 Category: (r.category || '').trim().slice(0, RULES.category_max), Owner: (r.owner || '').slice(0, 255),
                 Notes: r.notes || '', Active: yes(r.active)}};
};
const checkContext = (r, seen) => {
  const s = seen || {titles: {}};
  const text = (r.text || '').trim();
  if (!text || /^todo/i.test(text)) return {skip: 'not filled in (blank or TODO)'};
  if (!(r.section || '').trim()) return {reject: 'no Section'};
  const title = r.section.trim().slice(0, RULES.text_max);
  if (s.titles[title.toLowerCase()]) return {reject: 'Section repeats row ' + s.titles[title.toLowerCase()]};
  const so = (r.sortorder || '').trim();
  if (so && !/^\d+$/.test(so)) return {reject: 'SortOrder must be a whole number of 0 or more'};
  return {item: {Title: title, Body: text, SortOrder: so ? parseInt(so, 10) : 0, Active: yes(r.active)}};
};
// Same text the flow builds (rules.context_text): active rows in SortOrder, "## Title\nBody", joined by a blank line.
const contextLength = items => items.filter(i => i.Active).sort((a, b) => a.SortOrder - b.SortOrder)
  .map(i => '## ' + i.Title + '\n' + i.Body).join('\n\n').length;
const H = {'Accept': 'application/json;odata=nometadata', 'Content-Type': 'application/json;odata=nometadata'};
let digest = null;
const dig = async () => digest || (digest = (await (await fetch('/_api/contextinfo', {method: 'POST', headers: {Accept: H.Accept}})).json()).FormDigestValue);
const req = async (method, url, body, extra) => {
  const r = await fetch(url, {method, headers: {...H, 'X-RequestDigest': await dig(), ...(extra || {})}, body: body ? JSON.stringify(body) : undefined});
  const t = await r.text(); if (!r.ok) throw new Error(method + ' ' + r.status + ' ' + t.slice(0, 200)); return t ? JSON.parse(t) : null; };
const items = list => `/_api/web/lists/getbytitle('${list}')/items`;
const upsert = async (list, item, dryRun) => {
  const found = (await req('GET', items(list) + `?$select=ID&$top=1&$filter=${encodeURIComponent(`Title eq '${item.Title.replace(/'/g, "''")}'`)}`)).value[0];
  if (dryRun) return found ? 'would update' : 'would create';
  if (found) { await req('POST', items(list) + `(${found.ID})`, item, {'X-HTTP-Method': 'MERGE', 'IF-MATCH': '*'}); return 'updated'; }
  await req('POST', items(list), item); return 'created'; };
for (const id of ['clientsCsv', 'contextCsv'])
  if (typeof document !== 'undefined' && !document.getElementById(id)) {
    const i = document.createElement('input'); i.type = 'file'; i.id = id; i.setAttribute('aria-label', id); document.body.prepend(i); }
const readInput = async id => { const f = typeof document !== 'undefined' && document.getElementById(id).files[0]; return f ? await f.text() : null; };
const run = async (opts) => {
  const o = opts || {}; const out = [];
  for (const [list, id, check, text, maxRows] of [['Clients', 'clientsCsv', checkClient, o.clientsText, RULES.clients_max_rows],
                                                  ['Agent Context', 'contextCsv', checkContext, o.contextText, RULES.context_max_rows]]) {
    const csv = text !== undefined ? text : await readInput(id);
    if (csv === null || csv === undefined) { out.push(`${list}: no file chosen, skipped`); continue; }
    const counts = {}; const lines = []; const seen = {titles: {}, domains: {}}; const kept = [];
    // Check every row first; write only if nothing is rejected, so a half-good file never half-loads.
    for (const r of parseCSV(csv)) {
      const v = check(r, seen);
      if (v.skip) { counts.skipped = (counts.skipped || 0) + 1; continue; }
      if (v.reject) { counts.rejected = (counts.rejected || 0) + 1; lines.push(`  row ${r.__row} rejected: ${v.reject}`); continue; }
      seen.titles[v.item.Title.toLowerCase()] = r.__row;
      if (v.item.Domains) for (const d of v.item.Domains.split('; ')) seen.domains[d] = r.__row;
      kept.push(v.item); }
    const active = kept.filter(i => i.Active).length;
    if (active > maxRows) lines.push(`  warning: ${active} active rows; the flow reads only ${maxRows}`);
    if (list === 'Agent Context' && contextLength(kept) > RULES.context_max)
      lines.push(`  warning: active text is ${contextLength(kept)} characters; the flow keeps only the first ${RULES.context_max}, in SortOrder`);
    if (counts.rejected) lines.push('  nothing written: fix the rejected rows and run again');
    else for (const item of kept) { const what = await upsert(list, item, o.dryRun); counts[what] = (counts[what] || 0) + 1; }
    out.push(`${list}: ` + JSON.stringify(counts) + (lines.length ? '\n' + lines.join('\n') : ''));
  }
  return out.join('\n');
};
const api = {parseCSV, checkClient, checkContext, contextLength, run, RULES};
if (typeof window !== 'undefined') { window.importContext = run; window.__importApi = api; }
if (typeof module !== 'undefined') module.exports = api;
return 'importer ready: choose your two CSV files in the file boxes at the top of the page, then run importContext({dryRun: true}) and then importContext()';
})()"""

os.makedirs(os.path.join(ROOT, "out"), exist_ok=True)
open(os.path.join(ROOT, "out", "import_context.js"), "w").write(JS.replace("__RULES__", json.dumps(RULES)))
print("ok: out/import_context.js")
