"""Builds out/update_flows.gz.js: paste/run on the Dataverse org page to push both flow definitions and turn them on.
Run after build_flows.py and check_definitions.py. Payload is gzip+base64 so the script stays small."""
import base64, gzip, json, sys

WORKFLOWS = {  # workflow ids in the EmailIssueTracker solution (from deploy.js output)
    "aeb0ec2a-92f3-f111-84eb-000d3a3b7ba8": "out/process_email.clientdata.json",
    "e7f6e730-92f3-f111-84eb-000d3a3b7ba8": "out/daily_check.clientdata.json",
    "861294e8-46f5-504c-be70-39f87f440bd3": "out/process_sent.clientdata.json",  # fixed id (uuid5), created on first deploy
    "d3a78159-c154-504d-ba3e-f3c9109626ba": "out/backfill.clientdata.json",  # fixed id (uuid5), created on first deploy
}
NAMES = {"861294e8-46f5-504c-be70-39f87f440bd3": "Email Tracker - Process sent email (follow-ups)",
         "d3a78159-c154-504d-ba3e-f3c9109626ba": "Email Tracker - Backfill (who owes the next email, history)"}
SOLUTION = "EmailIssueTracker"
only = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else ""  # e.g. --only aeb0 or --only aeb0,d3a7 (id prefixes)
payload = {wid: json.load(open(path)) for wid, path in WORKFLOWS.items() if any(wid.startswith(o) for o in only.split(","))}
assert payload, "no workflow matches --only"
b64 = base64.b64encode(gzip.compress(json.dumps(payload, separators=(",", ":")).encode(), 9, mtime=0)).decode()

# The deploy JS: keeps the payload in window.__F (re-run without re-pasting: deployFlows()), updates each flow,
# retries while the connector has not yet seen newly created list columns (WorkflowOperationParametersExtraParameter,
# seen live 2026-12-09), re-activates, then prints the live definition hash so it can be compared with the build.
js = ("await (async () => { const b64='" + b64 + "'; const NAMES=" + json.dumps(NAMES) + ";"
      "const bytes=Uint8Array.from(atob(b64),c=>c.charCodeAt(0));"
      "const txt=await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).text();"
      "window.__F=JSON.parse(txt);"
      "window.deployFlows=async(tries=6,waitMs=60000)=>{const F=window.__F;"
      " const H={'Accept':'application/json','Content-Type':'application/json; charset=utf-8'};"
      " const clean=t=>t.replace(/\\\\\"/g,'').replace(/[^A-Za-z0-9 .,:_'/-]/g,' ').replace(/ +/g,' ').slice(0,400);"
      " const W=id=>`/api/data/v9.2/workflows(${id})`; const out=['decoded '+txt.length];"
      " const hash=async d=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(JSON.stringify(d))))).slice(0,6).map(b=>b.toString(16).padStart(2,'0')).join('');"
      " for (const [id, cd] of Object.entries(F)) {"
      "  if ((await fetch(W(id)+'?$select=workflowid',{headers:{Accept:'application/json'}})).status===404) {"
      "   const c = await fetch('/api/data/v9.2/workflows', {method:'POST', headers:{...H,'MSCRM.SolutionUniqueName':'" + SOLUTION + "'},"
      "    body: JSON.stringify({workflowid:id, category:5, type:1, primaryentity:'none', name:NAMES[id]||id, clientdata: JSON.stringify(cd)})});"
      "   out.push(id+' created in solution '+c.status+' '+(c.ok?'':clean(await c.text()))); }"
      "  await fetch(W(id), {method:'PATCH', headers:H, body: JSON.stringify({statecode:0,statuscode:1})});"
      "  let r, t='';"
      "  for (let i=1;i<=tries;i++){ r = await fetch(W(id), {method:'PATCH', headers:H, body: JSON.stringify({clientdata: JSON.stringify(cd)})}); t=await r.text();"
      "   if (r.ok || !t.includes('ExtraParameter') || i===tries) break; out.push(id+' try '+i+': connector has not seen the new list columns yet. Open this flow once in the Power Automate designer (no save needed) to refresh it; retrying'); await new Promise(z=>setTimeout(z,waitMs)); }"
      "  out.push(id+' update '+r.status+' '+clean(t));"
      "  const a = await fetch(W(id), {method:'PATCH', headers:H, body: JSON.stringify({statecode:1,statuscode:2})});"
      "  const v = await (await fetch(W(id)+'?$select=clientdata,statecode',{headers:{Accept:'application/json'}})).json();"
      "  out.push(id+' activate '+a.status+' state '+v.statecode+' live '+await hash(JSON.parse(v.clientdata).properties.definition)+' built '+await hash(cd.properties.definition));}"
      " return out.join('\\n');};"
      " return await window.deployFlows(); })()")
open("out/update_flows.gz.js", "w").write(js)
print(f"ok: out/update_flows.gz.js ({len(js)} chars)")
