"""Builds out/provision_wp1.js (paste on the SharePoint site, signed in as owner). Idempotent.
WP1 changes: Email Log claim/stamp columns, Outcome choices from vocab.json, the AI Proposals list, and
unique-value constraints (only switched on after checking the column has no duplicates)."""
import json
V = json.load(open("vocab.json"))
OUTCOMES = V["outcomes"]["final"] + V["outcomes"]["retryable"]
JS = r"""await (async () => {
  const site = window.location.origin + (window._spPageContextInfo ? _spPageContextInfo.webServerRelativeUrl : '');
  const web = site.replace(/\/$/, '') + '/_api/web';
  const V = { 'Accept': 'application/json;odata=verbose', 'Content-Type': 'application/json;odata=verbose' };
  const digest = (await (await fetch(site.replace(/\/$/, '') + '/_api/contextinfo', { method: 'POST', headers: { Accept: 'application/json;odata=verbose' } })).json()).d.GetContextWebInformation.FormDigestValue;
  async function sp(method, url, body, extra) {
    const r = await fetch(url, { method, headers: { ...V, 'X-RequestDigest': digest, ...(extra || {}) }, body: body ? JSON.stringify(body) : undefined });
    const t = await r.text(); if (!r.ok) throw new Error(method + ' ' + url.split('/_api/')[1] + ' -> ' + r.status + ': ' + t.slice(0, 200));
    return t ? JSON.parse(t) : null; }
  const log = [];
  async function ensureList(title, desc) {
    try { const r = await sp('GET', `${web}/lists/getbytitle('${title}')?$select=Id`); return r.d.Id; }
    catch (e) { if (!String(e).includes('404')) throw e;
      const r = await sp('POST', `${web}/lists`, { __metadata: { type: 'SP.List' }, BaseTemplate: 100, Title: title, Description: desc }); log.push('created list ' + title); return r.d.Id; } }
  async function ensureField(list, name, xml) {
    const ex = await sp('GET', `${web}/lists/getbytitle('${list}')/fields?$select=InternalName&$filter=InternalName eq '${name}'`);
    if (ex.d.results.length) return;
    await sp('POST', `${web}/lists/getbytitle('${list}')/fields/createfieldasxml`, { parameters: { __metadata: { type: 'SP.XmlSchemaFieldCreationInformation' }, SchemaXml: xml, Options: 8 } });
    log.push('created ' + list + '.' + name); }
  const text = (n, idx) => `<Field Type="Text" Name="${n}" StaticName="${n}" DisplayName="${n}" MaxLength="255"${idx ? ' Indexed="TRUE"' : ''}/>`;
  const num = n => `<Field Type="Number" Name="${n}" StaticName="${n}" DisplayName="${n}" Decimals="0" Min="0"/>`;
  const date = n => `<Field Type="DateTime" Name="${n}" StaticName="${n}" DisplayName="${n}" Format="DateTime"/>`;
  const note = n => `<Field Type="Note" Name="${n}" StaticName="${n}" DisplayName="${n}" NumLines="6" RichText="FALSE"/>`;
  // 1. Email Log: claim + version stamps
  for (const [n, x] of [['Attempts', num('Attempts')], ['RunId', text('RunId')], ['AiStatus', text('AiStatus')], ['PromptHash', text('PromptHash')],
                        ['TemplateVersion', text('TemplateVersion')], ['StartedAt', date('StartedAt')], ['FinishedAt', date('FinishedAt')]])
    await ensureField('Email Log', n, x);
  await sp('POST', `${web}/lists/getbytitle('Email Log')/fields/getbyinternalnameortitle('Outcome')`,
    { __metadata: { type: 'SP.FieldChoice' }, Choices: { __metadata: { type: 'Collection(Edm.String)' }, results: __OUTCOMES__ } },
    { 'X-HTTP-Method': 'MERGE', 'IF-MATCH': '*' });
  log.push('Email Log.Outcome choices = ' + __OUTCOMES__.join(', '));
  // 2. AI Proposals: the stored AI answer for each email
  const aipId = await ensureList('AI Proposals', 'One stored AI answer per email (MessageId unique). Re-runs reuse it instead of calling the AI again.');
  for (const [n, x] of [['MessageId', text('MessageId', true)], ['PromptHash', text('PromptHash')], ['RawJson', note('RawJson')],
                        ['AiStatus', text('AiStatus')], ['CreatedAt', date('CreatedAt')]])
    await ensureField('AI Proposals', n, x);
  // 2b. Issue Tracker.ThreadKey: code-built subject key for the thread fallback match (indexed)
  await ensureField('Issue Tracker', 'ThreadKey', text('ThreadKey', true));
  // 2c. Backfill support: where a row came from, and AI "looks done" suggestions that a person confirms
  const yesno = n => `<Field Type="Boolean" Name="${n}" StaticName="${n}" DisplayName="${n}"><Default>0</Default></Field>`;
  for (const l of ['Issue Tracker', 'Tasks', 'Email Log']) await ensureField(l, 'Origin', text('Origin', true));
  await ensureField('Tasks', 'SuggestedDone', yesno('SuggestedDone'));
  await ensureField('Tasks', 'DoneEvidence', note('DoneEvidence'));
  // 2d. Email Attachments: one row per attachment and how code handled it (text / ocr / convert / skip + reason)
  const attId = await ensureList('Email Attachments', 'One row per email attachment: how code read it (or why it did not).');
  for (const [n, x] of [['MessageId', text('MessageId', true)], ['FileName', text('FileName')], ['Handling', text('Handling')],
                        ['Chars', num('Chars')], ['Origin', text('Origin', true)]])
    await ensureField('Email Attachments', n, x);
  log.push('Email Attachments id ' + attId);
  // 2e. Tracker State: one row per job (the backfill keeps its Graph page link and counters here)
  const stId = await ensureList('Tracker State', 'Progress of long jobs such as the backfill (one row per job, Title = job name).');
  for (const [n, x] of [['Cursor', note('Cursor')], ['Status', text('Status')], ['Processed', num('Processed')], ['OpenLoops', num('OpenLoops')],
                        ['StartedAt', date('StartedAt')], ['LastRunAt', date('LastRunAt')], ['FinishedAt', date('FinishedAt')], ['Notes', note('Notes')]])
    await ensureField('Tracker State', n, x);
  log.push('Tracker State id ' + stId);
  // 2f. Clients: code matches the sender's domain (priority floor, category for new issues). Edit in SharePoint or import a CSV.
  const clId = await ensureList('Clients', 'Your clients: code matches the sender domain to set priority (a floor) and category. One row per client.');
  for (const [n, x] of [['Domains', text('Domains')], ['Priority', text('Priority')], ['Category', text('Category')], ['Owner', text('Owner')],
                        ['Notes', note('Notes')], ['Active', yesno('Active').replace('<Default>0</Default>', '<Default>1</Default>')]])
    await ensureField('Clients', n, x);
  log.push('Clients id ' + clId);
  // 2g. Agent Context: what the AI is told about you with every email (one row per section, in SortOrder).
  const cxId = await ensureList('Agent Context', 'What the AI is told about you with every email it reads. One row per section; only Active rows are used.');
  for (const [n, x] of [['Body', note('Body')], ['SortOrder', num('SortOrder')], ['Active', yesno('Active').replace('<Default>0</Default>', '<Default>1</Default>')]])
    await ensureField('Agent Context', n, x);
  log.push('Agent Context id ' + cxId);
  // 3. Unique values (the store refuses duplicates). Refuse to switch on if duplicates already exist.
  for (const [list, field] of [['Email Log', 'MessageId'], ['Tasks', 'TextKey'], ['Issue Tracker', 'ConversationId'], ['AI Proposals', 'MessageId']]) {
    const f = await sp('GET', `${web}/lists/getbytitle('${list}')/fields/getbyinternalnameortitle('${field}')?$select=Indexed,EnforceUniqueValues`);
    if (f.d.EnforceUniqueValues) { log.push(`unique already on: ${list}.${field}`); continue; }
    let url = `${web}/lists/getbytitle('${list}')/items?$select=${field}&$top=5000`, seen = {}, dupes = [];
    while (url) { const r = await sp('GET', url); for (const it of r.d.results) { const v = (it[field] || '').toLowerCase(); if (!v) continue; if (seen[v]) dupes.push(v); seen[v] = 1; } url = r.d.__next || null; }
    if (dupes.length) { log.push(`REFUSED unique on ${list}.${field}: ${dupes.length} duplicate value(s) exist`); continue; }
    if (!f.d.Indexed) await sp('POST', `${web}/lists/getbytitle('${list}')/fields/getbyinternalnameortitle('${field}')`, { __metadata: { type: 'SP.Field' }, Indexed: true }, { 'X-HTTP-Method': 'MERGE', 'IF-MATCH': '*' });
    await sp('POST', `${web}/lists/getbytitle('${list}')/fields/getbyinternalnameortitle('${field}')`, { __metadata: { type: 'SP.Field' }, EnforceUniqueValues: true }, { 'X-HTTP-Method': 'MERGE', 'IF-MATCH': '*' });
    const chk = await sp('GET', `${web}/lists/getbytitle('${list}')/fields/getbyinternalnameortitle('${field}')?$select=EnforceUniqueValues`);
    log.push(`unique ${chk.d.EnforceUniqueValues ? 'ON' : 'NOT SET'}: ${list}.${field}`);
  }
  return 'AI Proposals id ' + aipId + '\n' + log.join('\n');
})()"""
open("out/provision_wp1.js", "w").write(JS.replace("__OUTCOMES__", json.dumps(OUTCOMES)))
print("ok: out/provision_wp1.js", len(JS), "chars")
