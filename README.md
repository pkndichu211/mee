# mee

mee turns long videos into short vertical clips with automatically generated captions.

## Features
- Accepts a YouTube video URL or a video uploaded from your device.
- Transcribes speech with Faster-Whisper.
- Ranks candidate moments using a transcript-based heuristic.
- Exports vertical 9:16 MP4 clips with optional burned-in captions.
- Adds no mee watermark to exported clips.

## Run locally
Install FFmpeg first, then:

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app:app --reload
```

Open http://127.0.0.1:8000. The first real transcription downloads the selected Whisper model.

## Configuration
- `WHISPER_MODEL`: Whisper model name (default: `base`).
- `MEE_DATA_DIR`: job/output directory (default: `data`).
- `MEE_MAX_UPLOAD_MB`: maximum uploaded file size (default: 500).

## Important deployment and rights notes
This is an early-stage application, not a production multi-user service. Before exposing it publicly, add authentication, per-user job isolation, request rate limits, storage quotas and cleanup, a durable job queue, and monitoring. Video processing consumes significant CPU, RAM, disk and bandwidth; there is no truly unlimited processing tier.

Only process videos you own or have permission to download, edit and republish. A YouTube URL may fail when a video is unavailable or YouTube changes its delivery requirements. A URL fetch does not grant copyright permission or override YouTube's terms. Uploading a permitted source file is the fallback when URL retrieval is unavailable.
