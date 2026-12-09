// Tests for out/import_context.js (built by make_context_import.py). Run: node tests/test_import_context.js
// A fake SharePoint (in memory) stands in for the REST API. Every rule is checked with exact expected values,
// the stored values are checked against rules.py (the same functions the flow was proved against), and planted
// mutations of the importer must each fail at least one check.
'use strict';
const fs = require('fs'), path = require('path'), cp = require('child_process');
const ROOT = path.join(__dirname, '..');
const SRC = fs.readFileSync(path.join(ROOT, 'out', 'import_context.js'), 'utf8');
const TPL_CLIENTS = fs.readFileSync(path.join(ROOT, 'templates', 'clients_template.csv'), 'utf8');
const TPL_CONTEXT = fs.readFileSync(path.join(ROOT, 'templates', 'agent_context_template.csv'), 'utf8');

const load = (src, fetch) => { const m = {exports: {}}; new Function('module', 'window', 'document', 'fetch', src)(m, undefined, undefined, fetch); return m.exports; };

// In-memory SharePoint: digest required on writes, Title filter is case-insensitive (as in SharePoint).
function fakeSP() {
  const lists = {'Clients': [], 'Agent Context': []}; let nextId = 1; const writes = [];
  const res = (o, status) => ({ok: (status || 200) < 300, status: status || 200, text: async () => (o === null ? '' : JSON.stringify(o)), json: async () => o});
  const fetch = async (url, init) => {
    if (url === '/_api/contextinfo') return res({FormDigestValue: 'digest-1'});
    if ((init.headers || {})['X-RequestDigest'] !== 'digest-1') return res({error: 'no digest'}, 403);
    const m = url.match(/getbytitle\('([^']+)'\)\/items(?:\((\d+)\))?(\?.*)?$/);
    const list = m && lists[m[1]]; if (!list) return res({error: 'no list'}, 404);
    if (init.method === 'GET') {
      const f = decodeURIComponent(m[3].split('$filter=')[1]).match(/^Title eq '(.*)'$/s);
      const t = f[1].replace(/''/g, "'").toLowerCase();
      return res({value: list.filter(i => i.Title.toLowerCase() === t).slice(0, 1).map(i => ({ID: i.ID}))});
    }
    const body = JSON.parse(init.body); writes.push(init.method + ' ' + m[1]);
    if (m[2]) {
      if (init.headers['X-HTTP-Method'] !== 'MERGE' || init.headers['IF-MATCH'] !== '*') return res({error: 'bad update'}, 400);
      Object.assign(list.find(i => i.ID === +m[2]), body); return res(null, 204);
    }
    list.push(Object.assign({ID: nextId++}, body)); return res({ID: nextId - 1}, 201);
  };
  return {lists, fetch, writes};
}

const py = (code, input) => JSON.parse(cp.execFileSync('python3', ['-c', 'import sys, json; sys.path.insert(0, ' + JSON.stringify(ROOT) + '); import rules\n' + code],
  {input: JSON.stringify(input), encoding: 'utf8'}));

// A filled-in client file with the hard CSV cases: BOM, CRLF, a quoted comma, doubled quotes, a line break inside a cell,
// mixed-case and '@' domains, lower-case priority, a long category, Active = no.
const CLIENTS_OK = '﻿Company,Domains,Priority,Category,Owner,Notes,Active\r\n' +
  '# example: Acme Freight,acme.example.com,High,Key client,,,yes\r\n' +
  'Acme Freight,"ACME.example.com , @acme-logistics.example.com",urgent,Key client,Ngozi,"Says ""ASAP"", means it",yes\r\n' +
  '"Bolt, Inc.",bolt.example.org,Low,Vendor,,"line one\nline two",no\r\n' +
  'Cedar,cedar.example.net,,' + 'C'.repeat(70) + ',,,\r\n' +
  ',,,,,,\r\n';
const CONTEXT_OK = 'Section,Text,SortOrder,Active\n' +
  'About me,"I run claims for the north region.\nI sign off as N.",10,yes\n' +
  'My work,TODO: fill me,20,yes\n' +
  'Reply style,"Short, direct.",5,\n' +
  'Old notes,Not used any more,30,no\n';

async function suite(src) {
  const fails = []; const eq = (name, got, want) => { const g = JSON.stringify(got), w = JSON.stringify(want); if (g !== w) fails.push(`${name}\n    got  ${g}\n    want ${w}`); };
  let sp, api;
  const fresh = () => { sp = fakeSP(); api = load(src, sp.fetch); };

  // 1. The templates as shipped load nothing: the example rows and the TODO rows are skipped.
  fresh();
  eq('templates as shipped', await api.run({clientsText: TPL_CLIENTS, contextText: TPL_CONTEXT}), 'Clients: {"skipped":2}\nAgent Context: {"skipped":10}');
  eq('templates write nothing', sp.writes, []);

  // 2. A filled-in client file: exact stored values.
  fresh();
  eq('clients created', await api.run({clientsText: CLIENTS_OK}), 'Clients: {"skipped":1,"created":3}\nAgent Context: no file chosen, skipped');
  eq('clients stored', sp.lists.Clients.map(({ID, ...x}) => x), [
    {Title: 'Acme Freight', Domains: 'acme.example.com; acme-logistics.example.com', Priority: 'Urgent', Category: 'Key client', Owner: 'Ngozi', Notes: 'Says "ASAP", means it', Active: true},
    {Title: 'Bolt, Inc.', Domains: 'bolt.example.org', Priority: 'Low', Category: 'Vendor', Owner: '', Notes: 'line one\nline two', Active: false},
    {Title: 'Cedar', Domains: 'cedar.example.net', Priority: '', Category: 'C'.repeat(api.RULES.category_max), Owner: '', Notes: '', Active: true}]);
  // 3. Running it again changes nothing (upsert by Title).
  eq('clients rerun', await api.run({clientsText: CLIENTS_OK}), 'Clients: {"skipped":1,"updated":3}\nAgent Context: no file chosen, skipped');
  eq('clients rerun keeps 3 rows', sp.lists.Clients.length, 3);
  // 4. The flow's rules (rules.py) read the stored rows as intended: each domain finds its own client, priority and category survive.
  eq('rules.py reads stored clients', py(`c = json.load(sys.stdin)
out = []
for frm in ["a@acme.example.com", "b@ACME-logistics.example.com", "c@bolt.example.org", "d@cedar.example.net", "e@sub.acme.example.com", "f@example.com"]:
    m = rules.client_for(frm, c)
    out.append(m and [m["Title"], rules.client_priority(m), rules.client_category(m)])
print(json.dumps(out))`, sp.lists.Clients), [['Acme Freight', 'Urgent', 'Key client'], ['Acme Freight', 'Urgent', 'Key client'], ['Bolt, Inc.', 'Low', 'Vendor'],
    ['Cedar', '', 'C'.repeat(api.RULES.category_max)], null, null]);

  // 5. Rejections: exact reasons and spreadsheet row numbers (the quoted line break in row 3 is still one row); nothing written.
  fresh();
  const bad = 'Company,Domains,Priority,Category,Owner,Notes,Active\n' +
    'Acme Freight,acme.example.com,High,,,,\n' +                       // row 2 ok
    'Notes Co,notes.example.com,,,,"two\nlines",\n' +                 // row 3 ok
    'Beta,beta,High,,,,\n' +                                           // row 4 not a domain
    'Gamma,,High,,,,\n' +                                              // row 5 no domain
    'Delta,delta.example.com,Critical,,,,\n' +                         // row 6 priority
    'ACME freight,other.example.com,,,,,\n' +                          // row 7 repeats row 2
    'Epsilon,"eps.example.com; Acme.Example.com",,,,,\n' +             // row 8 domain taken
    'Zeta,"' + Array.from({length: 30}, (_, i) => `z${i}.example.com`).join(';') + '",,,,,\n';  // row 9 too long
  eq('clients rejected', await api.run({clientsText: bad}), 'Clients: {"rejected":6}\n' +
    '  row 4 rejected: not a domain: beta\n  row 5 rejected: no domain\n  row 6 rejected: priority must be blank or Low/Medium/High/Urgent\n' +
    '  row 7 rejected: Company repeats row 2\n  row 8 rejected: domain already used by row 2: acme.example.com\n' +
    '  row 9 rejected: Domains is over 255 characters; split the client into two rows\n  nothing written: fix the rejected rows and run again\n' +
    'Agent Context: no file chosen, skipped');
  eq('rejects write nothing', sp.writes, []);

  // 6. Context: TODO skipped, exact stored values, and the text the flow will build.
  fresh();
  eq('context created', await api.run({contextText: CONTEXT_OK}), 'Clients: no file chosen, skipped\nAgent Context: {"skipped":1,"created":3}');
  eq('context stored', sp.lists['Agent Context'].map(({ID, ...x}) => x), [
    {Title: 'About me', Body: 'I run claims for the north region.\nI sign off as N.', SortOrder: 10, Active: true},
    {Title: 'Reply style', Body: 'Short, direct.', SortOrder: 5, Active: true},
    {Title: 'Old notes', Body: 'Not used any more', SortOrder: 30, Active: false}]);
  const flowRows = sp.lists['Agent Context'].filter(r => r.Active).sort((a, b) => a.SortOrder - b.SortOrder);
  eq('contextLength = rules.context_text length', api.contextLength(sp.lists['Agent Context']), py('print(json.dumps(len(rules.context_text(json.load(sys.stdin)))))', flowRows));
  const ctxBad = 'Section,Text,SortOrder,Active\nA,x,ten,\nB,y,-5,\n,z,1,\nC,w,1.5,\nD,v,,\nd,u,2,\n';
  eq('context rejected', await api.run({contextText: ctxBad}), 'Clients: no file chosen, skipped\nAgent Context: {"rejected":5}\n' +
    '  row 2 rejected: SortOrder must be a whole number of 0 or more\n  row 3 rejected: SortOrder must be a whole number of 0 or more\n' +
    '  row 4 rejected: no Section\n  row 5 rejected: SortOrder must be a whole number of 0 or more\n  row 7 rejected: Section repeats row 6\n' +
    '  nothing written: fix the rejected rows and run again');
  const long = 'Section,Text,SortOrder,Active\nA,"' + 'a'.repeat(2500) + '",1,\nB,"' + 'b'.repeat(2500) + '",2,\nC,"' + 'c'.repeat(9000) + '",3,no\n';
  fresh();
  eq('context over the cap warns', await api.run({contextText: long}), 'Clients: no file chosen, skipped\nAgent Context: {"created":3}\n' +
    '  warning: active text is 5012 characters; the flow keeps only the first 4000, in SortOrder');

  // 7. Dry run reports and writes nothing.
  fresh();
  eq('dry run', await api.run({clientsText: CLIENTS_OK, contextText: CONTEXT_OK, dryRun: true}),
    'Clients: {"skipped":1,"would create":3}\nAgent Context: {"skipped":1,"would create":3}');
  eq('dry run writes nothing', sp.writes, []);

  // 8. Domain parsing agrees with rules.client_domains on random messy input (300 cases), and stored text round-trips.
  let seed = 7; const rnd = n => { seed = (seed * 1103515245 + 12345) % 2147483648; return seed % n; };
  const parts = ['acme.com', 'ACME.co.uk', 'x-y.io', 'a.b.c.d', '@mail.org', ' spaced.net ', 'UP.Case.COM'];
  const seps = [';', ',', '; ', ' , ', ';;', ', ,'];
  const raws = Array.from({length: 300}, () => { const k = 1 + rnd(4); let s = ''; for (let i = 0; i < k; i++) s += (i ? seps[rnd(seps.length)] : '') + parts[rnd(parts.length)]; return s; });
  fresh();
  const jsDomains = raws.map((r, i) => api.checkClient({company: 'c' + i, domains: r}).item.Domains.split('; '));
  const pyDomains = py('print(json.dumps([[d for d in rules.client_domains(r) if d] for r in json.load(sys.stdin)]))', raws);
  const unique = a => a.filter((d, i) => a.indexOf(d) === i);
  eq('domains parity with rules.py (300 random)', jsDomains.map(unique), pyDomains.map(unique));
  eq('stored Domains round-trip', py('print(json.dumps([[d for d in rules.client_domains(s) if d] for s in json.load(sys.stdin)]))', jsDomains.map(d => d.join('; '))), jsDomains);
  return fails;
}

const MUTANTS = [
  ['example rows not skipped', "company.startsWith('#')", 'false'],
  ['doubled quotes broken', `cell += '"'; i++;`, 'i++;'],
  ['shared domain allowed', 'const taken = ds.filter(d => s.domains[d]);', 'const taken = [];'],
  ['writes despite rejects', 'if (counts.rejected) lines.push', 'if (false) lines.push'],
  ['TODO rows loaded', '/^todo/i.test(text)', 'false'],
  ['dry run writes', 'if (dryRun) return', 'if (false) return'],
  // (No "BOM kept" mutant: String.trim() also strips a BOM, so that change cannot alter any result; CLIENTS_OK starts with one.)
  ['row numbers off by one', '[r, i + 2]', '[r, i + 1]'],
  ['priority not canonical', "Priority: canonPri(r.priority) || ''", "Priority: (r.priority || '').trim()"],
  ['update creates a duplicate', 'if (found) {', 'if (false) {'],
  ['context cap not warned', 'contextLength(kept) > RULES.context_max', 'false'],
];

(async () => {
  const fails = await suite(SRC);
  let bad = fails.length; fails.forEach(f => console.log('FAIL ' + f));
  console.log(`${fails.length ? 'FAIL' : 'PASS'} importer checks`);
  for (const [name, from, to] of MUTANTS) {
    if (!SRC.includes(from)) { console.log(`FAIL mutant "${name}": text not found in the importer`); bad++; continue; }
    let caught;
    try { caught = (await suite(SRC.split(from).join(to))).length > 0; } catch (e) { caught = true; }
    console.log(`${caught ? 'PASS' : 'FAIL'} mutant caught: ${name}`); if (!caught) bad++;
  }
  console.log(bad ? `FAIL ${bad}` : `PASS all (${MUTANTS.length}/${MUTANTS.length} mutants caught)`);
  process.exit(bad ? 1 : 0);
})();
