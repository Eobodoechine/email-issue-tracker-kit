// Offline tests for out/verify.js v2. Run from anywhere: node tests/run_verify_tests.js
const fs = require('fs'), path = require('path'), os = require('os'), cp = require('child_process');
const ROOT = path.resolve(__dirname, '..'), FX = path.join(__dirname, 'verify_fixtures');
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
let failures = 0, passes = 0;
const assert = (cond, msg) => { if (cond) passes++; else { failures++; console.error('  FAIL: ' + msg); } };

const resolveTimes = v => typeof v === 'string' && v.startsWith('@now-')
  ? new Date(Date.now() - parseInt(v.slice(5)) * ({m: 60e3, h: 3600e3, d: 864e5}[v.slice(-1)])).toISOString()
  : Array.isArray(v) ? v.map(resolveTimes) : v && typeof v === 'object' ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, resolveTimes(x)])) : v;

// fetch stub: serves fixtures by list guid, 2 rows per page via odata.nextLink to exercise paging
const installFetch = (ids, data) => {
  const byGuid = {};
  Object.keys(ids).forEach(k => { if (ids[k]) byGuid[ids[k]] = data[k] || []; });
  globalThis.fetch = async (url) => {
    const m = /guid'([^']+)'\)\/items(?:\?(.*))?/.exec(url);
    if (!m || !byGuid[m[1]]) return {ok: false, status: 404, json: async () => ({})};
    const sk = /skip=(\d+)/.exec(m[2] || ''); const off = sk ? +sk[1] : 0; const rows = byGuid[m[1]];
    const body = {value: rows.slice(off, off + 2)};
    if (off + 2 < rows.length) body['odata.nextLink'] = `/_api/web/lists(guid'${m[1]}')/items?$top=5000&skip=${off + 2}`;
    return {ok: true, status: 200, json: async () => body};
  };
};
const evaluate = async (code) => String(await new AsyncFunction('return ' + code)());
const idsOf = code => JSON.parse(/const L = (\{.*?\});/.exec(code)[1]);

(async () => {
  // Build a test variant with a proposals list id (config.json may lack it)
  const cfg = JSON.parse(fs.readFileSync(path.join(ROOT, 'config.json'), 'utf8'));
  cfg.ai_proposals_list_id = '99999999-0000-4000-8000-000000000005';
  cfg.attachments_list_id = '99999999-0000-4000-8000-000000000006';
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'verify-'));
  fs.writeFileSync(path.join(tmp, 'config.json'), JSON.stringify(cfg));
  const outFull = path.join(tmp, 'verify_full.js');
  cp.execFileSync('python3', ['make_verify.py'], {cwd: ROOT, env: Object.assign({}, process.env, {VERIFY_CONFIG: path.join(tmp, 'config.json'), VERIFY_OUT: outFull})});
  const full = fs.readFileSync(outFull, 'utf8'), ids = idsOf(full);
  assert(!!ids.proposals, 'test build has proposals id');
  assert(!!ids.atts, 'test build has attachments id');
  const vocab = JSON.parse(fs.readFileSync(path.join(ROOT, 'vocab.json'), 'utf8'));
  vocab.outcomes.final.concat(vocab.outcomes.retryable).forEach(o => assert(full.includes(JSON.stringify(o)), 'vocab outcome embedded: ' + o));

  for (const f of fs.readdirSync(FX).filter(n => n.endsWith('.json')).sort()) {
    const fx = JSON.parse(fs.readFileSync(path.join(FX, f), 'utf8'));
    installFetch(ids, resolveTimes(fx.data));
    const out = await evaluate(full); const lines = out.split('\n'); const name = f.replace('.json', '');
    console.log(name + ': ' + lines[0]);
    const failIds = lines.filter(l => l.startsWith('FAIL ') && !l.startsWith('FAIL CONTROL')).map(l => l.split(' ')[1]).sort();
    const warnIds = lines.filter(l => l.startsWith('WARN ')).map(l => l.split(' ')[1]).sort();
    assert(lines[0].startsWith(fx.expect.status + ':'), name + ' first line status ' + fx.expect.status + ' got: ' + lines[0]);
    assert(JSON.stringify(failIds) === JSON.stringify(fx.expect.fail.slice().sort()), name + ' failing ids expected ' + fx.expect.fail + ' got ' + failIds);
    assert(JSON.stringify(warnIds) === JSON.stringify(fx.expect.warn.slice().sort()), name + ' warn ids expected ' + fx.expect.warn + ' got ' + warnIds);
    assert(/\| controls (\d+)\/\1 \|/.test(lines[0]), name + ' controls all caught: ' + lines[0]);
    assert(!lines.some(l => l.startsWith('FAIL CONTROL')), name + ' no control failures');
    if (name === 'clean') {
      assert(/^PASS: 25\/25 checks \| controls 22\/22 \| issues 3, log 8, tasks 3, events 4, proposals 3, attachments 3$/.test(lines[0]), 'clean header exact: ' + lines[0]);
      assert(lines.some(l => /^WARN LOG-06 .*m8/.test(l)), 'RETRYABLE lists m8');
      assert(!lines.some(l => l.startsWith('WARN LOG-05')), 'recent InProgress is not STUCK');
      assert(lines.includes('controls caught 22/22'), 'controls caught line');
    }
    if (name === 'warn_stuck_failed') {
      assert(lines.some(l => /^WARN LOG-05 .*STUCK m9/.test(l) && !/m7/.test(l)), 'STUCK lists m9 only');
      assert(lines.some(l => /^WARN LOG-07 .*m10/.test(l)), 'Failed listed');
    }
  }

  // Skip mode: no proposals or attachments list id => SKIP lines, controls 16/16
  const skipIds = Object.assign({}, ids, {proposals: null, atts: null});
  const outSkip = path.join(tmp, 'verify_skip.js'); delete cfg.ai_proposals_list_id; delete cfg.attachments_list_id;
  fs.writeFileSync(path.join(tmp, 'config_skip.json'), JSON.stringify(cfg));
  cp.execFileSync('python3', ['make_verify.py'], {cwd: ROOT, env: Object.assign({}, process.env, {VERIFY_CONFIG: path.join(tmp, 'config_skip.json'), VERIFY_OUT: outSkip})});
  const clean = JSON.parse(fs.readFileSync(path.join(FX, 'clean.json'), 'utf8'));
  installFetch(skipIds, resolveTimes(clean.data));
  const sk = (await evaluate(fs.readFileSync(outSkip, 'utf8'))).split('\n');
  console.log('skip-mode: ' + sk[0]);
  assert(/^PASS: 21\/21 checks \| controls 18\/18 \| .*proposals n\/a, attachments n\/a$/.test(sk[0]), 'skip header: ' + sk[0]);
  assert(sk.includes('SKIP AIP-01 proposals: at most one per MessageId :: no ai_proposals_list_id in config'), 'AIP-01 SKIP line');
  assert(sk.some(l => l.startsWith('SKIP AIP-02')), 'AIP-02 SKIP line');
  assert(sk.some(l => l.startsWith('SKIP ATT-01')) && sk.some(l => l.startsWith('SKIP ATT-02')), 'ATT SKIP lines');

  // The real out/verify.js must also run clean against whatever ids it embeds
  const real = fs.readFileSync(path.join(ROOT, 'out', 'verify.js'), 'utf8');
  installFetch(idsOf(real), resolveTimes(clean.data));
  const rl = (await evaluate(real)).split('\n');
  console.log('out/verify.js: ' + rl[0]);
  assert(rl[0].startsWith('PASS:'), 'out/verify.js passes clean fixture: ' + rl[0]);

  // A broken checker must not pass: a control that cannot be caught is reported (sanity via sabotaged build)
  const sab = full.replace("fn: d => dupes(d.log.map(r => r.MessageId))}", "fn: d => []}");
  installFetch(ids, resolveTimes(clean.data));
  const so = (await evaluate(sab)).split('\n');
  assert(so[0].startsWith('FAIL:') && so.some(l => l.startsWith('FAIL CONTROL LOG-01 tripped nothing')), 'sabotaged LOG-01 detected by control: ' + so[0]);

  console.log(`${passes} assertions passed, ${failures} failed`);
  process.exit(failures ? 1 : 0);
})().catch(e => { console.error(e); process.exit(1); });
