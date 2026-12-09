import json, subprocess, sys, time, urllib.request

TEXT = "兄弟，我跟你说一下明天的天气。明天沈阳是晴天，最高气温零下五度，最低零下十四度，出门记得多穿一点。"
URL = "http://127.0.0.1:8377/tts"

def one_run(i):
    req = urllib.request.Request(
        URL, data=json.dumps({"text": TEXT}).encode(),
        headers={"Content-Type": "application/json"})
    t0 = time.time()
    first = None
    total_bytes = 0
    with urllib.request.urlopen(req) as resp:
        while True:
            chunk = resp.read(8192)
            if not chunk:
                break
            if first is None:
                first = time.time() - t0
            total_bytes += len(chunk)
    total = time.time() - t0
    with open(f"/tmp/bench_{i}.mp3", "wb") as f:
        pass
    return first, total, total_bytes

print("chars =", len(TEXT))
results = []
for i in range(3):
    req = urllib.request.Request(
        URL, data=json.dumps({"text": TEXT}).encode(),
        headers={"Content-Type": "application/json"})
    t0 = time.time(); first = None; data = b""
    with urllib.request.urlopen(req) as resp:
        while True:
            chunk = resp.read(8192)
            if not chunk: break
            if first is None: first = time.time() - t0
            data += chunk
    total = time.time() - t0
    open(f"/tmp/bench_{i}.mp3", "wb").write(data)
    err = subprocess.run(["/home/ubuntu/tts-test/ffmpeg", "-i", f"/tmp/bench_{i}.mp3"],
                         capture_output=True, text=True).stderr
    import re as _re
    m = _re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    print(f"run{i}: first_byte={first:.3f}s total={total:.3f}s mp3_bytes={len(data)} audio_dur={dur:.2f}s rtf_total={total/dur:.3f}")
