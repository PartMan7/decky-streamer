import json
import mimetypes
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

SCOPE = "https://www.googleapis.com/auth/youtube"
API = "https://www.googleapis.com/youtube/v3"
IMAGE_EXTS = {".png", ".jpg", ".jpeg"}
SYSTEM_CA = "/etc/ssl/certs/ca-certificates.crt"  # Decky's embedded Python can't find SteamOS's CA bundle
SSL_CONTEXT = ssl.create_default_context(cafile=SYSTEM_CA if Path(SYSTEM_CA).exists() else None)


def _request(url, data=None, headers=None, form=False):
    headers = dict(headers or {})
    if data is not None and form:
        data = urllib.parse.urlencode(data).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    elif data is not None and isinstance(data, dict):
        data = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30, context=SSL_CONTEXT) as resp:
            body = resp.read()
    except urllib.error.HTTPError as e:
        body = e.read()
        try:
            return json.loads(body)
        except ValueError:
            raise RuntimeError(f"HTTP {e.code}: {body[:200]!r}")
    return json.loads(body) if body else {}


def scan_presets(presets_dir: Path):
    if not presets_dir.is_dir():
        return []
    images = [p for p in presets_dir.iterdir() if p.suffix.lower() in IMAGE_EXTS]
    return [{"name": p.stem, "image": str(p)} for p in sorted(images, key=lambda p: p.stem.lower())]


def preset_defaults(presets_dir: Path, name: str):
    def read(file):
        path = presets_dir / file
        return path.read_text().strip() if path.is_file() else ""

    template = read("title.txt") or "$TITLE"
    description = read(f"{name}.txt") or read("description.txt")
    return {"title": template.replace("$TITLE", name), "description": description}


class YouTubeClient:
    def __init__(self, presets_dir: Path):
        self.client_file = presets_dir / "youtube_client.json"
        self.token_file = presets_dir / "youtube_token.json"
        self._device_code = None

    def _client(self):
        with open(self.client_file) as f:
            return json.load(f)

    def is_authorized(self):
        return self.token_file.is_file()

    def auth_start(self):
        client = self._client()
        res = _request(
            "https://oauth2.googleapis.com/device/code",
            {"client_id": client["client_id"], "scope": SCOPE},
            form=True,
        )
        if "device_code" not in res:
            raise RuntimeError(res.get("error_description") or res.get("error") or str(res))
        self._device_code = res["device_code"]
        return {
            "user_code": res["user_code"],
            "verification_url": res["verification_url"],
            "interval": res.get("interval", 5),
        }

    def auth_poll(self):
        """Returns 'pending', 'authorized', or raises on failure."""
        client = self._client()
        res = _request(
            "https://oauth2.googleapis.com/token",
            {
                "client_id": client["client_id"],
                "client_secret": client["client_secret"],
                "device_code": self._device_code,
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            },
            form=True,
        )
        error = res.get("error")
        if error in ("authorization_pending", "slow_down"):
            return "pending"
        if error:
            raise RuntimeError(res.get("error_description") or error)
        self.token_file.write_text(json.dumps({"refresh_token": res["refresh_token"]}))
        return "authorized"

    def _access_token(self):
        client = self._client()
        refresh = json.loads(self.token_file.read_text())["refresh_token"]
        res = _request(
            "https://oauth2.googleapis.com/token",
            {
                "client_id": client["client_id"],
                "client_secret": client["client_secret"],
                "refresh_token": refresh,
                "grant_type": "refresh_token",
            },
            form=True,
        )
        if "access_token" not in res:
            raise RuntimeError(res.get("error_description") or res.get("error") or str(res))
        return res["access_token"]

    def end_active_broadcasts(self):
        auth = {"Authorization": f"Bearer {self._access_token()}"}
        active = _request(
            f"{API}/liveBroadcasts?" + urllib.parse.urlencode({"part": "id", "broadcastStatus": "active", "maxResults": 50}),
            headers=auth,
        )
        if "error" in active:
            raise RuntimeError(active["error"].get("message", str(active["error"])))
        for item in active.get("items", []):
            ended = _request(
                f"{API}/liveBroadcasts/transition?" + urllib.parse.urlencode({"id": item["id"], "broadcastStatus": "complete", "part": "status"}),
                b"",
                auth,
            )
            if "error" in ended:
                raise RuntimeError(ended["error"].get("message", str(ended["error"])))

    def create_broadcast(self, stream_key, title, description, image_path=None):
        """Create a broadcast bound to the stream with this key (or the account's first stream, creating one if none).
        Ends any still-active broadcast first so ingest isn't routed to it.
        Auto-starts when ingest begins. Returns (broadcast id, stream key)."""
        self.end_active_broadcasts()
        token = self._access_token()
        auth = {"Authorization": f"Bearer {token}"}

        streams = _request(
            f"{API}/liveStreams?" + urllib.parse.urlencode({"part": "id,cdn", "mine": "true", "maxResults": 50}),
            headers=auth,
        ).get("items", [])
        stream = next((s for s in streams if s["cdn"]["ingestionInfo"]["streamName"] == stream_key), None) or next(iter(streams), None)
        if not stream:
            stream = _request(
                f"{API}/liveStreams?part=snippet,cdn",
                {
                    "snippet": {"title": "Decky"},
                    "cdn": {"frameRate": "variable", "ingestionType": "rtmp", "resolution": "variable"},
                },
                auth,
            )
            if "error" in stream:
                raise RuntimeError(stream["error"].get("message", str(stream["error"])))
        stream_id = stream["id"]
        stream_key = stream["cdn"]["ingestionInfo"]["streamName"]

        broadcast = _request(
            f"{API}/liveBroadcasts?part=snippet,status,contentDetails",
            {
                "snippet": {
                    "title": title[:100],
                    "description": description,
                    "scheduledStartTime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                },
                "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False},
                "contentDetails": {"enableAutoStart": True, "enableAutoStop": True},
            },
            auth,
        )
        if "error" in broadcast:
            raise RuntimeError(broadcast["error"].get("message", str(broadcast["error"])))

        bound = _request(
            f"{API}/liveBroadcasts/bind?" + urllib.parse.urlencode({"id": broadcast["id"], "streamId": stream_id, "part": "id"}),
            b"",
            auth,
        )
        if "error" in bound:
            raise RuntimeError(bound["error"].get("message", str(bound["error"])))

        if image_path:
            mime = mimetypes.guess_type(image_path)[0] or "image/png"
            thumb = _request(
                "https://www.googleapis.com/upload/youtube/v3/thumbnails/set?" + urllib.parse.urlencode({"videoId": broadcast["id"]}),
                Path(image_path).read_bytes(),
                {**auth, "Content-Type": mime},
            )
            if "error" in thumb:
                raise RuntimeError("Thumbnail: " + thumb["error"].get("message", str(thumb["error"])))
        return broadcast["id"], stream_key
