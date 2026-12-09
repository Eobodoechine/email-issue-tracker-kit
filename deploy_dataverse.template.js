/*
 * Deploys the Email Issue Tracker flows into a Dataverse environment.
 * Run in the browser console while on https://<org>.crm.dynamics.com (signed in as a maker/admin).
 * CONFIG and FLOWS below are filled in by make_deploy.py.
 * Idempotent: re-running updates the flow definitions instead of duplicating them.
 */
await (async () => {
  const CFG = __CONFIG__;
  const FLOWS = __FLOWS__;
  const SOLUTION = 'EmailIssueTracker';
  const base = '/api/data/v9.2/';
  const H = { 'Accept': 'application/json', 'Content-Type': 'application/json; charset=utf-8',
              'OData-MaxVersion': '4.0', 'OData-Version': '4.0' };
  const log = [];

  async function call(method, path, body, extra = {}) {
    const r = await fetch(base + path, { method, headers: { ...H, ...extra }, body: body ? JSON.stringify(body) : undefined });
    const t = await r.text();
    if (!r.ok) throw new Error(`${method} ${path} -> ${r.status} ${t.slice(0, 600)}`);
    const id = (r.headers.get('OData-EntityId') || '').match(/\(([0-9a-f-]{36})\)/);
    return { json: t ? JSON.parse(t) : null, id: id ? id[1] : null };
  }
  const one = async (path) => ((await call('GET', path)).json.value || [])[0];

  // 1. Publisher + solution
  let pub = await one(`publishers?$select=publisherid&$filter=uniquename eq 'djtoluu'`);
  if (!pub) {
    const r = await call('POST', 'publishers', { uniquename: 'djtoluu', friendlyname: 'DJ Toluu',
      customizationprefix: 'djt', customizationoptionvalueprefix: 72700 });
    pub = { publisherid: r.id }; log.push('created publisher');
  }
  let sol = await one(`solutions?$select=solutionid&$filter=uniquename eq '${SOLUTION}'`);
  if (!sol) {
    const r = await call('POST', 'solutions', { uniquename: SOLUTION, friendlyname: 'Email Issue Tracker',
      version: '1.0.0.0', 'publisherid@odata.bind': `/publishers(${pub.publisherid})` });
    sol = { solutionid: r.id }; log.push('created solution');
  }
  const inSol = { 'MSCRM.SolutionUniqueName': SOLUTION };

  // 2. Connection references (the corporate team re-points these at their own connections on import)
  const apis = { outlook: 'shared_office365', sp: 'shared_sharepointonline', dv: 'shared_commondataserviceforapps' };
  const names = { outlook: 'Email Tracker - Outlook', sp: 'Email Tracker - SharePoint', dv: 'Email Tracker - Dataverse (AI prompt)' };
  for (const k of Object.keys(apis)) {
    const logical = CFG.connection_references[k];
    const existing = await one(`connectionreferences?$select=connectionreferenceid&$filter=connectionreferencelogicalname eq '${logical}'`);
    const body = { connectionreferencelogicalname: logical, connectionreferencedisplayname: names[k],
      connectorid: `/providers/Microsoft.PowerApps/apis/${apis[k]}`, connectionid: CFG.connections[k] };
    if (existing) { await call('PATCH', `connectionreferences(${existing.connectionreferenceid})`, { connectionid: CFG.connections[k] }); log.push(`connref ok: ${logical}`); }
    else { await call('POST', 'connectionreferences', body, inSol); log.push(`connref created: ${logical}`); }
  }

  // 3. Flows (category 5 = modern cloud flow)
  for (const f of FLOWS) {
    const existing = await one(`workflows?$select=workflowid,statecode&$filter=name eq '${f.name}' and category eq 5`);
    let id;
    if (existing) {
      id = existing.workflowid;
      if (existing.statecode === 1) await call('PATCH', `workflows(${id})`, { statecode: 0, statuscode: 1 });
      await call('PATCH', `workflows(${id})`, { clientdata: JSON.stringify(f.clientdata), description: f.description });
      log.push(`flow updated: ${f.name}`);
    } else {
      const r = await call('POST', 'workflows', { category: 5, type: 1, primaryentity: 'none', name: f.name,
        description: f.description, clientdata: JSON.stringify(f.clientdata) }, inSol);
      id = r.id; log.push(`flow created: ${f.name}`);
    }
    try {
      await call('PATCH', `workflows(${id})`, { statecode: 1, statuscode: 2 });
      log.push(`flow ON: ${f.name} (${id})`);
    } catch (e) { log.push(`flow NOT activated: ${f.name} (${id}) :: ${e.message}`); }
  }
  return log.join('\n');
})();
