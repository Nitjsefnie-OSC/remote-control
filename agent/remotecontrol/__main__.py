"""Command line entry points.

    python -m remotecontrol host   --port 47800 --fps 60 --width 1280 --height 720
    python -m remotecontrol pairing [--rotate] [--helper-port N]
    python -m remotecontrol client --host 127.0.0.1 --port 47800 --code 123456 --host-id <hex>
    python -m remotecontrol relay  --port 47801
    python -m remotecontrol helper [--keep-awake]
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import threading
import time

from .beacon import lan_mac
from .client import PhoneClient
from .host import Host, HostConfig
from .inputs import InputEvent
from .pairing import (
    acquire_instance_lock,
    default_pairing_path,
    load_or_create_pairing,
    rotate_code,
    set_helper_port,
    sync_pairing,
)
from .relay import RelayServer
from .stats import SampleSet


def _print_stats(stats) -> None:
    print("\n=== client stats ===")
    print("frames received :", stats.frames_received)
    print("frames dropped  :", stats.frames_dropped)
    print("keyframes recv  :", stats.keyframes_received)
    print("fps             : %.2f" % stats.fps)
    print("bytes received  :", stats.bytes_received)
    print("e2e capture->decode :", SampleSet.fmt(stats.e2e_ms.summary()))
    print("capture->received   :", SampleSet.fmt(stats.net_ms.summary()))
    print("host encode (cap->enc):", SampleSet.fmt(stats.host_encode_ms.summary()))
    print("decode call         :", SampleSet.fmt(stats.decode_ms.summary()))
    print("input RTT / ping    :", SampleSet.fmt(stats.input_rtt_ms.summary()))


def _set_keep_awake(enable: bool) -> bool:
    """Keep Windows (and its display sleep policy) from sleeping while the host
    runs. No-op on other systems. Returns True if the call succeeded."""
    if sys.platform != "win32":
        return False
    import ctypes

    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001
    flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) if enable else ES_CONTINUOUS
    return bool(ctypes.windll.kernel32.SetThreadExecutionState(flags))


def _parse_hostport(value: str):
    """Parse 'host:port' into (host, port). Raises ValueError on bad input."""
    host, sep, port_text = value.rpartition(":")
    if not sep or not host:
        raise ValueError("expected HOST:PORT")
    port = int(port_text)
    if not 1 <= port <= 65535:
        raise ValueError("port must be 1..65535")
    return host, port


def cmd_host(args) -> int:
    if bool(args.relay) != bool(args.room):
        print("[host] use --relay HOST:PORT and --room CODE together", flush=True)
        return 2
    relay_addr = None
    if args.relay:
        try:
            relay_addr = _parse_hostport(args.relay)
        except ValueError as exc:
            print(f"[host] bad --relay: {exc}", flush=True)
            return 2
    # Without --code the host uses the saved pairing file: the host id and
    # code stay the same across restarts, and the host stays ready after a
    # client disconnects.
    pairing_path = None if args.code else default_pairing_path()
    lock = None
    if pairing_path is not None:
        lock = acquire_instance_lock()
        if lock is None:
            print("[host] another host is already running; exiting", flush=True)
            return 3
    cfg = HostConfig(
        bind=args.bind,
        port=args.port,
        width=args.width,
        height=args.height,
        fps=args.fps,
        bitrate=args.bitrate,
        capture=args.capture,
        injector=args.injector,
        code=args.code or None,
        encoder=args.encoder,
        pairing_path=str(pairing_path) if pairing_path else None,
        stop_on_close=bool(args.code),
        idle_timeout=0.0 if args.code else 8.0,
        lan_beacon=bool(getattr(args, "lan_beacon", True)),
        helper_port=0 if args.no_helper else args.helper_port,
        relay_addr=relay_addr,
        relay_room=args.room or None,
    )
    host = Host(cfg)
    info = host.pairing_info()
    print("PAIRING", json.dumps(info), flush=True)
    if pairing_path is not None:
        print(f"[host] saved pairing: {pairing_path}", flush=True)
    if args.no_keep_awake:
        keep_awake = False
    else:
        keep_awake = _set_keep_awake(True)
        if keep_awake:
            print("[host] keeping the laptop awake while running", flush=True)
    host.start()

    # Windows tray icon (#57): state, pause, open log, restart, stop.
    stop_event = threading.Event()
    restart_event = threading.Event()
    tray = None
    if sys.platform == "win32" and not getattr(args, "no_tray", False):
        try:
            from .tray import WinTray

            log_path = os.path.join(
                os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
                "RemoteControl",
                "host.log",
            )

            def _open_log() -> None:
                if os.path.exists(log_path):
                    os.startfile(log_path)  # type: ignore[attr-defined]

            tray = WinTray(
                host=host,
                log_path=log_path,
                on_pause=lambda: host.set_paused(not host.paused),
                on_log=_open_log,
                on_restart=restart_event.set,
                on_stop=stop_event.set,
            )
            tray.start()
        except Exception as exc:
            print(f"[host] tray not started: {exc!r}", flush=True)
            tray = None

    try:
        end = time.monotonic() + args.duration if args.duration > 0 else None
        while True:
            time.sleep(1.0)
            if stop_event.is_set() or restart_event.is_set():
                break
            if pairing_path is not None and sync_pairing(host, pairing_path):
                print("PAIRING", json.dumps(host.pairing_info()), flush=True)
            snap = host.stats_snapshot()
            print("[host]", json.dumps(snap), flush=True)
            if end is not None and time.monotonic() >= end:
                break
    except KeyboardInterrupt:
        pass
    finally:
        if tray is not None:
            tray.stop()
        if keep_awake:
            _set_keep_awake(False)
        host.stop()
        if lock is not None:
            try:
                lock.close()
            except OSError:
                pass
    if restart_event.is_set():
        # Start a fresh host process with the same command line, then exit.
        flags = 0
        if sys.platform == "win32":
            flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | NEW_PROCESS_GROUP
        subprocess.Popen(
            [sys.executable, "-m", "remotecontrol", *sys.argv[1:]],
            cwd=os.getcwd(),
            creationflags=flags,
        )
    return 0


def cmd_client(args) -> int:
    if bool(args.relay) != bool(args.room):
        print("[client] use --relay HOST:PORT and --room CODE together", flush=True)
        return 2
    relay_addr = None
    if args.relay:
        try:
            relay_addr = _parse_hostport(args.relay)
        except ValueError as exc:
            print(f"[client] bad --relay: {exc}", flush=True)
            return 2
    client = PhoneClient(
        host=args.host,
        port=args.port,
        code=args.code,
        host_id_hex=args.host_id.replace("-", ""),
        relay_addr=relay_addr,
        room=args.room or None,
        idle_after_s=args.idle_after,
        adaptive=args.adaptive,
    )
    if not client.connect(timeout_s=3.0):
        print("handshake failed", file=sys.stderr)
        return 2
    print(
        f"connected: screen={client.info.width}x{client.info.height}@{client.info.fps} "
        f"handshake={client.info.handshake_ms:.1f}ms session={client.session:#x} "
        f"path={client.path}"
    )
    stats = client.run(duration_s=args.duration, send_inputs=not args.no_input)
    _print_stats(stats)
    print("keyframe requests:", client.keyframe_requests, "decode errors:", client.decode_errors)
    print("inputs lost:", client.input_lost, "pongs:", client.pongs, "cursor updates:", client.cursor_updates)
    if args.save_frame and client.latest_frame is not None:
        frame = client.latest_frame
        h, w = frame.shape[:2]
        with open(args.save_frame, "wb") as f:
            f.write(b"P6\n%d %d\n255\n" % (w, h))
            f.write(frame[:, :, ::-1].tobytes())  # BGR -> RGB
        print("saved decoded frame to", args.save_frame)
    client.close()
    return 0


def cmd_pairing(args) -> int:
    wanted_port = 0 if args.no_helper else args.helper_port
    if args.no_helper and args.helper_port is not None:
        print("[pairing] use --helper-port N or --no-helper, not both", flush=True)
        return 2
    if wanted_port is not None and not 0 <= wanted_port <= 65535:
        print("[pairing] --helper-port must be 0..65535 (0 = helper off)", flush=True)
        return 2
    if args.rotate:
        info = rotate_code()
        print("[pairing] new code saved; a running host switches to it within a second")
    else:
        info = load_or_create_pairing()
    if wanted_port is not None:
        info = set_helper_port(wanted_port)
        note = "helper off" if wanted_port == 0 else f"helper port {wanted_port}"
        print(
            f"[pairing] saved: {note}; a running host and helper switch to it "
            "within a second, without a restart",
            flush=True,
        )
    # The MAC is LAN data for the wake feature, shown for manual entry in the
    # phone. It is not a secret and is not stored in pairing.json. The saved
    # helper_port is stored there, so the host and helper can follow it.
    shown = {**info, "mac": lan_mac()}
    print("PAIRING", json.dumps(shown), flush=True)
    print(f"[pairing] file: {default_pairing_path()}", flush=True)
    print(
        f"[pairing] MAC {shown['mac']}  helper port {shown['helper_port']}",
        flush=True,
    )
    return 0


def cmd_helper(args) -> int:
    from .wake import WakeHelper

    pairing_path = default_pairing_path()
    port = args.port
    if port is not None and not 1 <= port <= 65535:
        print("[helper] --port must be 1..65535", flush=True)
        return 2
    if port is None:
        # Follow the helper_port saved in pairing.json, like the host beacon.
        # port=None lets the running helper follow later changes too.
        saved_port = load_or_create_pairing(pairing_path)["helper_port"]
        if saved_port == 0:
            print(
                "[helper] helper is off (helper_port 0 in pairing.json); not starting",
                flush=True,
            )
            print(
                "[helper] turn it on with: python -m remotecontrol pairing --helper-port 47822",
                flush=True,
            )
            return 2
    lock = acquire_instance_lock(pairing_path.with_name("helper.lock"))
    if lock is None:
        print("[helper] another helper is already running; exiting", flush=True)
        return 3
    helper = WakeHelper(bind=args.bind, port=port, pairing_path=str(pairing_path))
    keep_awake = False
    if args.keep_awake:
        keep_awake = _set_keep_awake(True)
        if keep_awake:
            print("[helper] keeping the laptop awake", flush=True)
    helper.start()
    print(
        f"[helper] listening on {helper.address[0]}:{helper.address[1]} "
        f"host_id={helper.host_id.hex()}",
        flush=True,
    )
    try:
        while True:
            time.sleep(1.0)
            print(
                f"[helper] acks={helper.acks_sent} dropped={helper.dropped} "
                f"hosts_started={helper.hosts_started}",
                flush=True,
            )
    except KeyboardInterrupt:
        pass
    finally:
        if keep_awake:
            _set_keep_awake(False)
        helper.stop()
        try:
            lock.close()
        except OSError:
            pass
    return 0


def cmd_relay(args) -> int:
    relay = RelayServer(bind=args.bind, port=args.port)
    relay.start()
    print(f"relay listening on {relay.address[0]}:{relay.address[1]}", flush=True)
    try:
        while True:
            time.sleep(1.0)
            print(f"[relay] rooms={len(relay.rooms)} forwarded={relay.forwarded}", flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        relay.stop()
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="remotecontrol")
    sub = p.add_subparsers(dest="cmd", required=True)

    h = sub.add_parser("host", help="run the laptop agent")
    h.add_argument("--bind", default="127.0.0.1")
    h.add_argument("--port", type=int, default=47800)
    h.add_argument("--width", type=int, default=1280)
    h.add_argument("--height", type=int, default=720)
    h.add_argument("--fps", type=int, default=60)
    h.add_argument("--bitrate", type=int, default=4_000_000)
    h.add_argument("--capture", default="auto")
    h.add_argument("--injector", default="auto")
    h.add_argument("--code", default="")
    h.add_argument("--encoder", default="auto", help="auto, libx264, h264_qsv, h264_nvenc, h264_amf, h264_mf")
    h.add_argument("--no-keep-awake", action="store_true", help="do not block laptop sleep")
    h.add_argument("--lan-beacon", dest="lan_beacon", action="store_true", default=True, help="broadcast a LAN beacon so the phone can find this laptop")
    h.add_argument("--no-lan-beacon", dest="lan_beacon", action="store_false", help="disable the LAN beacon")
    h.add_argument("--helper-port", type=int, default=None, help="wake helper port in the LAN beacon; 0 = helper off (default: the saved value, 47822)")
    h.add_argument("--no-helper", action="store_true", help="wake helper is off for this run; the beacon shows helper port 0")
    h.add_argument("--relay", default="", help="relay server HOST:PORT (with --room); lets the phone find this host and fall back to the relay")
    h.add_argument("--room", default="", help="relay room code (with --relay), for example a short random string")
    h.add_argument("--duration", type=float, default=0.0, help="seconds; 0 = run until stopped")
    h.add_argument("--no-tray", action="store_true", help="do not show the Windows tray icon")
    h.set_defaults(func=cmd_host)

    pr = sub.add_parser("pairing", help="show the saved host id and code; --rotate makes a new code")
    pr.add_argument("--rotate", action="store_true", help="replace the pairing code and keep the host id")
    pr.add_argument("--helper-port", type=int, default=None, help="save the wake helper port shown to the phone; 0 = helper off (default 47822)")
    pr.add_argument("--no-helper", action="store_true", help="save helper port 0 (wake helper off)")
    pr.set_defaults(func=cmd_pairing)

    c = sub.add_parser("client", help="run the phone-side reference client")
    c.add_argument("--host", default="127.0.0.1")
    c.add_argument("--port", type=int, default=47800)
    c.add_argument("--code", required=True)
    c.add_argument("--host-id", required=True, dest="host_id")
    c.add_argument("--duration", type=float, default=6.0)
    c.add_argument("--no-input", action="store_true")
    c.add_argument("--relay", default="", help="relay server HOST:PORT (with --room); try a direct path first, then fall back to the relay")
    c.add_argument("--room", default="", help="relay room code (with --relay)")
    c.add_argument("--adaptive", action="store_true", help="lower fps and bitrate on loss or high RTT, raise them on recovery")
    c.add_argument("--idle-after", type=float, default=0.0, help="seconds without input before the host pauses frames; 0 = off")
    c.add_argument("--save-frame", default="")
    c.set_defaults(func=cmd_client)

    w = sub.add_parser("helper", help="run the wake helper on the saved helper port (UDP 47822 by default)")
    w.add_argument("--bind", default="0.0.0.0")
    w.add_argument("--port", type=int, default=None, help="UDP port to listen on, fixed for this run (default: the helper_port saved in pairing.json; 0 there = helper off)")
    w.add_argument("--keep-awake", action="store_true", help="keep the laptop awake while the helper runs")
    w.set_defaults(func=cmd_helper)

    r = sub.add_parser("relay", help="run the UDP rendezvous/relay server")
    r.add_argument("--bind", default="0.0.0.0")
    r.add_argument("--port", type=int, default=47801)
    r.set_defaults(func=cmd_relay)
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
