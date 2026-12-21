import sys
sys.path.insert(0, '.')
from app.main import create_app
from app.core.config import Settings
import shutil

settings = Settings(DATA_DIR='data_debug10')
app = create_app(settings)

out = []
for route in app.routes:
    if hasattr(route, 'path') and route.path:
        out.append(f'Route: {route.path} methods={getattr(route, "methods", None)}')
        
with open('routes_debug.txt', 'w') as f:
    f.write('\n'.join(out))
print('Written routes_debug.txt')