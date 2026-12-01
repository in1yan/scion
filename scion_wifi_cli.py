#!/usr/bin/env python3
"""Send a Wi-Fi search toggle to the paired SCION Android app over BLE."""

import argparse
import asyncio
import sys

SERVICE_UUID = "6a7c2000-2b47-4a2d-9d8b-59b33df40001"
COMMAND_CHARACTERISTIC_UUID = "6a7c2001-2b47-4a2d-9d8b-59b33df40001"


async def send_command(action: str, scan_timeout: float) -> None:
    from bleak import BleakClient, BleakScanner

    device = await BleakScanner.find_device_by_filter(
        lambda _device, advertisement: SERVICE_UUID.lower()
        in {uuid.lower() for uuid in advertisement.service_uuids},
        timeout=scan_timeout,
    )
    if device is None:
        raise RuntimeError(
            "SCION BLE service not found. Start laptop Bluetooth control in the app."
        )

    async with BleakClient(device, pair=True, timeout=30) as client:
        command = f"wifi_{action}".encode("ascii")
        # The Android GATT server responds only after Shizuku executes the toggle.
        await client.write_gatt_char(
            COMMAND_CHARACTERISTIC_UUID,
            command,
            response=True,
        )
    print(f"SCION Wi-Fi {action} command completed.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Toggle Wi-Fi search on the paired SCION Android app over BLE."
    )
    parser.add_argument("action", choices=("on", "off"))
    parser.add_argument(
        "--scan-timeout",
        type=float,
        default=15,
        help="seconds to search for the SCION BLE service (default: 15)",
    )
    args = parser.parse_args()
    if args.scan_timeout <= 0:
        parser.error("--scan-timeout must be greater than zero")

    try:
        asyncio.run(send_command(args.action, args.scan_timeout))
    except Exception as error:
        print(f"SCION BLE command failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
