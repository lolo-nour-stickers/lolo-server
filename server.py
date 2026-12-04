import json, os, re, urllib.request, urllib.parse, subprocess, tempfile, threading, time, uuid, glob
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

PORT = int(os.environ.get("PORT", "8080"))
ORIGINS = [o for o in os.environ.get("ALLOW_ORIGIN", "https://lolo-stickers.pages.dev").split(",") if o]
DIR = os.path.join(tempfile.gettempdir(), "lolo-cache"); os.makedirs(DIR, exist_ok=True)
MAXMB = 80; TTL = 1800
LOCK = threading.Semaphore(2)
HOSTS = ("tiktok.com", "youtube.com", "youtu.be", "instagram.com", "facebook.com", "fb.watch", "x.com", "twitter.com", "vm.tiktok.com", "vt.tiktok.com")

def ok_url(u):
    p = urlparse(u)
    h = (p.hostname or "").lower()
    return p.scheme in ("http", "https") and any(h == x or h.endswith("." + x) for x in HOSTS)

def cleanup():
    now = time.time()
    for f in glob.glob(DIR + "/*"):
        if now - os.path.getmtime(f) > TTL:
            try: os.remove(f)
            except OSError: pass


def http_json(u):
    req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
    return json.load(urllib.request.urlopen(req, timeout=20))

def grab(url, vid):
    """Download a direct media URL to DIR/vid.mp4 (max MAXMB)."""
    f = os.path.join(DIR, vid + ".mp4")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    n = 0
    with urllib.request.urlopen(req, timeout=30) as r, open(f, "wb") as o:
        while True:
            c = r.read(65536)
            if not c: break
            n += len(c)
            if n > MAXMB * 1048576: raise ValueError("too big")
            o.write(c)
    return f

def alt_extract(url, vid):
    """Fallbacks that work from datacenter IPs. Returns file path or None."""
    h = (urlparse(url).hostname or "").lower()
    try:
        if "tiktok.com" in h:
            d = http_json("https://www.tikwm.com/api/?url=" + urllib.parse.quote(url, safe=""))["data"]
            return grab(d["play"], vid)
        if h in ("x.com", "twitter.com") or h.endswith(".x.com") or h.endswith(".twitter.com"):
            m = re.search(r"/status/(\d+)", url)
            if m:
                t = http_json("https://api.fxtwitter.com/i/status/" + m.group(1))["tweet"]
                return grab(t["media"]["videos"][0]["url"], vid)
    except Exception:
        return None
    return None

def ytdlp(url, vid, tmpl):
    cmd = ["yt-dlp", "--no-playlist", "--max-filesize", f"{MAXMB}M", "-S", "res:720,ext:mp4:m4a", "--merge-output-format", "mp4",
           "--socket-timeout", "20", "-o", tmpl, url]
    if os.environ.get("COOKIES_FILE"): cmd[1:1] = ["--cookies", os.environ["COOKIES_FILE"]]
    try: subprocess.run(cmd, capture_output=True, text=True, timeout=150)
    except subprocess.TimeoutExpired: pass
    f = os.path.join(DIR, vid + ".mp4")
    return f if os.path.exists(f) else None

def duration(f):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", f], capture_output=True, text=True, timeout=20)
        return float(r.stdout.strip() or 0)
    except Exception: return 0.0

def fetch_video(url, vid):
    tmpl = os.path.join(DIR, vid + ".%(ext)s")
    h = (urlparse(url).hostname or "").lower()
    order = [lambda: alt_extract(url, vid), lambda: ytdlp(url, vid, tmpl)] if "tiktok" in h else [lambda: ytdlp(url, vid, tmpl), lambda: alt_extract(url, vid)]
    for step in order:
        f = step()
        if f: return f
    return None

class H(BaseHTTPRequestHandler):
    def cors(self):
        o = self.headers.get("Origin", "")
        if o in ORIGINS or "*" in ORIGINS or o.startswith("http://localhost"):
            self.send_header("Access-Control-Allow-Origin", o)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Headers", "content-type")
    def out(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.cors()
        self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(b)))
        self.end_headers(); self.wfile.write(b)
    def do_OPTIONS(self):
        self.send_response(204); self.cors(); self.end_headers()
    def do_GET(self):
        p = urlparse(self.path)
        if p.path == "/health": return self.out(200, {"ok": True})
        m = re.fullmatch(r"/api/video/([a-f0-9]{16})", p.path)
        if m:
            f = os.path.join(DIR, m.group(1) + ".mp4")
            if not os.path.exists(f): return self.out(404, {"error": "الفيديو خلص وقته، حمّله تاني"})
            self.send_response(200); self.cors()
            self.send_header("content-type", "video/mp4"); self.send_header("content-length", str(os.path.getsize(f)))
            self.end_headers()
            with open(f, "rb") as fh:
                while True:
                    c = fh.read(65536)
                    if not c: break
                    self.wfile.write(c)
            return
        self.out(404, {"error": "not found"})
    def do_POST(self):
        if urlparse(self.path).path != "/api/load": return self.out(404, {"error": "not found"})
        try: n = int(self.headers.get("content-length", "0")); url = json.loads(self.rfile.read(min(n, 4096)))["url"].strip()
        except Exception: return self.out(400, {"error": "اللينك مش مفهوم"})
        if not ok_url(url): return self.out(400, {"error": "اللينك لازم يكون من تيك توك أو يوتيوب أو انستجرام أو فيسبوك أو X"})
        cleanup()
        if not LOCK.acquire(timeout=60): return self.out(503, {"error": "السيرفر مشغول، جرب كمان شوية"})
        try:
            vid = uuid.uuid4().hex[:16]
            f = fetch_video(url, vid)
            if not f:
                return self.out(422, {"error": "معرفتش أنزّل الفيديو ده (ممكن خاص أو محتاج تسجيل دخول أو الموقع منعه)"})
            self.out(200, {"id": vid, "duration": duration(f), "src": f"/api/video/{vid}"})
        except subprocess.TimeoutExpired:
            self.out(504, {"error": "خد وقت أطول من اللازم"})
        finally:
            LOCK.release()

ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
