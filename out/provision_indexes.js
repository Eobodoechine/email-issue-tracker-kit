await (async () => {
  const site = window.location.origin + (window._spPageContextInfo ? _spPageContextInfo.webServerRelativeUrl : '');
  const web = site.replace(/\/$/, '') + '/_api/web';
  const V = { 'Accept': 'application/json;odata=verbose', 'Content-Type': 'application/json;odata=verbose' };
  const digest = (await (await fetch(site.replace(/\/$/, '') + '/_api/contextinfo', { method: 'POST', headers: { Accept: 'application/json;odata=verbose' } })).json()).d.GetContextWebInformation.FormDigestValue;
  async function sp(method, url, body, extra) {
    const r = await fetch(url, { method, headers: { ...V, 'X-RequestDigest': digest, ...(extra || {}) }, body: body ? JSON.stringify(body) : undefined });
    const t = await r.text(); if (!r.ok) throw new Error(method + ' ' + url.split('/_api/')[1] + ' -> ' + r.status + ': ' + t.slice(0, 200));
    return t ? JSON.parse(t) : null; }
  const NEED = {"AI Proposals": ["MessageId"], "Agent Context": ["Active", "Title"], "Clients": ["Active"], "Email Attachments": ["MessageId"], "Email Log": ["ConversationId", "MessageId", "Outcome", "ReceivedAt"], "Issue Tracker": ["ConversationId", "IssueKey", "LastActivity", "RequesterEmail", "Status", "ThreadKey"], "Task Events": ["EventAt", "TaskKey"], "Tasks": ["IssueKey", "LastEventAt", "TaskKey", "TaskStatus", "TextKey"], "Tracker State": ["Title"]}, log = [];
  for (const [list, cols] of Object.entries(NEED)) for (const c of cols) {
    const u = `${web}/lists/getbytitle('${list}')/fields/getbyinternalnameortitle('${c}')`;
    const f = await sp('GET', u + '?$select=Indexed');
    if (f.d.Indexed) { log.push(`already indexed: ${list}.${c}`); continue; }
    await sp('POST', u, { __metadata: { type: 'SP.Field' }, Indexed: true }, { 'X-HTTP-Method': 'MERGE', 'IF-MATCH': '*' });
    const chk = await sp('GET', u + '?$select=Indexed');
    log.push(`${chk.d.Indexed ? 'INDEXED' : 'NOT SET'}: ${list}.${c}`); }
  return log.join('\n'); })()