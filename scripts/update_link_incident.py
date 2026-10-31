import json

with open('functions/link_incident/code.py', 'r', encoding='utf-8') as f:
    text = f.read()

target1 = '''    if not is_alert_severity:
        # Non-critical incidents do not trigger email alert
        email_delivery_status = "not_required"
    else:'''

replacement1 = '''    if not is_alert_severity:
        # Non-critical incidents do not trigger email alert
        email_delivery_status = "not_required"
        try:
            pod.records.update("incidents", inc["id"], {
                "email_sent": False,
                "email_delivery_status": "not_required",
            })
        except Exception:
            pass
    else:'''

text = text.replace(target1, replacement1)

target2 = '''                try:
                    pod.records.update("incidents", inc["id"], {
                        "email_delivery_status": "failed",'''

replacement2 = '''                try:
                    pod.records.update("incidents", inc["id"], {
                        "email_sent": False,
                        "email_delivery_status": "failed",'''

text = text.replace(target2, replacement2)

with open('functions/link_incident/code.py', 'w', encoding='utf-8') as f:
    f.write(text)

with open('functions/link_incident/payload.json', 'r', encoding='utf-8') as f:
    payload = json.load(f)
payload["code"] = text
with open('functions/link_incident/payload.json', 'w', encoding='utf-8') as f:
    json.dump(payload, f, indent=2)

print('Updated link_incident code & payload successfully')
