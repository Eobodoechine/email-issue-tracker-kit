"""Builds out/provision_indexes.js from the GENERATED flow definitions (code, not a hand list):
every column named in a GetItems $filter gets a SharePoint index, so the filters keep working
after a list passes the 5,000-item view threshold. Idempotent. Paste on the SharePoint site."""
import json, re, sys
C = json.load(open("config.json"))
TITLES = {C["issue_list_id"]: "Issue Tracker", C["email_log_list_id"]: "Email Log", C["tasks_list_id"]: "Tasks",
          C["task_events_list_id"]: "Task Events", C["ai_proposals_list_id"]: "AI Proposals",
          C["attachments_list_id"]: "Email Attachments", C["tracker_state_list_id"]: "Tracker State",
          C["clients_list_id"]: "Clients", C["context_list_id"]: "Agent Context"}
OPS = r"\s+(?:eq|ne|ge|gt|le|lt)\s+"
SKIP = {"ID"}

def walk(acts):
    for n, a in acts.items():
        yield n, a
        for k in ("actions", "else"):
            sub = a.get(k)
            if isinstance(sub, dict):
                yield from walk(sub.get("actions", sub) if k == "else" else sub)
        for c in (a.get("cases") or {}).values():
            yield from walk(c.get("actions", {}))
        if a.get("default"):
            yield from walk(a["default"].get("actions", {}))

def needed(paths):
    out = {}
    for p in paths:
        d = json.load(open(p))["properties"]["definition"]
        for n, a in walk(d["actions"]):
            i = a.get("inputs") or {}
            if not isinstance(i, dict) or (i.get("host") or {}).get("operationId") != "GetItems":
                continue
            f, t = i["parameters"].get("$filter"), i["parameters"].get("table")
            if not isinstance(f, str):
                continue
            title = TITLES.get(t)
            if not title:
                sys.exit(f"unknown table {t} in {n}")
            f = re.sub(r"@\{.*?\}", "X", f)          # drop interpolations
            for col in re.findall(r"([A-Za-z_][A-Za-z0-9_]*)" + OPS, f):
                if col not in SKIP:
                    out.setdefault(title, set()).add(col)
    return {k: sorted(v) for k, v in sorted(out.items())}

if __name__ == "__main__":
    need = needed(["out/process_email.clientdata.json", "out/daily_check.clientdata.json", "out/process_sent.clientdata.json", "out/backfill.clientdata.json"])
    for k, v in need.items():
        assert len(v) <= 20, f"{k}: {len(v)} indexes > SharePoint max 20"
        print(k, v)
    JS = r"""await (async () => {
  const site = window.location.origin + (window._spPageContextInfo ? _spPageContextInfo.webServerRelativeUrl : '');
  const web = site.replace(/\/$/, '') + '/_api/web';
  const V = { 'Accept': 'application/json;odata=verbose', 'Content-Type': 'application/json;odata=verbose' };
  const digest = (await (await fetch(site.replace(/\/$/, '') + '/_api/contextinfo', { method: 'POST', headers: { Accept: 'application/json;odata=verbose' } })).json()).d.GetContextWebInformation.FormDigestValue;
  async function sp(method, url, body, extra) {
    const r = await fetch(url, { method, headers: { ...V, 'X-RequestDigest': digest, ...(extra || {}) }, body: body ? JSON.stringify(body) : undefined });
    const t = await r.text(); if (!r.ok) throw new Error(method + ' ' + url.split('/_api/')[1] + ' -> ' + r.status + ': ' + t.slice(0, 200));
    return t ? JSON.parse(t) : null; }
  const NEED = __NEED__, log = [];
  for (const [list, cols] of Object.entries(NEED)) for (const c of cols) {
    const u = `${web}/lists/getbytitle('${list}')/fields/getbyinternalnameortitle('${c}')`;
    const f = await sp('GET', u + '?$select=Indexed');
    if (f.d.Indexed) { log.push(`already indexed: ${list}.${c}`); continue; }
    await sp('POST', u, { __metadata: { type: 'SP.Field' }, Indexed: true }, { 'X-HTTP-Method': 'MERGE', 'IF-MATCH': '*' });
    const chk = await sp('GET', u + '?$select=Indexed');
    log.push(`${chk.d.Indexed ? 'INDEXED' : 'NOT SET'}: ${list}.${c}`); }
  return log.join('\n'); })()"""
    open("out/provision_indexes.js", "w").write(JS.replace("__NEED__", json.dumps(need)))
    print("ok: out/provision_indexes.js")
