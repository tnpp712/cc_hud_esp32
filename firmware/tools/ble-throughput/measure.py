"""电脑端：连接 CC-HUD-TPUT，订阅数据并统计实际收到的吞吐量与丢包。

用法（需在有蓝牙权限的终端运行）：
    host/.venv/bin/python firmware/tools/ble-throughput/measure.py [秒数=10]
"""
import asyncio, struct, sys, time
from bleak import BleakClient, BleakScanner

DATA = "7a1e0001-1111-2222-3333-444455556666"
CTRL = "7a1e0002-1111-2222-3333-444455556666"
SECONDS = int(sys.argv[1]) if len(sys.argv) > 1 else 10


async def main() -> None:
    dev = await BleakScanner.find_device_by_name("CC-HUD-TPUT", timeout=15)
    if dev is None:
        sys.exit("没扫到 CC-HUD-TPUT：确认已刷测速固件、设备已上电，且 HUD daemon 已停止")
    got = {"bytes": 0, "pkts": 0, "first": None, "last": None, "seqs": []}

    def on_data(_, data: bytearray) -> None:
        now = time.perf_counter()
        got["first"] = got["first"] or now
        got["last"] = now
        got["bytes"] += len(data)
        got["pkts"] += 1
        got["seqs"].append(struct.unpack_from("<I", data)[0])

    async with BleakClient(dev) as c:
        print(f"已连接，协商 MTU = {c.mtu_size}")
        await c.start_notify(DATA, on_data)
        await c.write_gatt_char(CTRL, bytes([SECONDS]), response=True)
        await asyncio.sleep(SECONDS + 2)
        await c.stop_notify(DATA)

    if not got["pkts"]:
        sys.exit("没收到任何数据")
    span = max(got["last"] - got["first"], 1e-6)
    seqs = got["seqs"]
    lost = (max(seqs) - min(seqs) + 1) - len(set(seqs))
    kbps = got["bytes"] / 1024 / span
    print(f"收到 {got['pkts']} 包 / {got['bytes']} 字节，用时 {span:.2f}s，丢包 {lost}")
    print(f"实测吞吐量 ≈ {kbps:.1f} KB/s")
    for name, need in (("Opus 16kHz 语音", 3), ("ADPCM 16kHz 语音", 8), ("原始 PCM 16kHz", 32)):
        print(f"  {name:<16} 需 ~{need:>2} KB/s → {'够用' if kbps >= need * 1.5 else '不够'}（留 1.5 倍余量）")


asyncio.run(main())
