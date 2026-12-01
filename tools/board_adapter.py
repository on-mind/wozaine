#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""虚拟板子适配器：让浏览器扮演一台小智设备。

  浏览器(16k PCM) ⇄ 本脚本 ⇄ xiaozhi_bridge(:3097, Opus 设备协议)

页面：web/board.html（本脚本同时负责把它发出去）
启动：venv/Scripts/python.exe tools/board_adapter.py
     局域网访问：BOARD_HOST=0.0.0.0 venv/Scripts/python.exe tools/board_adapter.py
端口：BOARD_PORT 默认 3099
"""

import asyncio
import base64
import json
import os
import ssl
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import platform_compat

platform_compat.ensure_opus_dll()

import opuslib
import websockets

# 与 xiaozhi_bridge 约定一致：16k 采样、60ms 一帧、960 样本
SR = 16000
FRAME_MS = 60
FRAME_SAMPLES = SR * FRAME_MS // 1000   # 960
FRAME_BYTES = FRAME_SAMPLES * 2         # int16

BRIDGE_WS = os.environ.get("BOARD_BRIDGE_WS", "ws://127.0.0.1:3097/xiaozhi/ws")
LISTEN_HOST = os.environ.get("BOARD_HOST", "127.0.0.1")
LISTEN_PORT = int(os.environ.get("BOARD_PORT", "3099"))
DEVICE_ID = os.environ.get("BOARD_DEVICE_ID", "aa:bb:cc:dd:ee:ff")

BOARD_HTML = os.path.join(ROOT, "web", "board.html")
BOARD_JS = os.path.join(ROOT, "web", "board.js")

# 有自签名证书就走 HTTPS/WSS（浏览器在明文 HTTP 页面不给开麦克风）
CERT = os.path.join(ROOT, "certs", "board-cert.pem")
KEY = os.path.join(ROOT, "certs", "board-key.pem")
SSL_CTX = None
if os.path.isfile(CERT) and os.path.isfile(KEY):
    SSL_CTX = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    SSL_CTX.load_cert_chain(CERT, KEY)


async def bridge_pump(browser_ws, bridge_ws):
    """桥接 -> 浏览器：JSON 原样转发；Opus 音频帧解码成 PCM 发给页面播放。"""
    decoder = opuslib.Decoder(SR, 1)
    async for msg in bridge_ws:
        if isinstance(msg, (bytes, bytearray)):
            try:
                pcm = decoder.decode(bytes(msg), FRAME_SAMPLES)
            except Exception:
                continue
            await browser_ws.send(json.dumps({
                "type": "audio",
                "pcm": base64.b64encode(pcm).decode("ascii"),
            }))
        else:
            await browser_ws.send(msg)


async def browser_pump(browser_ws, bridge_ws):
    """浏览器 -> 桥接：把页面发来的 16k PCM(int16) 攒成 60ms 帧再 Opus 编码上传。"""
    encoder = opuslib.Encoder(SR, 1, opuslib.APPLICATION_VOIP)
    buf = b""

    async def send_text_to_chat(text):
        """打字模式：借管理台的对话接口生成语音回复，MP3 分句发回页面。"""
        import json as _json
        import urllib.request
        body = _json.dumps({"text": text}).encode("utf-8")
        req = urllib.request.Request(
            "http://127.0.0.1:3093/api/chat_stream", data=body,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                for line in resp:
                    line = line.strip().decode("utf-8", "ignore")
                    if not line:
                        continue
                    await browser_ws.send(line)
        except Exception as exc:
            await browser_ws.send(json.dumps({"type": "error", "error": f"对话接口失败: {exc}"}))

    async for msg in browser_ws:
        if isinstance(msg, str):
            evt = json.loads(msg)
            if evt.get("type") == "listen_start":
                await bridge_ws.send(json.dumps({"type": "listen", "state": "start", "mode": "auto"}))
            elif evt.get("type") == "listen_stop":
                await bridge_ws.send(json.dumps({"type": "listen", "state": "stop"}))
            elif evt.get("type") == "text":
                text = (evt.get("text") or "").strip()
                if text:
                    asyncio.ensure_future(send_text_to_chat(text))
            continue
        buf += bytes(msg)
        while len(buf) >= FRAME_BYTES:
            frame, buf = buf[:FRAME_BYTES], buf[FRAME_BYTES:]
            await bridge_ws.send(encoder.encode(frame, FRAME_SAMPLES))


async def handle_browser(browser_ws):
    headers = {
        "Device-Id": DEVICE_ID,
        "Client-Id": "sim-" + DEVICE_ID.replace(":", ""),
        "Protocol-Version": "1",
    }
    print(f"[board] 浏览器接入，代表设备 {DEVICE_ID} 连接桥接 {BRIDGE_WS}")
    async with websockets.connect(BRIDGE_WS, additional_headers=headers, max_size=None) as bridge_ws:
        await bridge_ws.send(json.dumps({
            "type": "hello", "version": 1, "transport": "websocket",
            "audio_params": {"format": "opus", "sample_rate": SR, "channels": 1, "frame_duration": FRAME_MS},
        }))
        hello = json.loads(await bridge_ws.recv())
        print(f"[board] 桥接 hello: {hello}")
        await browser_ws.send(json.dumps({"type": "hello"}))
        await asyncio.gather(
            bridge_pump(browser_ws, bridge_ws),
            browser_pump(browser_ws, bridge_ws),
            return_exceptions=True,
        )


async def ws_main():
    kwargs = {"max_size": None}
    if SSL_CTX:
        kwargs["ssl"] = SSL_CTX
    async with websockets.serve(handle_browser, LISTEN_HOST, LISTEN_PORT + 1, **kwargs):
        scheme = "wss" if SSL_CTX else "ws"
        print(f"[board] ws: {scheme}://{LISTEN_HOST}:{LISTEN_PORT + 1}/ws/board")
        await asyncio.Future()


def http_main():
    class Handler(SimpleHTTPRequestHandler):
        def do_GET(self):
            if self.path in ("/", "/board", "/board.html"):
                self._send(BOARD_HTML, "text/html; charset=utf-8")
            elif self.path == "/board.js":
                self._send(BOARD_JS, "application/javascript; charset=utf-8")
            else:
                self.send_error(404)

        def _send(self, path, ctype):
            with open(path, "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = ThreadingHTTPServer((LISTEN_HOST, LISTEN_PORT), Handler)
    if SSL_CTX:
        httpd.socket = SSL_CTX.wrap_socket(httpd.socket, server_side=True)
    httpd.serve_forever()


if __name__ == "__main__":
    import threading
    threading.Thread(target=http_main, daemon=True).start()
    print(f"[board] 页面: http://{LISTEN_HOST}:{LISTEN_PORT}/board.html")
    try:
        asyncio.run(ws_main())
    except KeyboardInterrupt:
        pass
