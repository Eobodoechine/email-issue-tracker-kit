"""Live probe (not shipped as a flow): Graph calls the follow-up tracking needs, via Outlook 'Send an HTTP request'.
  1. Sent Items listing.  2. All messages of one conversation (filter by conversationId) with uniqueBody as plain text
  (CustomHeader1 Prefer).  3. A second flow whose trigger watches Sent Items (activation validates the folder name).
Result: Shared Documents/zz_probe_followups.txt"""
import json, os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
C = json.load(open(os.path.join(ROOT, "config.json")))
API = {"outlook": "shared_office365", "sp": "shared_sharepointonline"}
def op(c, o, p, ra=None):
    return {"type": "OpenApiConnection", "runAfter": ra or {}, "inputs": {"host": {"connectionName": API[c], "operationId": o,
            "apiId": f"/providers/Microsoft.PowerApps/apis/{API[c]}"}, "parameters": p, "authentication": "@parameters('$authentication')"}}
ANY = ["Succeeded", "Failed", "Skipped", "TimedOut"]
G = "https://graph.microsoft.com/v1.0"
acts = {
 "Sent": op("outlook", "HttpRequest", {"Uri": f"{G}/me/mailFolders/sentitems/messages?$top=3&$select=id,conversationId,subject,toRecipients,sentDateTime", "Method": "GET", "ContentType": "application/json"}),
 "Conv": op("outlook", "HttpRequest", {
     "Uri": f"{G}/me/messages?$filter=conversationId%20eq%20'@{{encodeUriComponent(first(body('Sent')?['value'])?['conversationId'])}}'&$select=id,from,toRecipients,ccRecipients,sentDateTime,receivedDateTime,subject,uniqueBody,isDraft,parentFolderId&$top=50",
     "Method": "GET", "ContentType": "application/json", "CustomHeader1": "Prefer: outlook.body-content-type=\"text\""}, {"Sent": ANY}),
 "Shape": {"type": "Compose", "runAfter": {"Conv": ANY}, "inputs": "@{concat('SENT=',actions('Sent')?['status'],' ',take(string(body('Sent')),700),' ||| CONV=',actions('Conv')?['status'],' ',take(string(body('Conv')),2500))}"},
 "Save": op("sp", "CreateFile", {"dataset": C["sharepoint_site"], "folderPath": "/Shared Documents", "name": "zz_probe_followups.txt", "body": "@{outputs('Shape')}"}, {"Shape": ANY}),
}
def cd(trigger, actions, conns):
    return {"properties": {"connectionReferences": {API[c]: {"runtimeSource": "embedded", "connection": {"connectionReferenceLogicalName": C["connection_references"][c]},
            "api": {"name": API[c]}} for c in conns}, "definition": {
            "$schema": "https://schema.management.azure.com/providers/Microsoft.Logic/schemas/2016-06-01/workflowdefinition.json#", "contentVersion": "1.0.0.0",
            "parameters": {"$connections": {"defaultValue": {}, "type": "Object"}, "$authentication": {"defaultValue": {}, "type": "SecureObject"}},
            "triggers": trigger, "actions": actions}}, "schemaVersion": "1.0.0.0"}
probe = cd({"Once": {"type": "Recurrence", "recurrence": {"frequency": "Day", "interval": 1}}}, acts, ["outlook", "sp"])
sent_trigger = cd({"When_I_send": {"type": "OpenApiConnectionNotification", "inputs": {"host": {"connectionName": API["outlook"], "operationId": "OnNewEmailV3",
                  "apiId": f"/providers/Microsoft.PowerApps/apis/{API['outlook']}"}, "parameters": {"folderPath": "SentItems", "importance": "Any",
                  "fetchOnlyWithAttachment": False, "includeAttachments": False}, "authentication": "@parameters('$authentication')"},
                  "splitOn": "@triggerOutputs()?['body/value']"}},
                  {"Seen": {"type": "Compose", "runAfter": {}, "inputs": "@triggerOutputs()?['body/subject']"}}, ["outlook"])
JS = """(async()=>{const H={'Accept':'application/json','Content-Type':'application/json; charset=utf-8','Prefer':'return=representation'};const out=[];
for (const [name, cd] of [['zz probe followups', __P__], ['zz probe sent trigger', __S__]]) {
 const r=await fetch('/api/data/v9.2/workflows',{method:'POST',headers:H,body:JSON.stringify({category:5,type:1,primaryentity:'none',name,clientdata:JSON.stringify(cd)})});
 const t=await r.text(); if(!r.ok){out.push(name+' create '+r.status+' '+t.slice(0,400));continue;} const id=JSON.parse(t).workflowid;
 const a=await fetch(`/api/data/v9.2/workflows(${id})`,{method:'PATCH',headers:H,body:JSON.stringify({statecode:1,statuscode:2})});
 out.push(name+' id '+id+' activate '+a.status+' '+(a.ok?'':(await a.text()).slice(0,600)));}
window.__probe=out.join(' || ');})();'started'"""
open(os.path.join(ROOT, "out", "probe_followups.js"), "w").write(JS.replace("__P__", json.dumps(probe)).replace("__S__", json.dumps(sent_trigger)))
print("ok out/probe_followups.js")
