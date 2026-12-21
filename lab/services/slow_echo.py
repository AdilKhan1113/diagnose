"""A user-space ICMP echo responder that adds delay and loss: the fallback when `tc netem` is missing.

Run inside the 'internet' namespace with net.ipv4.icmp_echo_ignore_all=1, so the kernel stays quiet and this
answers instead. The client's real `ping` sees real packet loss and real latency.

    --address 1.1.1.1 --address 8.8.8.8 --delay 0.3 --jitter 0.05 --loss 0.3
"""

from __future__ import annotations

import argparse
import random
import socket
import struct
import threading


def checksum(data: bytes) -> int:
    if len(data) % 2:
        data += b"\0"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    total = (total >> 16) + (total & 0xFFFF)
    total += total >> 16
    return ~total & 0xFFFF


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--address", action="append", required=True)
    ap.add_argument("--delay", type=float, default=0.3)
    ap.add_argument("--jitter", type=float, default=0.05)
    ap.add_argument("--loss", type=float, default=0.3)
    args = ap.parse_args()

    recv = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
    senders = {}
    for addr in args.address:
        s = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
        s.bind((addr, 0))  # replies leave from the address that was pinged
        senders[addr] = s

    while True:
        packet, (src, _) = recv.recvfrom(65535)
        ihl = (packet[0] & 0x0F) * 4
        dst = socket.inet_ntoa(packet[16:20])
        icmp = bytearray(packet[ihl:])
        if not icmp or icmp[0] != 8 or dst not in senders:  # only echo requests to our addresses
            continue
        if random.random() < args.loss:
            continue
        icmp[0] = 0  # echo reply
        icmp[2:4] = b"\0\0"
        icmp[2:4] = struct.pack("!H", checksum(bytes(icmp)))
        wait = max(0.0, args.delay + random.uniform(-args.jitter, args.jitter))
        threading.Timer(wait, senders[dst].sendto, args=(bytes(icmp), (src, 0))).start()


if __name__ == "__main__":
    main()
