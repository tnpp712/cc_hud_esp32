"""本机在 HUD 上的主机 ID：首次随机生成并持久化，多台主机共用一台设备时用于按主机合并。"""
from __future__ import annotations

import secrets
from pathlib import Path


def load_host_id(path: Path) -> int:
    """读取或生成 31 位非零主机 ID；最高位留给固件为旧主机派生的号段。"""
    try:
        value = int(path.read_text().strip(), 16)
        if 0 < value < 0x80000000:
            return value
    except (OSError, ValueError):
        pass
    value = secrets.randbits(31) | 1
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{value:08x}\n")
    except OSError:
        pass
    return value
