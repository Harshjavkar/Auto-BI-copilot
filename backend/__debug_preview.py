import sys, os
sys.path.insert(0, ".")
from app.core import config as config_module
from app.core.config import Settings
from app.core import db as db_module
from app.main import create_app
from fastapi.testclient import TestClient
import shutil

config_module.get_settings.cache_clear()
settings = Settings(DATA_DIR="data_debug_preview2")
config_module.settings = settings
config_module.get_settings = lambda: settings
db_module.reset_session_factory(settings)
app = create_app(settings)
app.dependency_overrides[config_module.get_settings] = lambda: settings
c = TestClient(app)

header = ["id", "name"]
rows = [[i, f"n{i}"] for i in range(5)]
data = ",".join(header) + "\n" + "\n".join(",".join(str(v) for v in r) for r in rows)
r = c.post("/api/datasets", files={"file": ("data.csv", data.encode(), "text/csv")})
print("upload:", r.status_code, r.text[:200])
did = r.json()["id"]

# Check available tables
r = c.get(f"/api/datasets/{did}/profile")
print("profile:", r.status_code)
if r.status_code == 200:
    p = r.json()
    for t in p["tables"]:
        print("  table:", t["name"], "columns:", [c["name"] for c in t["columns"]])

shutil.rmtree(settings.DATA_DIR, ignore_errors=True)