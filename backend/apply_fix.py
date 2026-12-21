#!/usr/bin/env python
"""Apply the Phase 2A fixes to profiler.py"""
with open(r'C:\Users\HARSH\Desktop\Auto-BI copilot\backend\app\services\profiler.py', 'r') as f:
    content = f.read()

# Replace the _PHONE_RE line (lines 61-65)
# Old: _PHONE_RE = re.compile(r"^(?:\\+?[1-9]\d{0,2}[- .]?)?\\(?\\d{3}\\)?[- .]?\\d{3}[- .]?\\d{4}$|^\\d{3}-\\d{3}-\\d{4}$")
# New: _PHONE_RE = re.compile(r"^(?=.*[\\s\\-()]).\\+?\\d[\\d\\s\\-\\(\\]\]{5,}$")

# Actually, let me just replace the specific content
# The file has: _PHONE_RE = re.compile(r"^(?:\\+?[1-9]\\d{0,2}[- .]?)?\\(?\\d{3}\\)?[- .]?\\d{3}[- .]?\\d{4}$|^\\d{3}-\\d{3}-\\d{4}$")
# Replace with: _PHONE_RE = re.compile(r"^(?=.*[\\s\\-()]).\\+?\\d[\\d\\s\\-(\\\\)]{5,}$")

# Wait, I need to be careful about the escaping. Let me just build the new content string.
# The new pattern in raw string form: r"^(?=.*[\s\-()]).\+?\d[\d\s\-\(\)]{5,}$"
# But in the file, the backslashes need to be doubled when represented in Python string.

# Let me just use sed-like replacement
old = r'_PHONE_RE = re.compile(r"^(?:\\+?[1-9]\\d{0,2}[- .]?)?\\(?\\d{3}\\)?[- .]?\\d{3}[- .]?\\d{4}$|^\\d{3}-\\d{3}-\\d{4}$")'
new = r'_PHONE_RE = re.compile(r"^(?=.*[\\s\\-()]).\\+?\\d[\\d\\s\\-(\\\\)]{5,}$")'

print('Looking for old pattern...')
if old in content:
    print('Found! Replacing...')
    new_content = content.replace(old, new)
    with open(r'C:\Users\HARSH\Desktop\Auto-BI copilot\backend\app\services\profiler.py', 'w') as f:
        f.write(new_content)
    print('Replacement done!')
else:
    print('Old pattern not found directly')
    # Try without the trailing quote
    old2 = r'_PHONE_RE = re.compile(r"^(?:\\+?[1-9]\\d{0,2}[- .]?)?\\(?\\d{3}\\)?[- .]?\\d{3}[- .]?\\d{4}\\$|^\\d{3}-\\d{3}-\\d{4}\\$")'
    # Hmm, this is getting messy. Let me just do character-by-character replacement
    
# Let me try a different approach - replace the multi-line section
# Find the _PHONE_RE section and replace it
start_marker = '_PHONE_RE = re.compile('
end_marker = ')',  # the closing paren

start_idx = content.index(start_marker)
# Find the matching closing paren
paren_count = 0
end_idx = start_idx
for i in range(start_idx, len(content)):
    if content[i] == '(':
        paren_count += 1
    elif content[i] == ')':
        paren_count -= 1
        if paren_count == 0:
            end_idx = i + 1
            break

old_section = content[start_idx:end_idx]
print(f'Found section of length {len(old_section)}')
print(f'Old section: {repr(old_section[:80])}...')

# Build new section
new_section = '_PHONE_RE = re.compile(r"^(?=.*[\\s\\-()]).\\+?\\d[\\d\\s\\-(\\\\)]{5,}$")'
# Wait, the raw string representation is confusing things. Let me just use a simple approach.

# Actually, let me just write the new file content directly
print('Trying simpler approach...')
# Just replace the pattern string content
# The key change is in the regex pattern itself

# Let me just print what we have and manually fix it
print('Current _PHONE_RE pattern in file:')
# Extract the pattern
import re as re_mod
m = re_mod.search(r'_PHONE_RE = re\.compile\((.*?)\)', content)
if m:
    print('  ', m.group(1)[:80])
