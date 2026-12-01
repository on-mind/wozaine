#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""edge-tts 语音合成适配：synthesize(text) -> mp3 bytes。

仅用于个人功能验证。edge-tts 使用非官方接口，可能限流或失效。
通过独立子进程调用，避免在上层 asyncio/线程环境中嵌套事件循环。
"""

import os
import subprocess
import sys
import tempfile
import time

import asr_client

EDGE_TTS_VOICE = os.environ.get("EDGE_TTS_VOICE", "zh-CN-XiaoxiaoNeural")
EDGE_TTS_RATE = os.environ.get("EDGE_TTS_RATE", "+0%")
TIMEOUT = int(os.environ.get("EDGE_TTS_TIMEOUT", "60"))

# 保留原模块的告警钩子接口，便于 xiaozhi_bridge 挂接。
ALERT_HOOK = None


def _alert(key, text):
    sys.stderr.write(f"[tts] {key}: {text}\n")
    if ALERT_HOOK:
        try:
            ALERT_HOOK(key, text)
        except Exception:
            pass


def synthesize(text):
    """使用 edge-tts 将文字合成为 MP3，返回音频字节。"""
    text = (text or "").strip()
    if not text:
        raise ValueError("TTS 文本为空")

    fd, output_path = tempfile.mkstemp(prefix="wozaine-edge-", suffix=".mp3")
    os.close(fd)

    try:
        cmd = [
            sys.executable,
            "-m",
            "edge_tts",
            "--voice",
            EDGE_TTS_VOICE,
            f"--rate={EDGE_TTS_RATE}",
            "--text",
            text,
            "--write-media",
            output_path,
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=TIMEOUT)
        if proc.returncode != 0:
            detail = proc.stderr.decode("utf-8", "ignore").strip()
            raise RuntimeError(detail or f"edge-tts 退出码 {proc.returncode}")

        with open(output_path, "rb") as f:
            audio = f.read()
        if not audio:
            raise RuntimeError("edge-tts 返回了空音频")

        asr_client._record("tts_edge")
        return audio

    except subprocess.TimeoutExpired as exc:
        _alert("tts_edge", f"edge-tts 合成超时（{TIMEOUT}s）")
        raise RuntimeError(f"edge-tts 合成超时（{TIMEOUT}s）") from exc
    except Exception as exc:
        _alert("tts_edge", f"edge-tts 合成失败：{exc}")
        raise RuntimeError(f"edge-tts 合成失败：{exc}") from exc
    finally:
        try:
            os.remove(output_path)
        except OSError:
            pass


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("用法：python3 tts_client.py '要合成的文字' out.mp3")
    started = time.time()
    result = synthesize(sys.argv[1])
    with open(sys.argv[2], "wb") as f:
        f.write(result)
    print(f"已写入 {sys.argv[2]}，{len(result)} bytes，耗时 {time.time() - started:.1f}s")
