#!/usr/bin/env python
"""Fix the _PHONE_RE regex in profiler.py"""
import re

with open(r'C:\Users\HARSH\Desktop\Auto-BI copilot\backend\app\services\profiler.py', 'r') as f:
    content = f.read()

old = r'_PHONE_RE = re.compile(r"^\+?\d[\d\s\-().]{6,}$")'
new = r'_PHONE_RE = re.compile(r"^(?=.*[\s\-()]).\+?\d[\d\s\-\(\)]{5,}$")'

if old in content:
    print('Found old _PHONE_RE pattern')
    new_content = content.replace(old, new)
    with open(r'C:\Users\HARSH\Desktop\Auto-BI copilot\backend\app\services\profiler.py', 'w') as f:
        f.write(new_content)
    print('Replacement done')
    # Verify
    m = re.search(r'_PHONE_RE.*', new_content)
    if m:
        print(' Verified:', m.group().strip())
else:
    print('Old pattern not found')
    # Show what's actually around _PHONE_RE
    idx = content.index('_PHONE_RE')
    print('  Actual:', repr(content[idx:idx+60]))
