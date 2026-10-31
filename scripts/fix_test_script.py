with open('scripts/test_incident_email_pipeline.py', 'r', encoding='utf-8') as f:
    lines = f.readlines()

new_lines = []
skip = False
for line in lines:
    if 'hasattr(' in line and ('output_data' in line or 'output' in line) and ('out' in line or 'dout' in line or 'vout' in line or 'rout' in line or 'iout' in line or 'lout' in line or 'eout' in line):
        continue
    if any(line.strip().startswith(prefix) for prefix in [
        'out = run_res.output_data', 'out = run_res.output',
        'out = link_res.output_data', 'out = link_res.output',
        'vout = ver_res.output_data', 'vout = ver_res.output',
        'dout = dup_res.output_data', 'dout = dup_res.output',
        'iout = inv_res.output_data', 'iout = inv_res.output',
        'lout = low_res.output_data', 'lout = low_res.output',
        'eout = esc_res.output_data', 'eout = esc_res.output',
        'rout = r.output_data', 'rout = r.output',
    ]):
        continue
    new_lines.append(line)

with open('scripts/test_incident_email_pipeline.py', 'w', encoding='utf-8') as f:
    f.writelines(new_lines)
print('Successfully fixed test script.')
