"""Live probe (not shipped): checks the OneDrive convert path and the Graph attachment calls on the trial.
Creates flow 'zz probe att' (Recurrence, so turning it on runs it once), result in the final 'Shape' compose."""
import base64, json, os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
C = json.load(open(os.path.join(ROOT, "config.json")))
FX = os.path.join(ROOT, "tests", "attach_fixtures")
API = {"outlook": "shared_office365", "dv": "shared_commondataserviceforapps", "od": "shared_onedriveforbusiness", "sp": "shared_sharepointonline"}
def cut(x, n): return f"take({x},{n})"
def op(c, o, p, ra=None):
    return {"type": "OpenApiConnection", "runAfter": ra or {}, "inputs": {"host": {"connectionName": API[c], "operationId": o,
            "apiId": f"/providers/Microsoft.PowerApps/apis/{API[c]}"}, "parameters": p, "authentication": "@parameters('$authentication')"}}
ANY = ["Succeeded", "Failed", "Skipped", "TimedOut"]
acts, prev, shape = {}, None, []
def chain(name, a):
    global prev
    a["runAfter"] = {prev: ANY} if prev else {}
    acts[name] = a; prev = name
for key, fn in (("docx", "probe_lease.docx"), ("xlsx", "probe_invoices.xlsx"), ("eml", "probe_forward.eml")):
    b64 = base64.b64encode(open(os.path.join(FX, fn), "rb").read()).decode()
    chain(f"B_{key}", {"type": "Compose", "inputs": b64})
    chain(f"Create_{key}", op("od", "CreateFile", {"folderPath": C["attachments_staging_folder"] if "attachments_staging_folder" in C else "/EmailTrackerStaging",
                                                    "name": f"probe-@{{guid()}}.{key}", "body": f"@base64ToBinary(outputs('B_{key}'))"}))
    chain(f"Convert_{key}", op("od", "ConvertFile", {"id": f"@outputs('Create_{key}')?['body/Id']", "type": "PDF"}))
    chain(f"OCR_{key}", op("dv", "aibuilderpredict_textrecognition", {"recordId": C["text_recognition_model_id"],
                                                                      "item/requestv2/base64Encoded": f"@body('Convert_{key}')"}))
    chain(f"Delete_{key}", op("od", "DeleteFile", {"id": f"@outputs('Create_{key}')?['body/Id']"}))
    shape.append(f"'{key}: create=',coalesce(actions('Create_{key}')?['status'],''),' id=',coalesce(string(outputs('Create_{key}')?['body/Id']),''),"
                 f"' convert=',coalesce(actions('Convert_{key}')?['status'],''),' ',{cut(f"string(coalesce(actions('Convert_{key}')?['outputs']?['body']?['error'],''))", 200)},"
                 f"' ocr=',coalesce(actions('OCR_{key}')?['status'],''),' text=',coalesce(body('OCR_{key}')?['responsev2']?['predictionOutput']?['fullText'],'-'),"
                 f"' delete=',coalesce(actions('Delete_{key}')?['status'],''),' || '")
# Platform edge cases for substring/take (the evaluator must match these).
EDGE = {"S1": "@substring('abc',3,0)", "S2": "@substring('',0,0)", "S3": "@take('',5)", "S4": "@take('abcdef',2)",
        "S5": "@substring('abc',3)", "S6": "@substring('abc',2,1)"}
for k, v in EDGE.items():
    chain(k, {"type": "Compose", "inputs": v})
    shape.append(f"'{k}=',coalesce(actions('{k}')?['status'],''),':',coalesce(string(outputs('{k}')),'null'),' | '")
chain("Graph_msgs", op("outlook", "HttpRequest", {"Uri": "https://graph.microsoft.com/v1.0/me/messages?$top=3&$filter=hasAttachments%20eq%20true&$select=id,subject",
                                                 "Method": "GET", "ContentType": "application/json"}))
chain("Graph_atts", op("outlook", "HttpRequest", {"Uri": "https://graph.microsoft.com/v1.0/me/messages/@{first(body('Graph_msgs')?['value'])?['id']}/attachments?$select=id,name,size,isInline,contentType",
                                                 "Method": "GET", "ContentType": "application/json"}))
shape.append("'graph msgs=',coalesce(actions('Graph_msgs')?['status'],''),' '," + cut("string(body('Graph_msgs'))", 400) + ","
             "' atts=',coalesce(actions('Graph_atts')?['status'],''),' '," + cut("string(body('Graph_atts'))", 1500))
chain("Shape", {"type": "Compose", "inputs": "@{concat(" + ",".join(shape) + ")}"})
# Result goes to a file I can read back over SharePoint REST (deleted after reading).
chain("Save_result", op("sp", "CreateFile", {"dataset": C["sharepoint_site"], "folderPath": "/Shared Documents",
                                             "name": "zz_probe_result.txt", "body": "@{outputs('Shape')}"}))
cd = {"properties": {"connectionReferences": {API[c]: {"runtimeSource": "embedded", "connection": {"connectionReferenceLogicalName": C["connection_references"][c]},
      "api": {"name": API[c]}} for c in API}, "definition": {
      "$schema": "https://schema.management.azure.com/providers/Microsoft.Logic/schemas/2016-06-01/workflowdefinition.json#", "contentVersion": "1.0.0.0",
      "parameters": {"$connections": {"defaultValue": {}, "type": "Object"}, "$authentication": {"defaultValue": {}, "type": "SecureObject"}},
      "triggers": {"Once": {"type": "Recurrence", "recurrence": {"frequency": "Day", "interval": 1}}}, "actions": acts}}, "schemaVersion": "1.0.0.0"}
PID = os.environ.get("PROBE_ID", "")
JS = """(async()=>{const PID='__PID__';if(PID){const H={'Accept':'application/json','Content-Type':'application/json; charset=utf-8'};const W=`/api/data/v9.2/workflows(${PID})`;
await fetch(W,{method:'PATCH',headers:H,body:JSON.stringify({statecode:0,statuscode:1})});
const p=await fetch(W,{method:'PATCH',headers:H,body:JSON.stringify({clientdata:JSON.stringify(__CD__)})});
const a=await fetch(W,{method:'PATCH',headers:H,body:JSON.stringify({statecode:1,statuscode:2})});
window.__probe='update '+p.status+' activate '+a.status+' '+(a.ok?'':(await a.text()).slice(0,800));return;}const H={'Accept':'application/json','Content-Type':'application/json; charset=utf-8','Prefer':'return=representation'};
const r=await fetch('/api/data/v9.2/workflows',{method:'POST',headers:H,body:JSON.stringify({category:5,type:1,primaryentity:'none',name:'zz probe att',clientdata:JSON.stringify(__CD__)})});
const t=await r.text();if(!r.ok){window.__probe='create '+r.status+' '+t.slice(0,500);return;}const id=JSON.parse(t).workflowid;
const a=await fetch(`/api/data/v9.2/workflows(${id})`,{method:'PATCH',headers:H,body:JSON.stringify({statecode:1,statuscode:2})});
window.__probe='id '+id+' activate '+a.status+' '+(a.ok?'':(await a.text()).slice(0,800));})();'started'"""
open(os.path.join(ROOT, "out", "probe_att.js"), "w").write(JS.replace("__CD__", json.dumps(cd)).replace("__PID__", PID))
print("ok out/probe_att.js", len(JS) + len(json.dumps(cd)))
