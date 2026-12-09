"""Builds out/verify.js v2: the ledger check, pasted into any page of the SharePoint site (cookie auth).
Pure code, no AI. Re-derives every invariant from the five lists and prints PASS|FAIL|WARN <id> <name> :: details.
Vocabulary comes from vocab.json at BUILD time. Controls plant one violation per FAIL-capable check id.
Env overrides (used by tests): VERIFY_CONFIG, VERIFY_OUT."""
import json
import os

cfg = json.load(open(os.environ.get("VERIFY_CONFIG", "config.json")))
vocab = json.load(open("vocab.json"))
out_path = os.environ.get("VERIFY_OUT", "out/verify.js")

# build-time sanity: the literals the checks logic relies on must exist in the shared vocabulary
for o in ("Created issue", "Updated issue", "Failed"):
    assert o in vocab["outcomes"]["final"], o
for o in ("InProgress", "Error"):
    assert o in vocab["outcomes"]["retryable"], o
for e in ("Opened", "Done", "Cancelled", "Reopened"):
    assert e in vocab["event_types"], e
assert "stuck_after_minutes" in vocab["limits"]

lists = {
    "issues": cfg["issue_list_id"],
    "log": cfg["email_log_list_id"],
    "tasks": cfg["tasks_list_id"],
    "events": cfg["task_events_list_id"],
    "proposals": cfg.get("ai_proposals_list_id"),  # None => proposal checks print SKIP
    "atts": cfg.get("attachments_list_id"),  # None => attachment checks print SKIP
}

JS = r"""await (async () => {
const L = __LISTS__;
const V = __VOCAB__;
const get = async (id) => { let url = `/_api/web/lists(guid'${id}')/items?$top=5000`, rows = [];
  while (url) { const r = await fetch(url, {headers: {Accept: 'application/json;odata=nometadata'}});
    if (!r.ok) throw new Error('read ' + id + ' ' + r.status); const j = await r.json();
    rows = rows.concat(j.value); url = j['odata.nextLink'] || null; } return rows; };
const [issues, log, tasks, events, proposals, atts] = await Promise.all([get(L.issues), get(L.log), get(L.tasks), get(L.events), L.proposals ? get(L.proposals) : Promise.resolve(null), L.atts ? get(L.atts) : Promise.resolve(null)]);
const pad = n => String(n).padStart(4, '0');
const dupes = arr => arr.filter((v, i) => v && arr.indexOf(v) !== i);
const FINAL = V.outcomes.final, RETRY = V.outcomes.retryable, VALID = FINAL.concat(RETRY);
const FINAL_ISSUE = FINAL.filter(o => /issue/i.test(o));
const STUCK_MS = V.limits.stuck_after_minutes * 60000;
const finalIssueRows = (log, key) => { const seen = {}; log.forEach(l => { if (l.IssueKey === key && FINAL_ISSUE.includes(l.Outcome)) seen[l.MessageId || ('row' + l.ID)] = 1; }); return Object.keys(seen).length; };
const derive = (events, t) => { const ev = events.filter(e => e.TaskKey === t.TaskKey).sort((a, b) => new Date(a.EventAt) - new Date(b.EventAt) || a.ID - b.ID);
  if (!ev.length) return 'NO EVENTS'; const last = ev[ev.length - 1].EventType; return last === 'Done' ? 'Done' : last === 'Cancelled' ? 'Cancelled' : 'Open'; };
const startedMs = r => { const t = Date.parse(r.StartedAt || r.Created || r.Modified || ''); return isNaN(t) ? null : t; };

// Every check: id, name, level ('fail' = FAIL-capable, 'warn' = WARN only), needsProposals, fn(d) -> problem strings
const CHECKS = [
 {id: 'LOG-01', name: 'log: one row per email (MessageId unique)', level: 'fail', fn: d => dupes(d.log.map(r => r.MessageId))},
 {id: 'LOG-02', name: 'log: outcome is a known value (final + retryable)', level: 'fail', fn: d => d.log.filter(r => !VALID.includes(r.Outcome)).map(r => r.ID + ':' + r.Outcome)},
 {id: 'LOG-03', name: 'log: final issue outcomes carry an IssueKey', level: 'fail', fn: d => d.log.filter(r => FINAL_ISSUE.includes(r.Outcome) && !r.IssueKey).map(r => 'log ' + r.ID)},
 {id: 'LOG-04', name: 'log: IssueKey points at a real issue', level: 'fail', fn: d => { const k = d.issues.map(r => r.IssueKey); return d.log.filter(r => r.IssueKey && !k.includes(r.IssueKey)).map(r => 'log ' + r.ID + '->' + r.IssueKey); }},
 {id: 'LOG-05', name: 'log: InProgress older than ' + V.limits.stuck_after_minutes + ' min (STUCK)', level: 'warn', fn: d => d.log.filter(r => r.Outcome === 'InProgress').filter(r => { const t = startedMs(r); return t === null || Date.now() - t > STUCK_MS; }).map(r => 'STUCK ' + r.MessageId)},
 {id: 'LOG-06', name: 'log: Error rows awaiting retry (RETRYABLE)', level: 'warn', fn: d => d.log.filter(r => r.Outcome === 'Error').map(r => 'RETRYABLE ' + r.MessageId)},
 {id: 'LOG-07', name: 'log: Failed rows (final failures)', level: 'warn', fn: d => d.log.filter(r => r.Outcome === 'Failed').map(r => 'Failed ' + r.MessageId)},
 {id: 'ISS-01', name: 'issues: key = ISS-ID', level: 'fail', fn: d => d.issues.filter(r => r.IssueKey !== 'ISS-' + pad(r.ID)).map(r => r.ID + ':' + r.IssueKey)},
 {id: 'ISS-02', name: 'issues: one issue per conversation', level: 'fail', fn: d => dupes(d.issues.map(r => r.ConversationId))},
 {id: 'ISS-03', name: 'issues: EmailCount = final issue outcomes (one per MessageId)', level: 'fail', fn: d => d.issues.filter(r => (r.EmailCount || 0) !== finalIssueRows(d.log, r.IssueKey)).map(r => r.IssueKey + ' says ' + r.EmailCount + ' log has ' + finalIssueRows(d.log, r.IssueKey))},
 {id: 'TSK-01', name: 'tasks: key = TSK-ID', level: 'fail', fn: d => d.tasks.filter(r => r.TaskKey !== 'TSK-' + pad(r.ID)).map(r => r.ID + ':' + r.TaskKey)},
 {id: 'TSK-02', name: 'tasks: belong to a real issue', level: 'fail', fn: d => { const k = d.issues.map(r => r.IssueKey); return d.tasks.filter(r => !k.includes(r.IssueKey)).map(r => r.TaskKey + '->' + r.IssueKey); }},
 {id: 'TSK-03', name: 'tasks: no duplicate text per issue', level: 'fail', fn: d => dupes(d.tasks.map(r => r.IssueKey + '|' + r.TextKey))},
 {id: 'TSK-04', name: 'tasks: exactly one Opened event', level: 'fail', fn: d => d.tasks.filter(t => d.events.filter(e => e.TaskKey === t.TaskKey && e.EventType === 'Opened').length !== 1).map(t => t.TaskKey)},
 {id: 'TSK-05', name: 'tasks: status = replay of events', level: 'fail', fn: d => d.tasks.filter(t => derive(d.events, t) !== t.TaskStatus).map(t => t.TaskKey + ' list ' + t.TaskStatus + ' events ' + derive(d.events, t))},
 {id: 'EVT-01', name: 'events: point at a real task', level: 'fail', fn: d => { const k = d.tasks.map(r => r.TaskKey); return d.events.filter(e => !k.includes(e.TaskKey)).map(e => 'event ' + e.ID + '->' + e.TaskKey); }},
 {id: 'EVT-02', name: 'events: cite an email in the log', level: 'fail', fn: d => { const m = d.log.map(r => r.MessageId); return d.events.filter(e => !m.includes(e.SourceMessageId)).map(e => 'event ' + e.ID); }},
 {id: 'TOT-01', name: 'totals: log TasksOpened = Opened events', level: 'fail', fn: d => { const s = d.log.reduce((a, r) => a + (r.TasksOpened || 0), 0), n = d.events.filter(e => e.EventType === 'Opened').length; return s === n ? [] : ['TasksOpened minus Opened events = ' + (s - n)]; }},
 {id: 'TOT-02', name: 'totals: log TasksClosed = Done events', level: 'fail', fn: d => { const s = d.log.reduce((a, r) => a + (r.TasksClosed || 0), 0), n = d.events.filter(e => e.EventType === 'Done').length; return s === n ? [] : ['TasksClosed minus Done events = ' + (s - n)]; }},
 {id: 'AIP-01', name: 'proposals: at most one per MessageId', level: 'fail', needsProposals: true, fn: d => dupes(d.proposals.map(r => r.MessageId))},
 {id: 'AIP-02', name: 'proposals: MessageId exists in Email Log', level: 'fail', needsProposals: true, fn: d => { const m = d.log.map(r => r.MessageId); return d.proposals.filter(r => !m.includes(r.MessageId)).map(r => 'proposal ' + r.ID + '->' + r.MessageId); }},
 {id: 'FU-01', name: 'follow-ups: no issue both owes and awaits a reply (one side always closes the other)', level: 'fail', fn: d => {
   const open = k => new Set(d.tasks.filter(t => t.TaskStatus === 'Open' || (t.TaskStatus && t.TaskStatus.Value === 'Open')).filter(t => (t.TextKey || '').endsWith('|' + k)).map(t => t.IssueKey));
   const r = open(V.followups.reply_key), w = open(V.followups.await_key); return [...r].filter(k => w.has(k)).map(k => k + ' owes and awaits'); }},
 {id: 'FU-02', name: 'follow-ups: key is <IssueKey>|follow up: reply|await of its own issue', level: 'fail', fn: d =>
   d.tasks.filter(t => /\|follow up: /.test(t.TextKey || '')).filter(t => ![V.followups.reply_key, V.followups.await_key].map(k => t.IssueKey + '|' + k).includes(t.TextKey)).map(t => t.TaskKey + ' ' + t.TextKey)},
 {id: 'ATT-01', name: 'attachments: MessageId exists in Email Log', level: 'fail', needsAtts: true, fn: d => { const m = new Set(d.log.map(r => r.MessageId)); return d.atts.filter(r => !m.has(r.MessageId)).map(r => 'attachment ' + r.ID + '->' + r.MessageId); }},
 {id: 'ATT-02', name: 'attachments: one row per email + position ("#n name")', level: 'fail', needsAtts: true, fn: d => dupes(d.atts.map(r => r.MessageId + '|' + r.Title)).concat(d.atts.filter(r => !/^#\d+ /.test(r.Title || '')).map(r => 'no position: attachment ' + r.ID))},
];
const runAll = d => CHECKS.map(c => {
  if (c.needsProposals && d.proposals === null) return {id: c.id, name: c.name, level: c.level, status: 'SKIP', problems: ['no ai_proposals_list_id in config']};
  if (c.needsAtts && d.atts === null) return {id: c.id, name: c.name, level: c.level, status: 'SKIP', problems: ['no attachments_list_id in config']};
  const problems = c.fn(d);
  return {id: c.id, name: c.name, level: c.level, problems, status: problems.length ? (c.level === 'warn' ? 'WARN' : 'FAIL') : 'PASS'};
});

// Controls: one planted violation per FAIL-capable check id, each on a deep copy. Must trip EXACTLY its own id (newly).
let seq = 900000; const nid = () => ++seq;
const nowIso = () => new Date().toISOString();
const addIssue = (d, o) => { const id = nid(); const r = Object.assign({ID: id, IssueKey: 'ISS-' + pad(id), ConversationId: 'CTL-C' + id, EmailCount: 0}, o || {}); d.issues.push(r); return r; };
const addLog = (d, o) => { const id = nid(); const r = Object.assign({ID: id, MessageId: 'CTL-M' + id, Outcome: 'Ignored', IssueKey: '', TasksOpened: 0, TasksClosed: 0, StartedAt: nowIso()}, o || {}); d.log.push(r); return r; };
const addTask = (d, o) => { o = o || {}; const iss = o.issueKey ? null : addIssue(d); const id = nid(); const lg = addLog(d, {TasksOpened: 1});
  const t = Object.assign({ID: id, TaskKey: 'TSK-' + pad(id), IssueKey: o.issueKey || iss.IssueKey, TextKey: 'ctl' + id, TaskStatus: 'Open'}, o.task || {}); d.tasks.push(t);
  d.events.push({ID: nid(), TaskKey: t.TaskKey, EventType: 'Opened', SourceMessageId: lg.MessageId, EventAt: new Date(Date.now() - 60000).toISOString()});
  return {t, lg}; };
const CONTROLS = {
 'LOG-01': d => { addLog(d, {MessageId: 'CTL-DUP'}); addLog(d, {MessageId: 'CTL-DUP'}); },
 'LOG-02': d => { addLog(d, {Outcome: 'Bogus'}); },
 'LOG-03': d => { addLog(d, {Outcome: FINAL_ISSUE[0], IssueKey: ''}); },
 'LOG-04': d => { addLog(d, {IssueKey: 'ISS-NOPE'}); },
 'ISS-01': d => { addIssue(d, {IssueKey: 'ISS-BAD'}); },
 'ISS-02': d => { addIssue(d, {ConversationId: 'CTL-SAME'}); addIssue(d, {ConversationId: 'CTL-SAME'}); },
 'ISS-03': d => { addIssue(d, {EmailCount: 5}); },
 'TSK-01': d => { addTask(d, {task: {TaskKey: 'TSK-BAD'}}); },
 'TSK-02': d => { addTask(d, {issueKey: 'ISS-NOPE'}); },
 'TSK-03': d => { const a = addTask(d); addTask(d, {issueKey: a.t.IssueKey, task: {TextKey: a.t.TextKey}}); },
 'TSK-04': d => { const x = addTask(d); d.events.push({ID: nid(), TaskKey: x.t.TaskKey, EventType: 'Opened', SourceMessageId: x.lg.MessageId, EventAt: nowIso()}); x.lg.TasksOpened = 2; },
 'TSK-05': d => { addTask(d, {task: {TaskStatus: 'Done'}}); },
 'EVT-01': d => { const lg = addLog(d, {TasksClosed: 1}); d.events.push({ID: nid(), TaskKey: 'TSK-NOPE', EventType: 'Done', SourceMessageId: lg.MessageId, EventAt: nowIso()}); },
 'EVT-02': d => { const x = addTask(d); d.events.push({ID: nid(), TaskKey: x.t.TaskKey, EventType: 'Reopened', SourceMessageId: 'CTL-MISSING', EventAt: nowIso()}); },
 'TOT-01': d => { addLog(d, {TasksOpened: 3}); },
 'TOT-02': d => { addLog(d, {TasksClosed: 3}); },
 'AIP-01': d => { const lg = addLog(d); d.proposals.push({ID: nid(), MessageId: lg.MessageId}, {ID: nid(), MessageId: lg.MessageId}); },
 'AIP-02': d => { d.proposals.push({ID: nid(), MessageId: 'CTL-NOLOG'}); },
 'FU-01': d => { const a = addTask(d, {task: {TextKey: 'X|' + V.followups.reply_key}}); a.t.TextKey = a.t.IssueKey + '|' + V.followups.reply_key;
   const b = addTask(d, {issueKey: a.t.IssueKey, task: {TextKey: a.t.IssueKey + '|' + V.followups.await_key}}); },
 'FU-02': d => { const a = addTask(d); a.t.TextKey = 'ISS-OTHER|' + V.followups.await_key; },
 'ATT-01': d => { d.atts.push({ID: nid(), MessageId: 'CTL-NOLOG', Title: '#1 ctl.pdf'}); },
 'ATT-02': d => { const lg = addLog(d); d.atts.push({ID: nid(), MessageId: lg.MessageId, Title: '#1 a.png'}, {ID: nid(), MessageId: lg.MessageId, Title: '#1 a.png'}); },
};
const data = {issues, log, tasks, events, proposals, atts};
const clone = d => JSON.parse(JSON.stringify(d));
const res = runAll(data);
const baseline = {}; res.forEach(r => { baseline[r.id] = r.problems; });
const ctlIds = CHECKS.filter(c => c.level === 'fail' && !(c.needsProposals && proposals === null) && !(c.needsAtts && atts === null)).map(c => c.id);
let caught = 0; const ctlLines = [];
ctlIds.forEach(id => {
  const d = clone(data); CONTROLS[id](d);
  const tripped = runAll(d).filter(r => r.status === 'FAIL' && r.problems.some(p => !baseline[r.id].includes(p))).map(r => r.id);
  if (tripped.length === 1 && tripped[0] === id) caught++;
  else ctlLines.push('FAIL CONTROL ' + id + (tripped.length === 0 ? ' tripped nothing' : tripped.includes(id) ? ' tripped extra ids: ' + tripped.filter(x => x !== id).join(',') : ' tripped wrong ids: ' + tripped.join(',')));
});
const checksRun = res.filter(r => r.status !== 'SKIP'), failed = res.filter(r => r.status === 'FAIL').length;
const ok = failed === 0 && caught === ctlIds.length;
const lines = res.map(r => r.status + ' ' + r.id + ' ' + r.name + (r.problems.length ? ' :: ' + r.problems.slice(0, 10).join('; ') + (r.problems.length > 10 ? ' (+' + (r.problems.length - 10) + ' more)' : '') : ''));
return `${ok ? 'PASS' : 'FAIL'}: ${checksRun.length - failed}/${checksRun.length} checks | controls ${caught}/${ctlIds.length} | issues ${issues.length}, log ${log.length}, tasks ${tasks.length}, events ${events.length}, proposals ${proposals === null ? 'n/a' : proposals.length}, attachments ${atts === null ? 'n/a' : atts.length}\n` + lines.join('\n') + `\ncontrols caught ${caught}/${ctlIds.length}` + (ctlLines.length ? '\n' + ctlLines.join('\n') : '');
})()"""

open(out_path, "w").write(JS.replace("__LISTS__", json.dumps(lists)).replace("__VOCAB__", json.dumps(vocab)))
print("ok: " + out_path)
