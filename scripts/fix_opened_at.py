import json
import re

for fn in ['link_incident', 'approve_signal', 'materialize_signal']:
    code_path = f"functions/{fn}/code.py"
    with open(code_path, 'r', encoding='utf-8') as f:
        lines = f.readlines()
    clean_lines = [l for l in lines if '"opened_at"' not in l]
    with open(code_path, 'w', encoding='utf-8') as f:
        f.writelines(clean_lines)

    # Update payload.json
    payload_path = f"functions/{fn}/payload.json"
    try:
        with open(payload_path, 'r', encoding='utf-8') as f:
            payload = json.load(f)
        with open(code_path, 'r', encoding='utf-8') as f:
            payload["code"] = f.read()
        with open(payload_path, 'w', encoding='utf-8') as f:
            json.dump(payload, f, indent=2)
        print(f"Updated payload for {fn}")
    except Exception as e:
        print(f"Payload update skipped for {fn}: {e}")
