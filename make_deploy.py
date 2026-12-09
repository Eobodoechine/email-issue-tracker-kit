"""Builds out/deploy.js (paste into the Dataverse org's browser console) from config + flow definitions."""
import json
cfg = json.load(open("config.json"))
flows = [
    {"name": "Email Tracker - Process incoming email",
     "description": "New inbox email -> match thread to Issue Tracker by ConversationId -> AI fills fields -> code validates -> create/update row -> log -> draft reply.",
     "clientdata": json.load(open("out/process_email.clientdata.json"))},
    {"name": "Email Tracker - Daily accounted-for check",
     "description": "Every morning: any inbox email from the last 26h with no Email Log row is emailed to the owner.",
     "clientdata": json.load(open("out/daily_check.clientdata.json"))},
]
tpl = open("deploy_dataverse.template.js").read()
js = tpl.replace("__CONFIG__", json.dumps(cfg, separators=(",",":"))).replace("__FLOWS__", json.dumps(flows, separators=(",",":")))
open("out/deploy.js", "w").write(js)
print("out/deploy.js", len(js), "chars")
