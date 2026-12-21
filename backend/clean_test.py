import sys
import os
import importlib
import shutil

# Remove all app modules from cache
for mod in list(sys.modules.keys()):
    if 'app' in mod:
        del sys.modules[mod]

# Clear any __pycache__ directories under the project
for root, dirs, files in os.walk('.'):
    if '__pycache__' in dirs:
        pycache_path = os.path.join(root, '__pycache__')
        shutil.rmtree(pycache_path)
        print(f"Removed {pycache_path}")

# Now test
from app.routers.datasets import _get_dataset_or_404, _validate_dataset_id
import inspect

print("_get_dataset_or_404 source:")
print(inspect.getsource(_get_dataset_or_404))
print()
print("_validate_dataset_id source:")
print(inspect.getsource(_validate_dataset_id))