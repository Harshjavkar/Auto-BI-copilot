from app.services.profiler import Profiler, PiiHint, _PII_SAMPLE, _PII_RATIO
from app.schemas.profile import QualityIssueCode, Severity
import json
import os
import io
from fastapi.testclient import TestClient
from app.main import create_app
from app.core import config as config_module
from app.core import db as db_module
from app.core.config import Settings

# Create temp dir
tmp_dir = "C:\\tmp\\phase2a_test"
os.makedirs(tmp_dir, exist_ok=True)
tmp_path = type('P', (), {'__truediv__': lambda s, o: os.path.join(s, o)})()

settings = Settings(DATA_DIR=tmp_dir + "\\data")
config_module.get_settings.cache_clear()
config_module.settings = settings
db_module.reset_session_factory(settings)

app = create_app(settings)
client = TestClient(app)

# Upload a CSV with a "category" column
header = ["id", "category"]
rows = [
    [1, "Mumbai"],
    [2, "mumbai "],
    [3, "Delhi"],
    [4, "Chennai"],
    [5, "mumbai"],
]
buf = io.StringIO()
buf.write(",".join(header) + "\n")
for row in rows:
    buf.write(",".join(str(v) for v in row) + "\n")
data = buf.getvalue().encode()

r = client.post("/api/datasets", files={"file": ("test.csv", data, "text/csv")})
dataset_id = r.json()["id"]
print(f"Dataset ID: {dataset_id}")

# Get profile
profile = client.get(f"/api/datasets/{dataset_id}/profile").json()
print(f"Quality score: {profile['quality_score']}")

# Find PII_DETECTED issues
for table in profile["tables"]:
    for col in table["columns"]:
        for issue in col.get("issues", []):
            if issue["code"] == "PII_DETECTED":
                print(f"PII_DETECTED in column '{col['name']}': {issue['message']}")
                print(f"  pii_hint: {col['pii_hint']}")
                print(f"  top_values: {col['top_values']}")

# Also check table-level issues
for table in profile["tables"]:
    for issue in table.get("issues", []):
        if issue["code"] == "PII_DETECTED":
            print(f"PII_DETECTED at table level: {issue['message']}")
