"""mee: create vertical captioned clips from videos you are authorized to use."""
import base64, hmac, json, os, re, shutil, subprocess, threading, uuid
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles\nfrom starlette.responses import Response

DATA = Path(os.getenv("MEE_DATA_DIR", "data"))
DATA.mkdir(parents=True, exist_ok=True)
MAX_UPLOAD_MB = int(os.getenv("MEE_MAX_UPLOAD_MB", "500"))
MODEL = os.getenv("WHISPER_MODEL", "base")
app = FastAPI(title="mee")
ACCESS_PASSWORD = os.getenv("MEE_ACCESS_PASSWORD", "")

@app.middleware("http")
async def protect_preview(request, call_next):
    if request.url.path == "/api/health":
        return await call_next(request)
    if not ACCESS_PASSWORD:
        return Response("mee is locked until MEE_ACCESS_PASSWORD is configured.", status_code=503)
    header = request.headers.get("authorization", "")
    try:
        scheme, encoded = header.split(" ", 1)
        username, password = base64.b64decode(encoded).decode().split(":", 1)
    except Exception:
        scheme, username, password = "", "", ""
    if scheme.lower() != "basic" or username != "mee" or not hmac.compare_digest(password, ACCESS_PASSWORD):
        return Response("Authentication required", status_code=401,
                        headers={"WWW-Authenticate": 'Basic realm="mee private preview"'})
    return await call_next(request)

JOBS = {}

def run_cmd(args, cwd=None):
    p = subprocess.run(args, cwd=cwd, capture_output=True, text=True)
    if p.returncode:
        raise RuntimeError((p.stderr or "Command failed")[-1200:])
    return p.stdout

def video_duration(path):
    return float(run_cmd(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)]).strip())

def save_job(job):
    (DATA / job["id"] / "job.json").write_text(json.dumps(job))

def download_video(url, folder):
    import yt_dlp
    opts = {"format": "bv*[height<=1080]+ba/b", "merge_output_format": "mp4",
            "noplaylist": True, "outtmpl": str(folder / "source.%(ext)s"), "quiet": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    candidate = folder / "source.mp4"
    if not candidate.exists():
        matches = list(folder.glob("source.*"))
        if not matches: raise RuntimeError("The video download did not produce a file.")
        candidate = matches[0]
    return candidate, info.get("title", "Video")

def transcribe(path):
    from faster_whisper import WhisperModel
    model = WhisperModel(MODEL, compute_type="int8")
    segments, words = [], []
    result, _ = model.transcribe(str(path), word_timestamps=True, vad_filter=True)
    for seg in result:
        segments.append({"start": seg.start, "end": seg.end, "text": seg.text.strip()})
        words.extend({"word": w.word.strip(), "start": w.start, "end": w.end} for w in (seg.words or []))
    return segments, words

HOOK = re.compile(r"^(how|why|what|stop|never|here'?s|the secret|nobody|most people|if you|you need|don't|this is)\b", re.I)
POWER = re.compile(r"\b(secret|mistake|free|best|biggest|worst|never|always|million|money|easy|simple|truth|wrong|actually|changed|incredible|insane)\b", re.I)

def score(text, seconds):
    points = 35
    points += 18 if HOOK.search(text.strip()) else 0
    points += 8 if "?" in text else 0
    points += min(15, 4 * len(POWER.findall(text)))
    points += min(8, len(re.findall(r"\d", text)) * 2)
    rate = len(text.split()) / max(seconds, 1)
    points += 10 if 2 <= rate <= 3.6 else (-8 if rate < 1.2 else 3)
    return max(5, min(99, int(points)))

def select_clips(segments, count, low, high, total):
    candidates = []
    for i, first in enumerate(segments):
        j = i
        while j + 1 < len(segments) and segments[j]["end"] - first["start"] < low:
            j += 1
        end = segments[j]["end"]
        if end - first["start"] < low * .6: continue
        end = min(end, first["start"] + high, total)
        text = " ".join(s["text"] for s in segments[i:j+1])
        candidates.append({"start": max(0, first["start"]-.15), "end": min(total, end+.25),
                           "text": text, "score": score(text, end-first["start"])})
    candidates.sort(key=lambda x: x["score"], reverse=True)
    chosen = []
    for item in candidates:
        if all(item["end"] <= x["start"] or item["start"] >= x["end"] for x in chosen):
            chosen.append(item)
        if len(chosen) >= count: break
    chosen.sort(key=lambda x: x["start"])
    for item in chosen:
        sentence = re.split(r"(?<=[.?!])\s", item["text"].strip())[0]
        item["title"] = sentence[:62] + ("…" if len(sentence) > 62 else "")
    return chosen

def ass_timestamp(value):
    h, rem = divmod(value, 3600); m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"

def write_captions(words, start, end, path):
    selected = [w for w in words if w["start"] >= start-.05 and w["end"] <= end+.05]
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,OutlineColour,BackColour,Bold,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV
Style: Default,DejaVu Sans,72,&H00FFFFFF,&H00000000,&H64000000,1,1,6,2,2,60,60,420

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    lines = []
    for i in range(0, len(selected), 3):
        group = selected[i:i+3]
        a = max(0, group[0]["start"]-start)
        b = max(a+.1, (selected[i+3]["start"] if i+3 < len(selected) else group[-1]["end"])-start)
        words_text = " ".join(w["word"] for w in group).upper().replace("{", "").replace("}", "")
        lines.append(f"Dialogue: 0,{ass_timestamp(a)},{ass_timestamp(b)},Default,,0,0,0,,{words_text}")
    path.write_text(header + "\n".join(lines) + "\n")

def make_clip(source, item, output, layout, captions, words, folder):
    source = Path(source).resolve()
    if layout == "blur":
        vf = "split[a][b];[a]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=30:5[bg];[b]scale=1080:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2"
    else:
        vf = "crop='min(iw,ih*9/16)':ih,scale=1080:1920"
    if captions and words:
        ass = folder / (output.stem + ".ass")
        write_captions(words, item["start"], item["end"], ass)
        vf += f",ass={ass.name}"
    temp = folder / (output.stem + ".tmp.mp4")
    run_cmd(["ffmpeg", "-y", "-v", "error", "-ss", f"{item['start']:.2f}", "-i", str(source),
             "-t", f"{item['end']-item['start']:.2f}", "-vf", vf, "-c:v", "libx264",
             "-crf", "20", "-preset", "veryfast", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", temp.name], cwd=folder)
    temp.replace(output)

def process(job, url, source, options):
    folder = DATA / job["id"]
    try:
        title = "Uploaded video"
        if url:
            job.update(status="Downloading video", progress=5); save_job(job)
            source, title = download_video(url, folder)
        total = video_duration(source)
        job.update(title=title, status="Transcribing speech", progress=30); save_job(job)
        segments, words = transcribe(source)
        if not segments: raise RuntimeError("No speech was detected in this video.")
        job.update(status="Finding highlights", progress=60); save_job(job)
        clips = select_clips(segments, options["count"], options["low"], options["high"], total)
        results = []
        for index, item in enumerate(clips, 1):
            make_clip(source, item, folder / f"clip{index}.mp4", options["layout"], options["captions"], words, folder)
            results.append({"file": f"/files/{job['id']}/clip{index}.mp4", **item})
            job.update(progress=60 + int(38*index/max(1,len(clips))), clips=results); save_job(job)
        job.update(status="Complete", progress=100, done=True, clips=results); save_job(job)
    except Exception as exc:
        job.update(status="Failed", error=str(exc), done=True); save_job(job)

@app.post("/api/jobs")
async def create_job(url: str = Form(""), file: UploadFile | None = File(None),
                     clips: int = Form(5), min_len: int = Form(20), max_len: int = Form(55),
                     mode: str = Form("crop"), captions: bool = Form(True), rights: bool = Form(False)):
    if not rights: raise HTTPException(400, "Please confirm you own this video or have permission to use it.")
    if not url and not file: raise HTTPException(400, "Add a YouTube URL or upload a video.")
    if url:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise HTTPException(400, "Enter a valid http(s) video URL.")
    if mode not in ("crop", "blur"): raise HTTPException(400, "Invalid layout option.")
    folder_id = uuid.uuid4().hex
    folder = DATA / folder_id; folder.mkdir(parents=True)
    source = None
    if file:
        if file.size and file.size > MAX_UPLOAD_MB * 1024 * 1024:
            raise HTTPException(413, f"Upload exceeds the {MAX_UPLOAD_MB} MB limit.")
        suffix = Path(file.filename or "upload.mp4").suffix[:10] or ".mp4"
        source = folder / ("upload" + suffix)
        with source.open("wb") as target:
            shutil.copyfileobj(file.file, target)
    job = {"id": folder_id, "status": "Queued", "progress": 0, "done": False, "clips": []}
    JOBS[folder_id] = job; save_job(job)
    options = {"count": max(1, min(100, clips)), "low": max(8, min_len),
               "high": max(max_len, min_len+1), "layout": mode, "captions": captions}
    threading.Thread(target=process, args=(job, url, source, options), daemon=True).start()
    return {"id": folder_id}

@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    if job_id in JOBS: return JOBS[job_id]
    path = DATA / job_id / "job.json"
    if path.exists(): return json.loads(path.read_text())
    raise HTTPException(404, "Job not found")

@app.get("/api/health")
def health():
    def available(module):
        try: __import__(module); return True
        except Exception: return False
    return {"ffmpeg": bool(shutil.which("ffmpeg")), "yt_dlp": available("yt_dlp"),
            "faster_whisper": available("faster_whisper")}

@app.get("/files/{job_id}/{name}")
def get_file(job_id: str, name: str):
    path = (DATA / job_id / name).resolve()
    if not re.fullmatch(r"clip\d+\.mp4", name) or DATA.resolve() not in path.parents or not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="video/mp4", filename=f"mee-{name}")

@app.get("/")
def home():
    return FileResponse("static/index.html")

app.mount("/static", StaticFiles(directory="static"), name="static")
