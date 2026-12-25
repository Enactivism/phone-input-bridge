#!/usr/bin/env python3
"""Entry point for 隔空输字 (Phone Input Bridge)."""

from __future__ import annotations

import argparse

from app_pkg.config import DEFAULT_HOST, DEFAULT_PORT
from app_pkg.server import run_server


def main() -> None:
    parser = argparse.ArgumentParser(
        description="手机浏览器输入法（如搜狗语音）文字一键发送到电脑当前光标处"
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help="监听地址 (默认 0.0.0.0)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"端口 (默认 {DEFAULT_PORT})")
    args = parser.parse_args()
    run_server(host=args.host, port=args.port)


if __name__ == "__main__":
    main()
