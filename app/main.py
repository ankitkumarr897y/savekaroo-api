"""SaveKaroo backend — temporary free hosting (Render) ke liye.
Public video only. Private/login content kabhi nahi.
File server par save nahi rehti: download ke baad delete.
"""
import os, re, uuid, time, shutil, tempfile
from urllib.parse import urlparse
from collections import defaultdict

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, FileResponse
from starlette.background import BackgroundTask
import yt_dlp

ALLOWED_ORIGINS = [
    "https://savekaroo.pages.dev",
]
ALLOWED_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be",
    "instagram.com", "www.instagram.com",
    "facebook.com", "www.facebook.com", "m.facebook.com", "fb.watch",
    "x.com", "www.x.com", "twitter.com", "www.twitter.com",
    "linkedin.com", "www.linkedin.com",
    "tiktok.com", "www.tiktok.com", "vm.tiktok.com", "vt.tiktok.com",
    "snapchat.com", "www.snapchat.com",
    "pinterest.com", "www.pinterest.com", "pin.it",
    "reddit.com", "www.reddit.com", "old.reddit.com", "v.redd.it",
    "threads.net", "www.threads.net", "threads.com", "www.threads.com",
    "vimeo.com", "www.vimeo.com",
    "dailymotion.com", "www.dailymotion.com", "dai.ly",
    "t.me", "telegram.me",
    "sharechat.com", "www.sharechat.com",
    "mojapp.in", "www.mojapp.in",
    "joshapp.in", "www.joshapp.in",
}
MAX_DURATION = 25 * 60          # 25 minute
MAX_FILESIZE = 1024 * 1024 * 1024  # 1 GB
RATE_LIMIT = 10                 # ek IP, ek ghante me
_hits = defaultdict(list)

app = FastAPI(title="SaveKaroo API", docs_url=None, redoc_url=None)
app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)

def check_url(url: str):
    try:
        p = urlparse(url.strip())
    except Exception:
        return None
    if p.scheme not in ("http", "https"):
        return None
    host = (p.hostname or "").lower()
    if host not in ALLOWED_HOSTS:
        return None
    return url.strip()

def rate_ok(ip: str) -> bool:
    now = time.time()
    _hits[ip] = [t for t in _hits[ip] if now - t < 3600]
    if len(_hits[ip]) >= RATE_LIMIT:
        return False
    _hits[ip].append(now)
    return True

def base_opts():
    return {
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "socket_timeout": 30, "retries": 2,
        "max_filesize": MAX_FILESIZE,
        "extractor_args": {"youtube": {"player_client": ["android_vr", "tv", "web_safari", "web"]}},
    }

@app.get("/")
def home():
    return {"service": "SaveKaroo API", "status": "ok"}

@app.get("/health")
def health():
    return {"status": "ok"}

@app.post("/api/info")
async def info(request: Request):
    ip = request.client.host if request.client else "unknown"
    if not rate_ok(ip):
        return JSONResponse({"error": "Bahut zyada try ho gaya. Ek ghante baad phir try karo."}, status_code=429)
    body = await request.json()
    url = check_url(str(body.get("url", "")))
    if not url:
        return JSONResponse({"error": "Ye link supported platform ka nahi lag raha. Public video ka sahi link paste karo."}, status_code=400)
    try:
        with yt_dlp.YoutubeDL(base_opts()) as ydl:
            data = ydl.extract_info(url, download=False)
    except Exception as e:
        detail = str(e)[:300]
        return JSONResponse({"error": "Is link se video nahi mila. Video public hai ya nahi, check karo. Kuch platform server ko block bhi kar dete hain.", "detail": detail}, status_code=422)
    duration = data.get("duration") or 0
    if duration and duration > MAX_DURATION:
        return JSONResponse({"error": "Video 25 minute se bada hai. Chhota video try karo."}, status_code=422)
    heights = sorted({f.get("height") for f in data.get("formats", []) if f.get("height")}, reverse=True)
    return {
        "title": data.get("title") or "Video",
        "duration": duration,
        "thumbnail": data.get("thumbnail"),
        "qualities": ["original"] + [str(h) for h in heights[:6]] + ["audio"],
    }

@app.post("/api/download")
async def download(request: Request):
    ip = request.client.host if request.client else "unknown"
    if not rate_ok(ip):
        return JSONResponse({"error": "Bahut zyada try ho gaya. Ek ghante baad phir try karo."}, status_code=429)
    body = await request.json()
    url = check_url(str(body.get("url", "")))
    quality = str(body.get("quality", "original"))
    if not url:
        return JSONResponse({"error": "Ye link supported platform ka nahi lag raha."}, status_code=400)
    if quality == "audio":
        fmt = "bestaudio/best"
    elif quality.isdigit():
        fmt = f"bestvideo[height<={quality}]+bestaudio/best[height<={quality}]/best"
    else:
        fmt = "bestvideo+bestaudio/best"
    tmp = tempfile.mkdtemp(prefix="savekaroo-")
    opts = base_opts()
    opts.update({
        "format": fmt,
        "outtmpl": os.path.join(tmp, "%(title).80s.%(ext)s"),
        "merge_output_format": "mp4",
        "match_filter": yt_dlp.utils.match_filter_func(f"duration <= {MAX_DURATION}"),
    })
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            data = ydl.extract_info(url, download=True)
            path = ydl.prepare_filename(data)
            if not os.path.exists(path):
                files = [os.path.join(tmp, f) for f in os.listdir(tmp)]
                if not files:
                    raise FileNotFoundError
                path = max(files, key=os.path.getsize)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        return JSONResponse({"error": "Download nahi ho paya. Video public hai ya nahi check karo, ya dusra link try karo."}, status_code=422)
    safe_name = re.sub(r"[^\w\-. ]+", "", os.path.basename(path)).strip() or "savekaroo-video.mp4"
    return FileResponse(
        path, filename=safe_name, media_type="application/octet-stream",
        background=BackgroundTask(shutil.rmtree, tmp, ignore_errors=True),
    )
