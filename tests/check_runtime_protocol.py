"""Compare the firmware's C parser to Flashing Tool's Python wire fixtures."""

import argparse
import importlib
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from zlib import crc32

TESTS = Path(__file__).resolve().parent
APP = TESTS.parent / "STM32_Application_"
NONCE = bytes(range(16, 32))
NEXT = bytes(reversed(NONCE))
UID = bytes.fromhex("0102030490abcdef12345678")
BUILD = bytes(range(16))
EXAMPLE_PING = "46540101800000101112131415161718191a1b1c1d1e1f326308dd"
MAX_VERSION = "A0123456789abcdefghijklmnopqrstuvwxyz"[:32]


def run_parser(exe, events, mode="ready"):
    lines = []
    for tick, data in events:
        for token in [f"{byte:02x}" for byte in data] if data else ["-"]:
            lines.append(f"{tick} {token}\n")
    output = subprocess.run(
        [exe, mode],
        input="".join(lines),
        text=True,
        check=True,
        capture_output=True,
    ).stdout
    return [bytes.fromhex(line) for line in output.splitlines()]


def assert_vectors(exe, wire):
    ping, info = wire.Command.PING, wire.Command.GET_RUNTIME_INFO
    ping_request = wire.request(ping, NONCE)
    info_request = wire.request(info, NONCE)
    info_next = wire.request(info, NEXT)
    identity = wire.RuntimeInfo(UID, True, "1.1.0-dev", BUILD)
    ping_reply = wire.Frame(ping, wire.Status.OK, NONCE).encode()
    info_reply = wire.Frame(info, wire.Status.OK, NONCE, identity.encode()).encode()
    next_reply = wire.Frame(info, wire.Status.OK, NEXT, identity.encode()).encode()
    assert ping_request.hex() == EXAMPLE_PING

    def raw_frame(version, command, status, challenge=NONCE, payload=b""):
        header = wire.HEADER.pack(wire.MAGIC, version, command, status, len(payload), challenge)
        return header + payload + wire.CRC.pack(crc32(header + payload))

    def error(command, status):
        return raw_frame(wire.VERSION, command, status)

    def damaged_crc(data):
        return data[:-1] + bytes([data[-1] ^ 1])

    def oversized(length):
        # A header with an oversized length never reaches CRC validation.
        return wire.HEADER.pack(wire.MAGIC, wire.VERSION, ping, wire.REQUEST, length, NONCE)

    malformed_challenge = info_request[: wire.HEADER.size - 1]
    malformed_challenge += wire.CRC.pack(crc32(malformed_challenge))
    opaque = b"FT\0\xff" * 4
    opaque_request = wire.request(info, opaque)
    opaque_reply = wire.Frame(info, wire.Status.OK, opaque, identity.encode()).encode()
    variants = [
        ("ping", [(0, ping_request)], [ping_reply]),
        ("runtime-info", [(0, info_request)], [info_reply]),
        (
            "back-to-back requests",
            [(0, ping_request + info_request + info_next)],
            [ping_reply, info_reply, next_reply],
        ),
        ("repeated challenge", [(0, info_request + info_request)], [info_reply, info_reply]),
        ("opaque challenge with SOF", [(0, opaque_request)], [opaque_reply]),
        ("bad request magic", [(0, b"XX" + ping_request[2:] + ping_request)], [ping_reply]),
        ("overlapping magic", [(0, b"noiseF" + ping_request)], [ping_reply]),
        ("bad CRC and recovery", [(0, damaged_crc(info_request) + info_next)], [next_reply]),
        (
            "oversized and recovery",
            [(0, oversized(65) + oversized(256) + ping_request)],
            [ping_reply],
        ),
        (
            "bad version",
            [(0, raw_frame(2, info, wire.REQUEST))],
            [error(info, wire.Status.UNSUPPORTED_VERSION)],
        ),
        (
            "unknown command",
            [(0, raw_frame(1, 0xFE, wire.REQUEST))],
            [error(0xFE, wire.Status.UNSUPPORTED_COMMAND)],
        ),
        ("nonrequest envelope", [(0, ping_reply + info_request)], [info_reply]),
        (
            "unexpected request payload",
            [(0, raw_frame(1, ping, wire.REQUEST, payload=b"x"))],
            [error(ping, wire.Status.INVALID_REQUEST)],
        ),
        (
            "maximum request payload",
            [(0, raw_frame(1, info, wire.REQUEST, payload=bytes(wire.MAX_PAYLOAD)))],
            [error(info, wire.Status.INVALID_REQUEST)],
        ),
        ("missing challenge bytes", [(0, malformed_challenge), (100, info_next)], [next_reply]),
        (
            "expired exactly at deadline",
            [(0, info_request[:10]), (100, info_request[10:]), (101, info_next)],
            [next_reply],
        ),
        (
            "explicit expiry through silence",
            [(4, info_request[:10]), (104, b""), (105, info_request[10:]), (106, info_next)],
            [next_reply],
        ),
        (
            "wrapped tick within deadline",
            [(0xFFFFFFF0, info_request[:12]), (12, info_request[12:])],
            [info_reply],
        ),
        (
            "wrapped tick after deadline",
            [(0xFFFFFFF0, info_request[:12]), (84, info_next)],
            [next_reply],
        ),
        (
            "fragmented byte stream",
            [(3 * i, bytes([byte])) for i, byte in enumerate(info_request)],
            [info_reply],
        ),
    ]
    for name, events, expected in variants:
        observed = run_parser(exe, events)
        assert observed == expected, (name, observed, expected)
    for split in range(1, len(info_request)):
        assert run_parser(exe, [(0, info_request[:split]), (99, info_request[split:])]) == [
            info_reply
        ]
    for index in range(2, len(info_request)):
        damaged = bytearray(info_request)
        damaged[index] ^= 1
        assert run_parser(exe, [(0, damaged), (101, info_next)]) == [next_reply], index
    for mode in ("busy-zero", "busy-ff"):
        assert run_parser(exe, [(0, info_request)], mode) == [error(info, wire.Status.BUSY)]
    (initializing,) = run_parser(exe, [(0, info_request)], "initializing")
    (maximum,) = run_parser(exe, [(0, info_request)], "max-version")
    assert wire.runtime_info(initializing, NONCE) == wire.RuntimeInfo(
        UID, False, "1.1.0-dev", BUILD
    )
    assert wire.runtime_info(maximum, NONCE) == wire.RuntimeInfo(UID, True, MAX_VERSION, BUILD)
    assert wire.runtime_info(info_reply, NONCE) == identity
    assert wire.response(ping_reply, ping, NONCE) == b""
    # Independently check CRC standard and response length field from the original test.
    assert crc32(b"123456789") == 0xCBF43926
    assert struct.unpack_from("<H", info_reply, 5) == (0x27,)
    total = len(variants) + len(info_request) - 1 + len(info_request) - 2 + 4
    print(f"{total} C parser cases matched the Python wire contract.")
    print(f"PING request:      {ping_request.hex()}")
    print(f"PING reply:        {ping_reply.hex()}")
    print(f"Runtime request:   {info_request.hex()}")
    print(f"Runtime reply:     {info_reply.hex()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--flashing-tool", required=True, type=Path)
    parser.add_argument("--gcc", default="gcc")
    parser.add_argument("--build-dir", type=Path, default=APP / "Debug/phase8b2")
    args = parser.parse_args()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(args.flashing_tool.resolve()))
    wire = importlib.import_module("shared.uart_protocol")
    build_dir = args.build_dir.resolve()
    build = json.loads((build_dir / "build_evidence.json").read_text(encoding="utf-8"))
    build_dir.mkdir(exist_ok=True)
    flags = ["-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-I", APP / "Core/Inc"]
    protocol = APP / "Core/Src/runtime_protocol.c"
    with tempfile.TemporaryDirectory(dir=build_dir) as temporary:
        work = Path(temporary)
        executable = work / "runtime_protocol_host.exe"
        subprocess.run(
            [args.gcc, *flags, TESTS / "runtime_protocol_host.c", protocol, "-o", executable],
            check=True,
        )
        assert_vectors(executable, wire)
        transport = work / "runtime_uart_host.exe"
        subprocess.run(
            [
                args.gcc,
                *flags,
                "-I",
                TESTS / "hal_stub",
                "-I",
                build_dir,
                TESTS / "runtime_uart_host.c",
                protocol,
                APP / "Core/Src/runtime_uart.c",
                "-o",
                transport,
            ],
            check=True,
        )
        request = wire.request(wire.Command.GET_RUNTIME_INFO, NONCE)
        identity = wire.RuntimeInfo(
            UID, True, build["application_version"], bytes.fromhex(build["build_id"])
        )
        expected = wire.Frame(
            wire.Command.GET_RUNTIME_INFO, wire.Status.OK, NONCE, identity.encode()
        )
        result = subprocess.run(
            [transport, request.hex(), expected.encode().hex()],
            capture_output=True,
            text=True,
            check=True,
        )
        print(result.stdout.strip())


if __name__ == "__main__":
    main()
