import sys, json
sys.path.insert(0, '.')
from app.core import config as config_module
from app.core.config import Settings
from app.core import db as db_module
from app.main import create_app
from fastapi.testclient import TestClient
import shutil

config_module.get_settings.cache_clear()
settings = Settings(DATA_DIR='data_messy_debug5')
config_module.settings = settings
config_module.get_settings = lambda: settings
db_module.reset_session_factory(settings)
app = create_app(settings)
app.dependency_overrides[config_module.get_settings] = lambda: settings
c = TestClient(app)

header = ['id','quantity','price','order_date','ship_date','category','notes','email_col','phone_col','amount_text','constant_col','all_null_col','null_col']
rows = [
    [1, 5, 10.0, '2025-01-15', '15/01/2025', 'Mumbai', '', 'a@x.com', '9876543210', '0100', 'X', None, 10],
    [2, -3, 20.0, '2025-02-20', '20/02/2025', 'mumbai ', 'hi', 'b@x.com', '9876543211', '0200', 'X', None, None],
    [3, 7, 30.0, '2025-03-03', '03/03/2025', 'Delhi', '  ', 'c@x.com', '9876543212', '0300', 'X', None, None],
    [1, 5, 10.0, '2025-01-15', '15/01/2025', 'Mumbai', '', 'a@x.com', '9876543210', '0100', 'X', None, 10],
    [4, 8, 40.0, '2030-01-01', '01/04/2025', 'Chennai', 'bye', 'd@x.com', '9876543213', '0400', 'X', None, 40],
    [5, 2, 50.0, '2025-05-05', '05/05/2025', 'mumbai', None, 'e@x.com', '9876543214', '0500', 'X', None, 50],
    [6, 9, 60.0, '2025-06-06', '06/06/2025', 'Bangalore', 'ok', 'f@x.com', '9876543215', '0600', 'X', None, None],
    [7, -1, 70.0, '2025-07-07', '07/07/2025', 'Mumbai ', '  ', 'g@x.com', '9876543216', '0700', 'X', None, 70],
    [8, 4, 80.0, '2025-08-08', '08/08/2025', 'Kolkata', '', 'h@x.com', '9876543217', '0800', 'X', None, 80],
    [9, 6, 90.0, '2025-09-09', '09/09/2025', 'mumbai ', 'hello', 'i@x.com', '9876543218', '0900', 'X', None, None],
]
data = ','.join(header) + '\n' + '\n'.join(','.join(str(v) for v in r) for r in rows)
r = c.post('/api/datasets', files={'file': ('data.csv', data.encode(), 'text/csv')})
did = r.json()['id']

r = c.get(f'/api/datasets/{did}/profile')
p = r.json()
for t in p['tables']:
    for col in t['columns']:
        if col['name'] == 'category':
            print('Column name:', col['name'])
            print('Physical type:', col['physical_type'])
            print('Semantic type:', col['semantic_type'])
            print('PII hint:', col['pii_hint'])
            print('Top values:', col['top_values'])
            print('Issues:')
            for i in col['issues']:
                code = i['code']
                msg = i['message']
                sev = i['severity']
                print('  %s: %s (severity: %s)' % (code, msg, sev))

shutil.rmtree(settings.DATA_DIR, ignore_errors=True)