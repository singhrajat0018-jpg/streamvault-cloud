import os, tempfile
_tmp = tempfile.mkdtemp(prefix="sv-test-")
os.environ["STREAMVAULT_FAKE_FFMPEG"] = "1"
os.environ["STREAMVAULT_DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["STREAMVAULT_LOCAL_STORAGE_DIR"] = f"{_tmp}/media"
os.environ["STREAMVAULT_EMBEDDED_WORKER"] = "0"   # tests drive supervisor explicitly
os.environ["STREAMVAULT_SECRET_KEY"] = "test-secret-key-for-pytest-only"

import pytest
from fastapi.testclient import TestClient

@pytest.fixture(scope="session")
def client():
    from app.main import app
    with TestClient(app) as c:
        yield c

@pytest.fixture(scope="session")
def auth(client):
    r = client.post("/auth/register", json={"email": "tester@example.com", "password": "password123", "display_name": "Tester"})
    assert r.status_code == 201, r.text
    token = r.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}

def upload_media(client, auth, name="clip.mp4", data=b"\x00\x00\x00\x18ftypmp42fake"):
    r = client.post("/media/upload", headers=auth, files={"file": (name, data, "video/mp4")})
    assert r.status_code == 201, r.text
    return r.json()

def make_playlist(client, auth, media_ids, name="Main loop"):
    r = client.post("/playlists", headers=auth, json={"name": name, "loop": True})
    assert r.status_code == 201, r.text
    pid = r.json()["id"]
    r = client.put(f"/playlists/{pid}/items", headers=auth, json={"items": [{"media_id": m} for m in media_ids]})
    assert r.status_code == 200, r.text
    return pid

def wait_state(client, auth, sid, states, timeout=8):
    import time
    end = time.time() + timeout
    last = None
    while time.time() < end:
        r = client.get(f"/streams/{sid}", headers=auth)
        last = r.json()
        if last["state"] in states: return last
        time.sleep(0.2)
    raise AssertionError(f"stream never reached {states}; last={last}")
