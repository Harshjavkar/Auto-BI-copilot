from app.services.profiler import Profiler, _PHONE_RE, _EMAIL_RE, _CARD_RE, _NAME_RE, _NATIONAL_ID_RE

# Check regex patterns
print('PHONE_RE:', _PHONE_RE.pattern)
print('EMAIL_RE:', _EMAIL_RE.pattern)
print('CARD_RE:', _CARD_RE.pattern)
print('NAME_RE:', _NAME_RE.pattern)
print('NATIONAL_ID_RE:', _NATIONAL_ID_RE.pattern)

# Test phone matching
test_numbers = [
    '9876543210',      # 10-digit
    '+1 987-654-3210', # international with spaces and dashes
    '+91 98765 43210', # international with spaces
    '(987) 654-3210',  # with brackets
    '987654321',       # 9-digit (not phone)
    '1234567890',      # 10-digit non-phone
    '5551234567',      # standard phone
    '415-555-1234',    # with dashes
    '12345',           # too short
    'order123',        # not a phone
]
print('\nPhone matching:')
for num in test_numbers:
    m = _PHONE_RE.match(num)
    print(f'  {num!r:30s} -> {"MATCH" if m else "no match"}')

# Test name matching
test_names = ['Alice', 'Bob', 'category', 'full_name', 'first_name']
print('\nName matching:')
for name in test_names:
    m = _NAME_RE.match(name)
    print(f'  NAME_RE {name!r:20s} -> {"MATCH" if m else "no match"}')

# Test PII hint logic for category column
print('\nPII hint analysis for "category" column:')
name = 'category'
name_l = name.lower()
name_hint = None
if any(k in name_l for k in ('email', 'e_mail')):
    name_hint = 'email'
elif any(k in name_l for k in ('phone', 'tel', 'mobile')):
    name_hint = 'phone'
elif any(k in name_l for k in ('card', 'cc', 'pan')):
    name_hint = 'card_like'
elif any(k in name_l for k in ('ssn', 'national_id', 'aadhar', 'nin')):
    name_hint = 'national_id_like'
elif any(k in name_l for k in ('name', 'firstname', 'lastname', 'full_name')):
    name_hint = 'name_like'
print(f'  name_hint for "category": {name_hint}')

# The issue: if name_hint is set and the regex also matches some values, 
# PII_DETECTED could be triggered just by column name

# Test _looks_like_float
from app.services.profiler import _looks_like_float, _looks_like_integer
print('\n_likes_like_float tests:')
print(f'  "123.45": {_looks_like_float("123.45")}')
print(f'  "123": {_looks_like_float("123")}')
print(f'  "price100": {_looks_like_float("price100")}')
print(f'  "100": {_looks_like_float("100")}')
print(f'  "0.99": {_looks_like_float("0.99")}')
print(f'  "20.0": {_looks_like_float("20.0")}')

print('\n_likes_like_integer tests:')
print(f'  "123": {_looks_like_integer("123")}')
print(f'  "0100": {_looks_like_integer("0100")}')
print(f'  "98765": {_looks_like_integer("98765")}')
print(f'  "1000": {_looks_like_integer("1000")}')
print(f'  "0200": {_looks_like_integer("0200")}')
