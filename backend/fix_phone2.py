#!/usr/bin/env python
"""Fix the _PHONE_RE regex in profiler.py - apply the lookahead-based pattern"""
with open(r'C:\Users\HARSH\Desktop\Auto-BI copilot\backend\app\services\profiler.py', 'r') as f:
    content = f.read()

# Replace the current pattern (from previous fix) with the lookahead-based one
old = r'_PHONE_RE = re.compile(r"^(?:\+?[1-9]\d{0,2}[- .]?)?\(?\d{3}\)?[- .]?\d{3}[- .]?\d{4}$|^\d{3}-\d{3}-\d{4}$")'
new = r'_PHONE_RE = re.compile(r"^(?=.*[\s\-()]).\+?\d[\d\s\-\(\)]{5,}$")'

if old in content:
    print('Found current _PHONE_RE pattern')
    new_content = content.replace(old, new)
    with open(r'C:\Users\HARSH\Desktop\Auto-BI copilot\backend\app\services\profiler.py', 'w') as f:
        f.write(new_content)
    print('Replacement done')
else:
    print('Current pattern not found, trying old format...')
    old2 = r'_PHONE_RE = re.compile(r"^\\+?\\d[\\d\\s\\-().]{6,}$")'
    if old2 in content:
        print('Found original _PHONE_RE pattern')
        new_content = content.replace(old2, new)
        with open(r'C:\Users\HARSH\Desktop\Auto-BI copilot\backend\app\services\profiler.py', 'w') as f:
            f.write(new_content)
        print('Replacement done')
    else:
        print('Pattern not found at all')
        # Show what's there
        idx = content.index('_PHONE_RE')
        print('  Actual:', repr(content[idx:idx+60]))
