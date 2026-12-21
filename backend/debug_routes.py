import sys
sys.path.insert(0, '.')
from fastapi.testclient import TestClient
from app.main import create_app
from app.core.config import Settings
import shutil

settings = Settings(DATA_DIR='data_debug28')
app = create_app(settings)
c = TestClient(app)

# Check the route handlers
print('=== Routes with preview ===')
for route in app.routes:
    if hasattr(route, 'path') and route.path and 'preview' in route.path:
        print(f'Route: {route.path}')
        if hasattr(route, 'endpoint'):
            ep = route.endpoint
            print(f'  Endpoint: {ep}')
            # Check for __wrapped__
            wrapped = getattr(ep, '__wrapped__', None)
            if wrapped:
                print(f'  __wrapped__: {wrapped}')

# Test
print()
r = c.get('/api/datasets/not-a-uuid/preview?table=t')
print(f'preview not-a-uuid: {r.status_code} {r.text[:100]}')

r = c.get('/api/datasets/not-a-uuid')
print(f'get not-a-uuid: {r.status_code} {r.text[:100]}')

shutil.rmtree(settings.DATA_DIR, ignore_errors=True)