#!/usr/bin/env python3
"""Luobo TTS HTTP service.

POST /tts  {"text": "...", "speed": 1.0} -> 200 audio/mpeg
GET /health -> {"ok": true}

Backends (TTS_BACKEND env, default "volc"):
- volc: Volcengine Doubao seed-tts-2.0 (speaker VOLC_SPEAKER), streamed
  through chunk-by-chunk so the first audio byte leaves as soon as
  Doubao produces it (~0.6 s). Any failure before the first audio
  chunk -- connect error, non-200, stream error code, or
  VOLC_FIRST_BYTE_TIMEOUT seconds without a chunk -- falls back to
  Matcha for the whole request, so the board always gets a voice.
  A failure after streaming has started just ends the chunked reply
  cleanly and is logged as a mid-stream abort.
- matcha: sherpa-onnx Matcha zh-en, resident model; also the fallback.
  The whole reply is synthesized before answering; replies at or
  below BUFFER_CAP carry a Content-Length, larger ones stream chunked
  (fix6.2 behaviour, unchanged).
"""
import base64
import http.client
import io
import json
import os
import re
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, "/home/ubuntu/tts-test")
from tts_common import make_tts
import soundfile as sf

# ---------------------------------------------------------------- config
BACKEND = os.environ.get("TTS_BACKEND", "volc").strip().lower()
VOLC_SPEAKER = os.environ.get("VOLC_SPEAKER", "zh_female_xiaohe_uranus_bigtts")
VOLC_RESOURCE_ID = os.environ.get("VOLC_RESOURCE_ID", "seed-tts-2.0")
VOLC_ENV_FILE = os.environ.get("VOLC_ENV_FILE", "/home/ubuntu/tts-test/volc.env")
VOLC_HOST = "openspeech.bytedance.com"
VOLC_PATH = "/api/v3/tts/unidirectional"
VOLC_FIRST_BYTE_TIMEOUT = float(os.environ.get("VOLC_FIRST_BYTE_TIMEOUT", "4"))
VOLC_STREAM_TIMEOUT = float(os.environ.get("VOLC_STREAM_TIMEOUT", "15"))
VOLC_SPEED_FACTOR = float(os.environ.get("VOLC_SPEED_FACTOR", "0.9"))  # server-side trim applied to every volc request
PORT = int(os.environ.get("TTS_PORT", "8377"))

TTS = make_tts(num_threads=4)
SR = TTS.sample_rate
LOCK = threading.Lock()  # sherpa OfflineTts is not documented thread-safe; serialize
BUFFER_CAP = 512 * 1024  # fix6.2: at or below this, answer with Content-Length

SENT_SPLIT = re.compile(r"(?<=[。！？!?；;…])")


def log(fmt, *args):
    sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % args))
    sys.stderr.flush()


def load_volc_key():
    try:
        with open(VOLC_ENV_FILE, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line.startswith("VOLC_API_KEY="):
                    return line.split("=", 1)[1].strip().strip('"').strip("'").strip()
    except OSError as e:
        log("volc key load failed: %s", e)
    return ""


VOLC_KEY = load_volc_key() if BACKEND == "volc" else ""
if BACKEND == "volc" and not VOLC_KEY:
    log("WARNING: backend=volc but no VOLC_API_KEY; matcha only")


# ---------------------------------------------------------------- matcha
def split_sentences(text: str):
    parts = [p.strip() for p in SENT_SPLIT.split(text) if p.strip()]
    return parts or [text.strip()]


def encode_mp3(samples, sample_rate) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, samples, samplerate=sample_rate, format="WAV")
    p = subprocess.run(
        ["/home/ubuntu/tts-test/ffmpeg", "-v", "error", "-f", "wav", "-i", "pipe:0",
         "-codec:a", "libmp3lame", "-b:a", "48k", "-f", "mp3", "pipe:1"],
        input=buf.getvalue(), stdout=subprocess.PIPE, check=True,
    )
    return p.stdout


# ---------------------------------------------------------------- volc
class VolcError(Exception):
    pass


def _speech_rate(speed: float) -> int:
    # request speed 0.5..2.0 -> doubao speech_rate -50..100 (0 == 1.0x)
    return max(-50, min(100, round((speed * VOLC_SPEED_FACTOR - 1.0) * 100)))


def volc_chunks(text: str, speed: float):
    """Yield MP3 chunks from Doubao as they arrive.

    Raises VolcError on any failure; the caller decides whether the
    failure happened before the first chunk (fall back) or mid-stream
    (terminate the reply cleanly).
    """
    if not VOLC_KEY:
        raise VolcError("no volc api key")
    body = json.dumps({
        "req_params": {
            "text": text,
            "speaker": VOLC_SPEAKER,
            "audio_params": {
                "format": "mp3",
                "sample_rate": 16000,
                "speech_rate": _speech_rate(speed),
            },
        }
    }, ensure_ascii=False).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "X-Api-Key": VOLC_KEY,
        "X-Api-Resource-Id": VOLC_RESOURCE_ID,
        "X-Api-Request-Id": str(uuid.uuid4()),
    }
    conn = http.client.HTTPSConnection(VOLC_HOST, timeout=VOLC_FIRST_BYTE_TIMEOUT)
    try:
        conn.request("POST", VOLC_PATH, body=body, headers=headers)
        resp = conn.getresponse()
        if resp.status != 200:
            raw = resp.read().decode("utf-8", "replace")
            raise VolcError("HTTP %d: %s" % (resp.status, raw[:200]))
        got_first = False
        while True:
            line = resp.readline()
            if not line:
                break
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line.decode("utf-8"))
            except Exception:
                continue
            code = obj.get("code")
            if code not in (0, 20000000, None):
                raise VolcError("code=%s message=%s" % (code, obj.get("message")))
            data = obj.get("data") or ""
            if data:
                chunk = base64.b64decode(data)
                if not got_first:
                    got_first = True
                    # first audio is flowing; allow longer gaps from here
                    try:
                        conn.sock.settimeout(VOLC_STREAM_TIMEOUT)
                    except Exception:
                        pass
                yield chunk
        if not got_first:
            raise VolcError("stream ended with no audio")
    except VolcError:
        raise
    except Exception as e:
        raise VolcError("%s: %s" % (type(e).__name__, e))
    finally:
        conn.close()


# ---------------------------------------------------------------- handler
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        log(fmt, *args)

    def do_GET(self):
        if self.path == "/health":
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_error(404)

    def _write_chunk(self, data: bytes):
        self.wfile.write(b"%x\r\n%s\r\n" % (len(data), data))
        self.wfile.flush()

    def _serve_volc(self, text, speed, t_req) -> bool:
        """Stream Doubao audio. True if the reply was committed (fully
        streamed or cleanly terminated after a mid-stream failure);
        False if it failed before the first chunk -> caller falls back."""
        gen = volc_chunks(text, speed)
        try:
            first = next(gen)
        except StopIteration:
            log("backend=volc FAILED empty stream chars=%d", len(text))
            return False
        except Exception as e:
            log("backend=volc FAILED pre-first-chunk: %s chars=%d", e, len(text))
            return False
        t_first = time.time()
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        total = 0
        aborted = None
        try:
            self._write_chunk(first)
            total += len(first)
            for chunk in gen:
                self._write_chunk(chunk)
                total += len(chunk)
        except (BrokenPipeError, ConnectionResetError) as e:
            aborted = "client gone: %s" % type(e).__name__
        except Exception as e:
            aborted = "mid-stream: %s" % e
        try:
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except Exception:
            pass
        if aborted:
            log("backend=volc ABORTED %s bytes=%d chars=%d", aborted, total, len(text))
        else:
            log("backend=volc ok first_chunk_after=%.3fs total=%.3fs bytes=%d chars=%d",
                t_first - t_req, time.time() - t_req, total, len(text))
        return True

    def _serve_matcha(self, text, speed, t_req, reason=""):
        # fix6.2: synthesize the whole reply before answering. Board
        # replies are short (the model runs at ~0.09 RTF), and a
        # Content-Length answer removes the whole class of
        # chunked-completion ambiguity on the client; only a reply
        # whose MP3 exceeds BUFFER_CAP keeps the chunked streaming.
        parts = []
        total = 0
        first = True
        for sent in split_sentences(text):
            with LOCK:
                audio = TTS.generate(sent, sid=0, speed=speed)
            mp3 = encode_mp3(audio.samples, audio.sample_rate)
            if first:
                log("backend=matcha%s first_chunk_after=%.3fs chars=%d",
                    reason, time.time() - t_req, len(text))
                first = False
            parts.append(mp3)
            total += len(mp3)
        self.send_response(200)
        self.send_header("Content-Type", "audio/mpeg")
        if total <= BUFFER_CAP:
            body = b"".join(parts)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
            return
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for mp3 in parts:
            self._write_chunk(mp3)
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()

    def do_POST(self):
        if self.path != "/tts":
            self.send_error(404)
            return
        try:
            n = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(n) or b"{}")
            text = (req.get("text") or "").strip()
            speed = min(2.0, max(0.5, float(req.get("speed", 1.0))))
        except Exception as e:
            self.send_error(400, str(e))
            return
        if not text:
            self.send_error(400, "empty text")
            return
        t_req = time.time()
        if BACKEND == "volc" and VOLC_KEY:
            if self._serve_volc(text, speed, t_req):
                return
            log("falling back to matcha chars=%d", len(text))
            self._serve_matcha(text, speed, t_req, reason="(fallback)")
            return
        self._serve_matcha(text, speed, t_req)


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    log("tts service on 127.0.0.1:%d sr=%d backend=%s speaker=%s",
        PORT, SR, BACKEND, VOLC_SPEAKER if BACKEND == "volc" else "-")
    srv.serve_forever()
