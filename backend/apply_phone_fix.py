#!/usr/bin/env python
"""Apply the phone regex fix to profiler.py"""
import re

with open(r'C:\Users\HARSH\Desktop\Auto-BI copilot\backend\app\services\profiler.py', 'r') as f:
    content = f.read()

# The current _PHONE_RE pattern (from the earlier partial fix)
old_pattern = r'_PHONE_RE = re.compile(r"^(?:\\+?[1-9]\\d{0,2}[- .]?)?\\(?\\d{3}\\)?[- .]?\\d{3}[- .]?\\d{4}\\$|^\\d{3}-\\d{3}-\\d{4}\\$")'

# The new lookahead-based pattern
new_pattern = r'_PHONE_RE = re.compile(r"^(?=.*[\\s\\-()]).\\+?\\d[\\d\\s\\-(\\\\)]{5,}$")'

# Check if the old pattern exists in the content
if old_pattern in content:
    print('Found exact old pattern, replacing...')
    new_content = content.replace(old_pattern, new_pattern)
    with open(r'C:\Users\HARSH\Desktop\Auto-BI copilot\backend\app\services\profiler.py', 'w') as f:
        f.write(new_content)
    print('Replacement done!')
else:
    print('Exact old pattern not found, trying alternative...')
    # Try to find and replace the _PHONE_RE line differently
    # The file has the pattern spread across lines 61-65
    # Let me search for the pattern string within the content
    
    # Alternative: find the _PHONE_RE assignment and replace the whole thing
    start_marker = '_PHONE_RE = re.compile('
    start_idx = content.find(start_marker)
    if start_idx >= 0:
        # Find closing paren
        paren_count = 0
        end_idx = start_idx
        for i in range(start_idx, len(content)):
            ch = content[i]
            if ch == '(':
                paren_count += 1
            elif ch == ')':
                paren_count -= 1
                if paren_count == 0:
                    end_idx = i + 1
                    break
        
        old_section = content[start_idx:end_idx]
        print(f'Found _PHONE_RE section of length {len(old_section)}')
        print(f'Old section preview: {repr(old_section[:60])}...')
        
        # Build new section
        # The new pattern as it should appear in the file:
        new_section = '_PHONE_RE = re.compile(r"^(?=.*[\\s\\-()]).\\+?\\d[\\d\\s\\-(\\\\]]{5,}$")'
        
        # Hmm, the escaping is a nightmare. Let me try a different approach.
        # I'll just replace the regex pattern content, keeping the r"..." format.
        
        # Actually, let me just use a simple string replacement of the entire line block
        new_section = '''_PHONE_RE = re.compile(r"^(?=.*[\\s\-()]).\\+?\\d[\\d\\s\\-(){5,}$"'''
        
        new_content = content.replace(old_section, new_section)
        if new_content != content:
            with open(r'C:\Users\HARSH\Desktop\Auto-BI copilot\backend\app\services\profiler.py', 'w') as f:
                f.write(new_content)
            print('Replacement done via section replacement!')
        else:
            print('Section replacement did not change content')
            # Show what we have
            m = re.search(r'_PHONE_RE.*?\)', content)
            if m:
                print('Current _PHONE_RE:', repr(m.group()[:80]))
    else:
        print('Could not find _PHONE_RE marker in content')
        # Show what's around _PHONE_RE
        idx = content.find('_PHONE_RE')
        if idx >= 0:
            print('Around _PHONE_RE:', repr(content[idx:idx+80]))
