# luobo-tts

萝卜的自托管 TTS 服务：给 Chain Captain 上的萝卜固件当嗓子。
sherpa-onnx Matcha（zh-en）常驻内存合成，HTTP 出 MP3 流。

## 接口

- `POST /tts`，body `{"text": "...", "speed": 1.0}`（speed 钳制 0.5–2.0）
  → 200 `audio/mpeg`，48 kbps / 16 kHz 单声道。逐句合成；整包 ≤512 KB 时
  带 Content-Length 一次返回，超过才 chunked 流式（固件 fix6.2 的约定）。
- `GET /health` → `{"ok": true}`

服务只听 127.0.0.1:8377。公网入口是 Caddy 反代的一个密钥路径段
（tts.abraced.com），密钥值只存在于源站 Caddyfile 和固件构建配置里，
不在本仓库。

## 文件

- `tts_server.py` — HTTP 服务本体（stdlib http.server）
- `tts_common.py` — Matcha 模型装配（`make_tts`）
- `bench.py` / `sanity.py` — 基准与冒烟测试
- `tts-luobo.service` — systemd 单元
- `requirements.txt` — venv 依赖；ffmpeg 用 imageio-ffmpeg 的静态包，
  在工作目录放一个名为 `ffmpeg` 的链接指过去

## 模型（不入库，公开下载）

工作目录 `~/tts-test/` 下放：

- `matcha-icefall-zh-en/` — sherpa-onnx 发布的 Matcha 中英模型
  （model-steps-3.onnx、lexicon.txt、tokens.txt、espeak-ng-data、
  date/number/phone-zh.fst）
- `vocos-16khz-univ.onnx` — 声码器

## 部署

```sh
python3 -m venv venv && venv/bin/python -m pip install -r requirements.txt
sudo cp tts-luobo.service /etc/systemd/system/
sudo systemctl enable --now tts-luobo
```

现状：跑在 Oracle A1（`~/tts-test/`），RSS 约 280 MB，
49 字合成全文约 0.9 秒（RTF ≈ 0.09）。
