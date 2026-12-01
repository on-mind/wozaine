#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地开发端口转发（不需要管理员权限）。

前端在 127.0.0.1 直连访问时，「通话」和「对讲」写死了开发端口 8458 / 8459
（见 web/app.js 的 wsUrl），而 realtime_server 监听 3095、xiaozhi_bridge 对讲监听 3098。
本脚本把 8458 -> 3095、8459 -> 3098 转发过去。

用法：venv/Scripts/python.exe tools/local_forward.py
"""

import asyncio
import os

FORWARDS = [
    (8458, 3095),  # /ws/call -> realtime_server
    (8459, 3098),  # /ws/intercom -> xiaozhi_bridge
]


async def pipe(reader, writer):
    try:
        while True:
            data = await reader.read(65536)
            if not data:
                break
            writer.write(data)
            await writer.drain()
    except (ConnectionError, asyncio.CancelledError):
        pass
    finally:
        try:
            writer.close()
        except Exception:
            pass


async def handle(client_reader, client_writer, target_port):
    try:
        target_reader, target_writer = await asyncio.open_connection("127.0.0.1", target_port)
    except ConnectionError:
        client_writer.close()
        return
    t1 = asyncio.create_task(pipe(client_reader, target_writer))
    t2 = asyncio.create_task(pipe(target_reader, client_writer))
    await asyncio.gather(t1, t2, return_exceptions=True)
    try:
        client_writer.close()
    except Exception:
        pass


async def main():
    servers = []
    for listen_port, target_port in FORWARDS:
        handler = lambda r, w, tp=target_port: handle(r, w, tp)
        servers.append(asyncio.start_server(handler, "127.0.0.1", listen_port))
        print(f"forwarding 127.0.0.1:{listen_port} -> 127.0.0.1:{target_port}")
    await asyncio.gather(*servers)
    await asyncio.Future()


if __name__ == "__main__":
    os.system("")  # Windows 控制台启用 ANSI/信号处理
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
