"""本机在 HUD 上的主机 ID：首次随机生成并持久化，多台主机共用一台设备时用于按主机合并。"""
from __future__ import annotations

import os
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


def clean_host_name(value: str) -> str:
    """压缩空白并截到 12 字节（按 UTF-8 字符边界），与固件 HOST_NAME 上限一致。"""
    name = " ".join((value or "").split())
    return name.encode("utf-8")[:12].decode("utf-8", errors="ignore").strip()


def host_name(host_id: int, path: Path | None = None) -> str:
    """设备上区分主机的短名，优先级：环境变量 CCHUD_HOST_NAME > ~/.cchud/host_name（cchud name 写入，
    launchd 服务也能读到）> Mac- 加主机 ID 前 4 位（与 cchud status 的 host_id 对得上）。"""
    name = clean_host_name(os.environ.get("CCHUD_HOST_NAME", ""))
    if not name and path is not None:
        try:
            name = clean_host_name(path.read_text())
        except OSError:
            pass
    return name or f"Mac-{host_id >> 16:04X}"
