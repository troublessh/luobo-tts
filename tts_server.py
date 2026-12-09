#!/usr/bin/env python3
"""Minimal streaming TTS HTTP service: sherpa-onnx Matcha zh-en, resident model.

POST /tts  {"text": "...", "speed": 1.0}
-> 200 audio/mpeg. The reply is synthesized sentence-by-sentence; when the
   total MP3 fits BUFFER_CAP the answer carries a Content-Length (one
   write), otherwise it streams chunked as before.
GET /health -> {"ok": true}
"""
import io
import json
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, "/home/ubuntu/tts-test")
from tts_common import make_tts
import soundfile as sf

TTS = make_tts(num_threads=4)
SR = TTS.sample_rate
LOCK = threading.Lock()  # sherpa OfflineTts is not documented thread-safe; serialize
BUFFER_CAP = 512 * 1024  # fix6.2: at or below this, answer with Content-Length

SENT_SPLIT = re.compile(r"(?<=[。！？!?；;…])")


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


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (time.strftime("%H:%M:%S"), fmt % args))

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
        # fix6.2: synthesize the whole reply before answering. Board
        # replies are short (the model runs at ~0.09 RTF), and a
        # Content-Length answer removes the whole class of
        # chunked-completion ambiguity on the client; only a reply
        # whose MP3 exceeds BUFFER_CAP keeps the chunked streaming.
        t_req = time.time()
        parts = []
        total = 0
        first = True
        for sent in split_sentences(text):
            with LOCK:
                audio = TTS.generate(sent, sid=0, speed=speed)
            mp3 = encode_mp3(audio.samples, audio.sample_rate)
            if first:
                sys.stderr.write(
                    "first_chunk_after=%.3fs chars=%d\n" % (time.time() - t_req, len(text)))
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
            self.wfile.write(b"%x\r\n%s\r\n" % (len(mp3), mp3))
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()


if __name__ == "__main__":
    srv = ThreadingHTTPServer(("127.0.0.1", 8377), Handler)
    sys.stderr.write("tts service on 127.0.0.1:8377 sr=%d\n" % SR)
    srv.serve_forever()
