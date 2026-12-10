#!/usr/bin/env python3
"""Build static videos under 2 GB or render and merge background chunks."""
import argparse
import json
import math
import os
import random
import subprocess
from pathlib import Path

FPS = 24
CHUNK = 600 * FPS
COVER = 3 * FPS
SIZES = {"360p": (640, 360), "480p": (854, 480), "720p": (1280, 720), "1080p": (1920, 1080)}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}

def run(args):
    subprocess.run([str(x) for x in args], check=True)

def ff(*args):
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *args])

def probe(path):
    return json.loads(subprocess.check_output(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)], text=True))

def duration(info, kind):
    stream = next(s for s in info["streams"] if s["codec_type"] == kind and not s.get("disposition", {}).get("attached_pic", 0))
    for v in (stream.get("duration"), info["format"].get("duration")):
        try:
            d = float(v)
            if math.isfinite(d) and d > 0:
                return d
        except (ValueError, TypeError):
            pass
    raise ValueError("Cannot determine media duration")

def latest(exts):
    files = [p for p in Path(".").iterdir() if p.is_file() and p.suffix.lower() in exts]
    if not files:
        raise ValueError("No matching input file in repository root")
    def key(p):
        stamp = subprocess.check_output(["git", "log", "-1", "--format=%ct", "--", p.name], text=True).strip()
        return int(stamp or "0"), p.name
    return max(files, key=key)

def download(url, path):
    if not url.lower().startswith("https://"):
        raise ValueError("Use a direct HTTPS media URL")
    run(["curl", "--fail", "--location", "--silent", "--show-error", "--retry", "3",
         "--retry-all-errors", "--connect-timeout", "20", "--max-time", "3600",
         "--proto", "=https", "--proto-redir", "=https", "--output", path, url])
    if not Path(path).stat().st_size:
        raise ValueError("Empty media download")

def prepare():
    Path("story-media").mkdir(exist_ok=True)
    Path("story-audio").mkdir(exist_ok=True)
    Path("story-background").mkdir(exist_ok=True)
    image = latest(IMAGE_EXT)
    print("Selected cover:", image.name, flush=True)
    ff("-i", image, "-map", "0:v:0", "-frames:v", "1", "-threads", "2", "story-media/cover.png")
    url = os.environ.get("AUDIO_URL", "").strip()
    audio = Path("input-audio") if url else latest(AUDIO_EXT)
    if url:
        download(url, audio)
    source_duration = duration(probe(audio), "audio")
    if source_duration <= 1:
        raise ValueError("Audio must be longer than one second")
    # Decode and encode narration once, rather than independently per chunk.
    ff("-xerror", "-i", audio, "-map", "0:a:0", "-vn", "-c:a", "aac", "-b:a", "192k",
       "-ar", "48000", "-movflags", "+faststart", "story-audio/narration.m4a")
    audio_duration = duration(probe("story-audio/narration.m4a"), "audio")
    if abs(audio_duration - source_duration) > max(2.0, source_duration * 0.001):
        raise ValueError("Decoded audio duration differs unexpectedly from source")
    frames = math.ceil(audio_duration * FPS)
    count = math.ceil(frames / CHUNK)
    if count > 256:
        raise ValueError("GitHub matrix limit: 256 ten-minute chunks (42h40m)")
    width, height = SIZES[os.environ["RESOLUTION"]]
    rate = int(os.environ["VIDEO_BITRATE"])
    if rate not in (500, 1000, 2000, 4000):
        raise ValueError("Invalid bitrate")
    mode = os.environ.get("VIDEO_MODE", "background")
    if mode not in ("background", "static"):
        raise ValueError("Invalid video mode")
    has_background = mode == "background" and frames > COVER * 2
    bg_duration = 0.0
    if has_background:
        urls = list(dict.fromkeys(line.strip() for line in Path("background_videos.txt").read_text(encoding="utf-8-sig").splitlines() if line.strip() and not line.lstrip().startswith("#")))
        if not urls:
            raise ValueError("background_videos.txt is empty; add direct video links or choose static mode")
        random.SystemRandom().shuffle(urls)
        for i, candidate in enumerate(urls, 1):
            try:
                print(f"Trying background candidate {i}/{len(urls)}", flush=True)
                download(candidate, "background-source")
                src = probe("background-source")
                v = next(s for s in src["streams"] if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic", 0))
                ff("-fflags", "+genpts", "-i", "background-source", "-map", "0:" + str(v["index"]),
                   "-an", "-sn", "-dn", "-c:v", "copy", "-avoid_negative_ts", "make_zero", "story-background/background.mkv")
                bg_duration = duration(probe("story-background/background.mkv"), "video")
                if bg_duration <= 1:
                    raise ValueError("Background too short")
                ff("-xerror", "-i", "story-background/background.mkv", "-map", "0:v:0", "-an", "-f", "null", "-")
                print(f"Selected one background: {bg_duration:.3f} seconds", flush=True)
                break
            except (ValueError, StopIteration, OSError, subprocess.CalledProcessError) as exc:
                print(f"Background candidate rejected ({type(exc).__name__})", flush=True)
                bg_duration = 0.0
            finally:
                Path("background-source").unlink(missing_ok=True)
        if bg_duration <= 0:
            raise ValueError("All background URLs failed or were invalid video files")
    meta = dict(frames=frames, count=count, audio_duration=audio_duration, width=width, height=height,
                rate=rate, has_background=has_background, bg_duration=bg_duration)
    Path("story-media/metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    matrix = {"include": [{"id": f"{i:03d}"} for i in range(1, count + 1)]}
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
        f.write("matrix=" + json.dumps(matrix, separators=(",", ":")) + "\n")
        f.write("has_background=" + str(has_background).lower() + "\n")
    print(f"Narration: {audio_duration:.3f}s; chunks: {count}; output frames: {frames}", flush=True)

def metadata():
    return json.loads(Path("story-media/metadata.json").read_text(encoding="utf-8"))

def verify_frames(path, expected):
    v = next(s for s in probe(path)["streams"] if s["codec_type"] == "video")
    actual = int(v["nb_frames"])
    if actual != expected:
        raise ValueError(f"{path}: expected {expected} frames, got {actual}")

def concat(paths, counts, list_path):
    with open(list_path, "w", encoding="utf-8") as f:
        for p, n in zip(paths, counts):
            # Generated filenames contain no apostrophes or untrusted text.
            f.write(f"file '{Path(p).resolve()}'\nduration {n / FPS:.9f}\n")

def render(chunk_id):
    m = metadata()
    index = int(chunk_id) - 1
    if not 0 <= index < m["count"]:
        raise ValueError("Invalid chunk index")
    start = index * CHUNK
    end = min(start + CHUNK, m["frames"])
    width, height, rate = m["width"], m["height"], m["rate"]
    vf = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps={FPS},format=yuv420p"
    options = ["-map", "0:v:0", "-an", "-sn", "-dn", "-filter_threads", "2", "-vf", vf,
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-maxrate", f"{rate}k",
               "-bufsize", f"{rate*2}k", "-g", str(FPS*2), "-sc_threshold", "0", "-threads", "2",
               "-video_track_timescale", "24000"]
    segments = []
    if not m["has_background"]:
        segments.append(("cover", start, end))
    else:
        for kind, a, b in (("cover", 0, COVER), ("background", COVER, m["frames"]-COVER),
                           ("cover", m["frames"]-COVER, m["frames"])):
            lo, hi = max(start, a), min(end, b)
            if hi > lo:
                segments.append((kind, lo, hi))
    paths, counts = [], []
    for i, (kind, a, b) in enumerate(segments):
        n = b - a
        p = f"part-{i}.mp4"
        if kind == "cover":
            inputs = ["-loop", "1", "-framerate", str(FPS), "-i", "story-media/cover.png"]
        else:
            # Keep one continuous background timeline across all 10-minute jobs.
            seek = ((a - COVER) / FPS) % m["bg_duration"]
            inputs = ["-stream_loop", "-1", "-ss", f"{seek:.9f}", "-i", "story-background/background.mkv"]
        ff(*inputs, *options, "-frames:v", str(n), p)
        verify_frames(p, n)
        paths.append(p)
        counts.append(n)
    out = f"video-{chunk_id}.mp4"
    if len(paths) == 1:
        Path(paths[0]).replace(out)
    else:
        concat(paths, counts, "parts.txt")
        ff("-f", "concat", "-safe", "0", "-i", "parts.txt", "-map", "0:v:0", "-c", "copy", "-video_track_timescale", "24000", out)
    verify_frames(out, end-start)
    print(f"Rendered chunk {chunk_id}: {end-start} frames", flush=True)

def merge(out):
    m = metadata()
    paths = [Path("rendered") / f"video-{i:03d}.mp4" for i in range(1, m["count"]+1)]
    if set(Path("rendered").glob("video-*.mp4")) != set(paths):
        raise ValueError("Rendered chunk set does not match expected matrix")
    counts = [min(CHUNK, m["frames"] - i*CHUNK) for i in range(m["count"])]
    for p, n in zip(paths, counts):
        verify_frames(p, n)
    concat(paths, counts, "concat-list.txt")
    # Mux full narration in the same pass as concatenating video; no second video encode.
    ff("-f", "concat", "-safe", "0", "-i", "concat-list.txt", "-i", "story-audio/narration.m4a",
       "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-video_track_timescale", "24000",
       "-movflags", "+faststart", out)
    verify_frames(out, m["frames"])
    info = probe(out)
    actual_audio = duration(info, "audio")
    actual_video = duration(info, "video")
    if abs(actual_audio-m["audio_duration"]) > 0.10 or abs(actual_video-m["frames"]/FPS) > 0.10 or abs(actual_video-actual_audio) > 0.15:
        raise ValueError(f"Duration mismatch: video {actual_video:.3f}s, audio {actual_audio:.3f}s, expected {m['audio_duration']:.3f}s")
    Path("output-info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    print(f"Final video: {actual_video:.3f}s, narration: {actual_audio:.3f}s", flush=True)


# Decimal bytes: keep the delivered MP4 below 2 GB, including container overhead.
STATIC_MAX_BYTES = 2_000_000_000
STATIC_TARGET_BYTES = 1_800_000_000

def static_rates(seconds, requested_kbps):
    # Reserve 10% for AAC variation, MP4 metadata and loop boundaries.
    total_bps = int(STATIC_TARGET_BYTES * 8 / seconds)
    if total_bps < 56_000:
        raise ValueError("Narration is too long for the 2 GB static-video limit")
    audio_bps = min(192_000, total_bps - 8_000)
    video_bps = min(requested_kbps * 1000, total_bps - audio_bps)
    return video_bps, audio_bps

def verify_static(out, seconds):
    size = Path(out).stat().st_size
    if size > STATIC_MAX_BYTES:
        raise ValueError(f"Static video is {size:,} bytes; maximum is {STATIC_MAX_BYTES:,}. Nothing will be uploaded.")
    info = probe(out)
    actual_audio = duration(info, "audio")
    actual_video = duration(info, "video")
    if abs(actual_audio - seconds) > 0.15 or abs(actual_video - seconds) > 0.15:
        raise ValueError(f"Duration mismatch: video {actual_video:.3f}s, audio {actual_audio:.3f}s, expected {seconds:.3f}s")
    Path("output-info.json").write_text(json.dumps(info, indent=2), encoding="utf-8")
    print(f"Static video: {size / 1e9:.3f} GB; duration: {actual_audio:.3f}s; limit: 2 GB", flush=True)

def static_video(out):
    Path("story-media").mkdir(exist_ok=True)
    image = latest(IMAGE_EXT)
    url = os.environ.get("AUDIO_URL", "").strip()
    audio = Path("input-audio") if url else latest(AUDIO_EXT)
    if url:
        download(url, audio)
    seconds = duration(probe(audio), "audio")
    if seconds <= 1:
        raise ValueError("Audio must be longer than one second")
    width, height = SIZES[os.environ["RESOLUTION"]]
    requested = int(os.environ["VIDEO_BITRATE"])
    if requested not in (500, 1000, 2000, 4000):
        raise ValueError("Invalid bitrate")
    video_bps, audio_bps = static_rates(seconds, requested)
    print(f"Static cover: {image.name}; duration: {seconds:.3f}s; video cap: {video_bps} bps; audio: {audio_bps} bps", flush=True)
    # Encode at most one minute of identical frames, then repeat compressed packets.
    # Preserve the usual 24 fps and full narration without a matrix or chunk artifacts.
    loop_frames = min(60 * FPS, math.ceil(seconds * FPS))
    vf = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,format=yuv420p"
    ff("-loop", "1", "-framerate", str(FPS), "-i", image,
       "-map", "0:v:0", "-an", "-filter_threads", "2", "-vf", vf,
       "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage",
       "-crf", "23", "-maxrate", str(video_bps), "-bufsize", str(video_bps * 2),
       "-g", str(loop_frames), "-sc_threshold", "0", "-bf", "0", "-threads", "2",
       "-frames:v", str(loop_frames), "-video_track_timescale", "24000",
       "story-media/static-loop.mp4")
    ff("-xerror", "-stream_loop", "-1", "-i", "story-media/static-loop.mp4", "-i", audio,
       "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
       "-c:a", "aac", "-b:a", str(audio_bps), "-ar", "48000",
       "-t", f"{seconds:.9f}", "-video_track_timescale", "24000",
       "-movflags", "+faststart", out)
    verify_static(out, seconds)

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["prepare", "render", "merge", "static"])
    parser.add_argument("value", nargs="?")
    args = parser.parse_args()
    if args.stage == "prepare":
        prepare()
    elif args.stage == "render":
        render(args.value)
    elif args.stage == "static":
        static_video(args.value or "output.mp4")
    else:
        merge(args.value or "output.mp4")
