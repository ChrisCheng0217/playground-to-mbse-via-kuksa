from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import struct
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from kuksa_client.grpc.aio import VSSClient, Datapoint
from kuksa_client.grpc import SubscribeEntry, View, Field


# ----------------------
# Config
# ----------------------

def load_config(path: str) -> Dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise SystemExit(f"Config file not found: {p}")
    if p.suffix.lower() in {".yaml", ".yml"}:
        try:
            import yaml  # pip install pyyaml
        except ImportError:
            raise SystemExit("YAML config requested but PyYAML not installed. `pip install pyyaml`")
        with p.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f)
    with p.open("r", encoding="utf-8") as f:
        return json.load(f)

def parse_hostport(value: str) -> Tuple[str, int]:
    host, port = value.rsplit(":", 1)
    return host, int(port)


# ----------------------
# UDP value codec
# ----------------------

def encode_value(dtype: str, value: Any) -> bytes:
    """
    Encode python value -> UDP payload bytes.
    Supported dtype:
      - float32le, uint32, uint8, bool, text, float_text
    """
    if dtype == "float32le":
        return struct.pack("<f", float(value))
    if dtype == "uint32":
        return struct.pack("<I", int(value) & 0xFFFFFFFF)
    if dtype == "uint8":
        return bytes([max(0, min(255, int(value)))])
    if dtype == "bool":
        return b"\x01" if bool(value) else b"\x00"
    if dtype == "text":
        return (str(value) + "\n").encode("utf-8")
    if dtype == "float_text":
        return (f"{float(value)}\n").encode("utf-8")
    raise ValueError(f"Unsupported dtype for encode: {dtype}")

def decode_value(dtype: str, data: bytes) -> Any:
    """
    Decode UDP payload bytes -> python value.
    Supported dtype:
      - float32le, uint32, uint8, bool, text, float_text
    """
    if dtype == "float32le":
        if len(data) < 4:
            raise ValueError("need 4 bytes")
        return struct.unpack("<f", data[:4])[0]
    if dtype == "uint32":
        if len(data) < 4:
            raise ValueError("need 4 bytes")
        return struct.unpack("<I", data[:4])[0]
    if dtype == "uint8":
        if len(data) < 1:
            raise ValueError("need 1 byte")
        return data[0]
    if dtype == "bool":
        if len(data) < 1:
            raise ValueError("need 1 byte")
        return bool(data[0])
    if dtype == "text":
        return data.decode("utf-8", errors="replace").strip()
    if dtype == "float_text":
        return float(data.decode("utf-8", errors="replace").strip())
    raise ValueError(f"Unsupported dtype for decode: {dtype}")


# ----------------------
# UDP sender (simple, per-send socket)
# ----------------------

async def udp_send(dst: Tuple[str, int], payload: bytes) -> None:
    """
    Simple UDP send helper.
    Note: Creates a transport per send (fine for low rate; optimize if needed).
    """
    loop = asyncio.get_running_loop()
    transport, _ = await loop.create_datagram_endpoint(
        lambda: asyncio.DatagramProtocol(),
        remote_addr=dst,
    )
    try:
        transport.sendto(payload)
    finally:
        transport.close()


# ----------------------
# UDP ingress -> publish CURRENT to SDV Runtime
# ----------------------

class ListenAndPublish(asyncio.DatagramProtocol):
    def __init__(self, client: VSSClient, in_path: str, dtype: str):
        self.client = client
        self.in_path = in_path
        self.dtype = dtype
        self.transport: Optional[asyncio.DatagramTransport] = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]
        sock = self.transport.get_extra_info("sockname")
        logging.info("Listening UDP -> CURRENT for %s on %s (dtype=%s)", self.in_path, sock, self.dtype)

    def datagram_received(self, data: bytes, addr) -> None:
        asyncio.create_task(self._handle(data, addr))

    async def _handle(self, data: bytes, addr) -> None:
        try:
            value = decode_value(self.dtype, data)
        except Exception as e:
            logging.warning("Decode failed for %s from %s: %s", self.in_path, addr, e)
            return

        try:
            await self.client.set_current_values({self.in_path: Datapoint(value)})
            logging.debug("Published CURRENT %s = %r", self.in_path, value)
        except Exception as e:
            logging.exception("Publish CURRENT failed for %s: %s", self.in_path, e)


# ----------------------
# Subscribe CURRENT -> forward to UDP (egress)
# ----------------------

async def subscribe_currents_and_forward_udp(client: VSSClient, signals: List[Dict[str, Any]]) -> None:
    """
    Subscribe to CURRENT values for signals having udp_send and forward updates to UDP.
    Uses `out_path` if provided, otherwise falls back to `path`.
    """

    entries: List[SubscribeEntry] = []
    by_path: Dict[str, Dict[str, Any]] = {}

    for s in signals:
        udp_send_to = s.get("udp_send")
        if not udp_send_to:
            continue

        # Prefer explicit out_path; fallback to path for backward compatibility
        out_path = s.get("out_path") or s.get("path")
        if not out_path:
            raise SystemExit("Each signal with udp_send must have 'out_path' or 'path'")

        entries.append(
            SubscribeEntry(
                path=out_path,
                view=View.CURRENT_VALUE,   # ✅ external UDP uses CURRENT
                fields=[Field.VALUE],
            )
        )
        # We key by subscription path (out_path), since that's what updates will carry
        by_path[out_path] = s

    if not entries:
        logging.info("No CURRENT subscriptions configured for UDP egress.")
        while True:
            await asyncio.sleep(3600)

    logging.info("Subscribing to %d CURRENT signals for UDP egress", len(entries))

    subscribe_v2 = getattr(client, "subscribe_v2", None)
    aiter = subscribe_v2(entries=entries) if callable(subscribe_v2) else client.subscribe(entries=entries)

    async for batch in aiter:
        updates_iter = getattr(batch, "updates", None)
        if updates_iter is None:
            updates_iter = batch if isinstance(batch, (list, tuple)) else [batch]

        for u in updates_iter:
            entry = getattr(u, "entry", None)
            path = getattr(u, "path", None) or getattr(entry, "path", None)

            # Normalize value across SDK versions
            dp = getattr(u, "datapoint", None) or getattr(entry, "datapoint", None)
            val = getattr(dp, "value", None) if dp is not None else None
            if val is None:
                val = getattr(entry, "value", None) if entry is not None else None

            if not path or path not in by_path or val is None:
                continue

            # If val is a Datapoint wrapper, unwrap to its raw value
            if hasattr(val, "value") and not isinstance(val, (int, float, str, bytes, bool)):
                val = getattr(val, "value")

            # If protobuf oneof, unwrap it (e.g., value.uint32)
            if hasattr(val, "WhichOneof"):
                field = val.WhichOneof("value")
                val = getattr(val, field) if field else None
                if val is None:
                    continue

            s = by_path[path]
            dtype = s.get("dtype", "float32le")

            try:
                payload = encode_value(dtype, val)
            except Exception as e:
                logging.warning("Encode failed for %s (val=%r, dtype=%s): %s", path, val, dtype, e)
                continue

            dst = parse_hostport(s["udp_send"])
            await udp_send(dst, payload)
            logging.info("CURRENT -> UDP %s = %r -> %s", path, val, s["udp_send"])


# ----------------------
# Main
# ----------------------

async def run(config_path: str) -> None:
    cfg = load_config(config_path)

    broker = cfg["broker"]
    host, port = broker["host"], int(broker["port"])
    token = broker.get("token") or None

    tls_kwargs = {}
    tls = broker.get("tls", {}) or {}
    if tls.get("enabled"):
        ca = tls.get("root_ca")
        if not ca:
            raise SystemExit("TLS enabled but no root_ca provided")
        tls_kwargs = {
            "root_certificates": Path(ca),
            "tls_server_name": tls.get("server_name", host),
        }

    client = VSSClient(host, port, token=token, **tls_kwargs)
    await client.connect()
    logging.info("Connected to SDV Runtime at %s:%d (KUKSA VAL v1)", host, port)

    signals = cfg.get("signals", [])

    # 1) UDP listeners: ingress -> CURRENT (optional)
    loop = asyncio.get_running_loop()
    listeners = 0
    for s in signals:
        udp_listen = s.get("udp_listen")
        if not udp_listen:
            continue

        in_path = s.get("in_path") or s.get("path")
        if not in_path:
            raise SystemExit("Each signal with udp_listen must have 'in_path' or 'path'")

        h, p = parse_hostport(udp_listen)
        await loop.create_datagram_endpoint(
            lambda s=s, in_path=in_path: ListenAndPublish(client, in_path, s["dtype"]),
            local_addr=(h, p),
        )
        listeners += 1

    logging.info("Started %d UDP listeners (UDP -> CURRENT)", listeners)

    # 2) CURRENT subscriptions: egress -> UDP
    sub_task = asyncio.create_task(subscribe_currents_and_forward_udp(client, signals))

    try:
        await sub_task
    finally:
        await client.disconnect()
        logging.info("Disconnected from SDV Runtime.")


def main() -> None:
    ap = argparse.ArgumentParser(description="Bidirectional UDP bridge for SDV Runtime (KUKSA VAL v1)")
    ap.add_argument("config", help="Path to config (YAML or JSON)")
    ap.add_argument("--log-level", default=os.getenv("LOG_LEVEL", "INFO"))
    args = ap.parse_args()

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="[%(asctime)s] %(levelname)s %(message)s",
    )

    try:
        asyncio.run(run(args.config))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
