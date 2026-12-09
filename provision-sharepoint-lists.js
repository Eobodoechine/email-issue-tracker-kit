/*
 * Email Issue Tracker — SharePoint provisioning script
 * ----------------------------------------------------
 * Creates (or tops up) two lists on the current SharePoint site:
 *   1. "Issue Tracker" – one row per issue, matched to email threads by ConversationId
 *   2. "Email Log"     – one row per processed email (the "accounted-for" ledger)
 *
 * How to run: open the target SharePoint site in a browser while signed in as a
 * site owner, open DevTools > Console, paste this whole file, press Enter.
 * Safe to run more than once: existing lists/fields are left alone.
 */
(async () => {
  const site = window.location.origin + (window._spPageContextInfo ? _spPageContextInfo.webServerRelativeUrl : '');
  const web = site.replace(/\/$/, '') + '/_api/web';
  const verbose = { 'Accept': 'application/json;odata=verbose', 'Content-Type': 'application/json;odata=verbose' };

  const digest = (await (await fetch(site.replace(/\/$/, '') + '/_api/contextinfo', {
    method: 'POST', headers: { Accept: 'application/json;odata=verbose' }, credentials: 'include'
  })).json()).d.GetContextWebInformation.FormDigestValue;

  async function sp(method, url, body) {
    const r = await fetch(url, { method, credentials: 'include',
      headers: { ...verbose, 'X-RequestDigest': digest }, body: body ? JSON.stringify(body) : undefined });
    const text = await r.text();
    if (!r.ok) throw new Error(`${method} ${url} -> ${r.status}: ${text.slice(0, 300)}`);
    return text ? JSON.parse(text) : null;
  }

  async function ensureList(title, description) {
    try {
      await sp('GET', `${web}/lists/getbytitle('${title}')?$select=Id`);
      return `exists: ${title}`;
    } catch (e) {
      if (!String(e).includes('404')) throw e;
      await sp('POST', `${web}/lists`, { __metadata: { type: 'SP.List' }, BaseTemplate: 100, Title: title, Description: description });
      return `created: ${title}`;
    }
  }

  async function ensureField(list, internalName, schemaXml) {
    const existing = await sp('GET', `${web}/lists/getbytitle('${list}')/fields?$select=InternalName&$filter=InternalName eq '${internalName}'`);
    if (existing.d.results.length) return `exists: ${list}.${internalName}`;
    await sp('POST', `${web}/lists/getbytitle('${list}')/fields/createfieldasxml`, {
      parameters: { __metadata: { type: 'SP.XmlSchemaFieldCreationInformation' }, SchemaXml: schemaXml, Options: 8 }
    });
    return `created: ${list}.${internalName}`;
  }

  const choice = (name, display, options, dflt) =>
    `<Field Type="Choice" Name="${name}" StaticName="${name}" DisplayName="${display}" Format="Dropdown" FillInChoice="FALSE">` +
    (dflt ? `<Default>${dflt}</Default>` : '') +
    `<CHOICES>${options.map(o => `<CHOICE>${o}</CHOICE>`).join('')}</CHOICES></Field>`;
  const text = (name, display, indexed) =>
    `<Field Type="Text" Name="${name}" StaticName="${name}" DisplayName="${display}" MaxLength="255"${indexed ? ' Indexed="TRUE"' : ''}/>`;
  const note = (name, display) =>
    `<Field Type="Note" Name="${name}" StaticName="${name}" DisplayName="${display}" NumLines="6" RichText="FALSE"/>`;
  const date = (name, display, indexed) =>
    `<Field Type="DateTime" Name="${name}" StaticName="${name}" DisplayName="${display}" Format="DateTime"${indexed ? ' Indexed="TRUE"' : ''}/>`;
  const num = (name, display) =>
    `<Field Type="Number" Name="${name}" StaticName="${name}" DisplayName="${display}" Decimals="0" Min="0"/>`;

  const log = [];
  log.push(await ensureList('Issue Tracker', 'One row per issue. Rows are matched to email threads by ConversationId (exact match, no AI).'));
  const issueFields = [
    ['IssueKey', text('IssueKey', 'Issue Key', true)],
    ['Status', choice('Status', 'Status', ['New', 'In Progress', 'Waiting on Customer', 'Waiting on Internal', 'Resolved', 'Closed'], 'New')],
    ['Priority', choice('Priority', 'Priority', ['Low', 'Medium', 'High', 'Urgent'], 'Medium')],
    ['Category', text('Category', 'Category')],
    ['IssueOwner', text('IssueOwner', 'Owner')],
    ['RequesterName', text('RequesterName', 'Requester Name')],
    ['RequesterEmail', text('RequesterEmail', 'Requester Email')],
    ['ConversationId', text('ConversationId', 'Conversation Id', true)],
    ['LastMessageId', text('LastMessageId', 'Last Message Id')],
    ['Summary', note('Summary', 'Summary')],
    ['LatestUpdate', note('LatestUpdate', 'Latest Update')],
    ['Resolution', note('Resolution', 'Resolution')],
    ['FirstReceived', date('FirstReceived', 'First Received')],
    ['LastActivity', date('LastActivity', 'Last Activity', true)],
    ['EmailCount', num('EmailCount', 'Email Count')],
    ['LastDraftAt', date('LastDraftAt', 'Last Draft At')]
  ];
  for (const [n, x] of issueFields) log.push(await ensureField('Issue Tracker', n, x));

  log.push(await ensureList('Email Log', 'Every processed email gets exactly one row. The daily check flags any inbox email with no row here.'));
  const logFields = [
    ['MessageId', text('MessageId', 'Message Id', true)],
    ['ConversationId', text('ConversationId', 'Conversation Id', true)],
    ['FromAddress', text('FromAddress', 'From')],
    ['ReceivedAt', date('ReceivedAt', 'Received At', true)],
    ['IssueKey', text('IssueKey', 'Issue Key')],
    ['Outcome', choice('Outcome', 'Outcome', ['Created issue', 'Updated issue', 'No action', 'Error'], null)],
    ['Notes', note('Notes', 'Notes')]
  ];
  for (const [n, x] of logFields) log.push(await ensureField('Email Log', n, x));
  // AI proposals are stored, never applied (code decides the real Status/Priority/Category).
  for (const n of ['SuggestedStatus', 'SuggestedPriority', 'SuggestedCategory'])
    log.push(await ensureField('Issue Tracker', n, text(n, n.replace('Suggested', 'AI suggested '))));
  // Outcome values written by code paths: commands and rule-based ignores.
  {
    const r = await fetch(`${web}/lists/getbytitle('Email Log')/fields/getbyinternalnameortitle('Outcome')`, {
      method: 'POST', credentials: 'include',
      headers: { ...verbose, 'X-RequestDigest': digest, 'X-HTTP-Method': 'MERGE', 'IF-MATCH': '*' },
      body: JSON.stringify({ __metadata: { type: 'SP.FieldChoice' }, Choices: { __metadata: { type: 'Collection(Edm.String)' },
        results: ['Created issue', 'Updated issue', 'Command', 'Ignored', 'No action', 'Error'] } }) });
    log.push(`Email Log.Outcome choices -> ${r.status}`);
  }
  log.push(await ensureField('Email Log', 'TasksOpened', num('TasksOpened', 'Tasks Opened')));
  log.push(await ensureField('Email Log', 'TasksClosed', num('TasksClosed', 'Tasks Closed')));

  // ---- Task ledger (same idea as Mo's owner ledger) ----
  // Task Events: append-only. Every row cites the email (or operator note) that caused it.
  log.push(await ensureList('Task Events', 'Append-only task journal. Never edit or delete rows; every event cites its source message id.'));
  const eventFields = [
    ['TaskKey', text('TaskKey', 'Task Key', true)],
    ['IssueKey', text('IssueKey', 'Issue Key', true)],
    ['EventType', choice('EventType', 'Event', ['Opened', 'Done', 'Cancelled', 'Reopened', 'Due changed'], null)],
    ['SourceMessageId', text('SourceMessageId', 'Source Message Id', true)],
    ['EventAt', date('EventAt', 'Event At', true)],
    ['DueDate', date('DueDate', 'Due Date')],
    ['Note', note('Note', 'Note')]
  ];
  for (const [n, x] of eventFields) log.push(await ensureField('Task Events', n, x));

  // Tasks: current state, written only by the flow from the events above.
  log.push(await ensureList('Tasks', 'Current state of each task, derived from Task Events by the flow. The daily check re-derives it and flags any mismatch.'));
  const taskFields = [
    ['TaskKey', text('TaskKey', 'Task Key', true)],
    ['IssueKey', text('IssueKey', 'Issue Key', true)],
    ['TextKey', text('TextKey', 'Text Key (dedupe)', true)],
    ['TaskStatus', choice('TaskStatus', 'Status', ['Open', 'Done', 'Cancelled'], 'Open')],
    ['TaskOwner', text('TaskOwner', 'Owner')],
    ['DueDate', date('DueDate', 'Due Date', true)],
    ['OpenedAt', date('OpenedAt', 'Opened At')],
    ['ClosedAt', date('ClosedAt', 'Closed At')],
    ['OpenedByMessageId', text('OpenedByMessageId', 'Opened By Message')],
    ['ClosedByMessageId', text('ClosedByMessageId', 'Closed By Message')],
    ['LastEventAt', date('LastEventAt', 'Last Event At')]
  ];
  for (const [n, x] of taskFields) log.push(await ensureField('Tasks', n, x));

  console.log('[provision] ' + log.join('\n'));
  return log;
})();
