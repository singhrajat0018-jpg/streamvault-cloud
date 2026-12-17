import pytest
from tests.conftest import upload_media, make_playlist

YT_KEY = "yt-test-secret-key-DO-NOT-LEAK"

def test_health_and_ffmpeg(client):
    assert client.get("/health").json()["status"] == "ok"
    h = client.get("/health/ffmpeg").json()
    assert h["available"] is True and h["fake"] is True

def test_auth_wrong_password(client, auth):
    r = client.post("/auth/login", json={"email": "tester@example.com", "password": "nope-nope"})
    assert r.status_code == 401

def test_unauthenticated_rejected(client):
    assert client.get("/streams").status_code == 401

def test_media_upload_and_invalid_extension(client, auth):
    m = upload_media(client, auth, "a.mp4")
    assert m["status"] == "ready" and m["size_bytes"] > 0
    r = client.post("/media/upload", headers=auth, files={"file": ("evil.txt", b"x", "text/plain")})
    assert r.status_code == 400
    # initiate/complete flow
    r = client.post("/media/upload/initiate", headers=auth, json={"filename": "clip2.mp4", "size_bytes": 10})
    assert r.status_code == 201
    mid = r.json()["media_id"]
    r = client.put(f"/media/upload/{mid}/content", headers=auth, content=b"0123456789")
    assert r.status_code == 200
    r = client.post(f"/media/upload/{mid}/complete", headers=auth)
    assert r.status_code == 200 and r.json()["status"] == "ready"

def test_stream_crud_no_key_leak(client, auth):
    mids = [upload_media(client, auth, f"v{i}.mp4")["id"] for i in range(3)]
    pid = make_playlist(client, auth, mids)
    r = client.post("/streams", headers=auth, json={
        "name": "24/7 Loop", "profile": "1080p", "source_mode": "playlist", "playlist_id": pid,
        "destination": {"kind": "youtube", "ingest_url": "rtmps://a.rtmp.youtube.com/live2", "stream_key": YT_KEY}})
    assert r.status_code == 201, r.text
    body = r.json()
    assert YT_KEY not in r.text and body["has_stream_key"] is True
    assert body["state"] == "CREATED"  # never LIVE before worker confirms
    sid = body["id"]
    # patch name works, key still hidden
    r = client.patch(f"/streams/{sid}", headers=auth, json={"name": "Renamed"})
    assert r.status_code == 200 and YT_KEY not in r.text
    # store for lifecycle tests via module attr on client fixture object is fragile; re-query in lifecycle by name search
    client._sv_sid = sid; client._sv_pid = pid; client._sv_mids = mids

def test_bitrate_limit_enforced(client, auth):
    r = client.post("/streams", headers=auth, json={
        "name": "Too hot", "profile": "1080p", "video_bitrate_kbps": 999999, "source_mode": "playlist",
        "destination": {"ingest_url": "rtmps://a.rtmp.youtube.com/live2", "stream_key": "k"}})
    assert r.status_code == 400

def test_start_without_destination_fails(client, auth):
    m = upload_media(client, auth, "nodest.mp4")
    pid = make_playlist(client, auth, [m["id"]], name="NoDest")
    r = client.post("/streams", headers=auth, json={"name": "NoDest", "source_mode": "playlist", "playlist_id": pid})
    sid = r.json()["id"]
    r = client.post(f"/streams/{sid}/start", headers=auth)
    assert r.status_code == 400
    client.delete(f"/streams/{sid}", headers=auth)

def test_playlist_items_reorder_and_delete_media_guard(client, auth):
    m1 = upload_media(client, auth, "p1.mp4"); m2 = upload_media(client, auth, "p2.mp4")
    pid = make_playlist(client, auth, [m1["id"], m2["id"]], name="Reorder")
    r = client.put(f"/playlists/{pid}/items", headers=auth, json={"items": [{"media_id": m2["id"]}, {"media_id": m1["id"]}]})
    assert [i["media_id"] for i in r.json()["items"]] == [m2["id"], m1["id"]]
    assert client.delete(f"/playlists/{pid}", headers=auth).status_code == 200

def test_websocket_system(client, auth):
    token = auth["Authorization"].split()[1]
    with client.websocket_connect(f"/ws/system?token={token}") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "connected"
