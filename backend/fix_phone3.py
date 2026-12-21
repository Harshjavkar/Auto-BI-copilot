#!/usr/bin/env python
"""Fix the _PHONE_RE regex in profiler.py"""
with open(r'C:\Users\HARSH\Desktop\Auto-BI copilot\backend\app\services\profiler.py', 'r') as f:
    content = f.read()

# The file has double-escaped backslashes in the raw string
# Original: r"^\\+?\\d[\\d\\s\\-().]{6,}$"
# We want:  r"^(?=.*[\\s\\-()]).\\+?\\d[\\d\\s\\-(\\\\)]{5,}$"

# Let me just replace the whole line
old_pattern = r'_PHONE_RE = re.compile(r"^(?:\\+?[1-9]\\d{0,2}[- .]?)?\\(?\\d{3}\\)?[- .]?\\d{3}[- .]?\\d{4}$|^\\d{3}-\\d{3}-\\d{4}$")'
new_pattern = r'_PHONE_RE = re.compile(r"^(?=.*[\\s\\-()]).\\+?\\d[\\d\\s\\-(\\\\)]{5,}$")'

# Actually, let me just match the line and replace it
import re
# Find the _PHONE_RE line and replace it
lines = content.split('\n')
for i, line in enumerate(lines):
    if '_PHONE_RE' in line:
        print(f'Line {i+1}: {line}')
        # Replace this line
        lines[i] = '_PHONE_RE = re.compile(r"^(?=.*[\\s\\-()]).\\+?\\d[\\d\\s\\-(\\\\)]{5,}$")'
        print(f'Line {i+1} new: {lines[i]}')
        break

content = '\n'.join(lines)

with open(r'C:\Users\HARSH\Desktop\Auto-BI copilot\backend\app\services\profiler.py', 'w') as f:
    f.write(content)
print('Done')
