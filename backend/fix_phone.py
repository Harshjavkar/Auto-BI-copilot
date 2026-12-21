#!/usr/bin/env python
"""Fix the _PHONE_RE regex in profiler.py"""

with open(r'C:\Users\HARSH\Desktop\Auto-BI copilot\backend\app\services\profiler.py', 'r') as f:
    content = f.read()

old = '_PHONE_RE = re.compile(r"^\\+?\\d[\\d\\s\\-().]{6,}$")'
new = '''_PHONE_RE = re.compile(
    r"^(?:\+?[1-9]\d{0,2}[- .]?)?\\(?\\d{3}\\)?[- .]?\\d{3}[- .]?\\d{4}$"
    r"|"
    r"^\\d{3}-\\d{3}-\\d{4}$"
)'''

if old in content:
    print('Found old _PHONE_RE pattern')
    new_content = content.replace(old, new)
    with open(r'C:\Users\HARSH\Desktop\Auto-BI copilot\backend\app\services\profiler.py', 'w') as f:
        f.write(new_content)
    print('Replacement done - new _PHONE_RE:')
    # Verify the new pattern
    import re
    # Extract the new pattern to verify
    m = re.search(r'_PHONE_RE.*?\\n', new_content)
    if m:
        print('  ', m.group().strip())
else:
    print('Old pattern not found')
    # Show what's actually there
    idx = content.index('_PHONE_RE')
    print('  Actual:', repr(content[idx:idx+60]))
