import socket
from mcrcon import MCRcon, MCRconException


class RconError(Exception):
    pass


def send_command(host: str, port: int, password: str, command: str, timeout: int = 5) -> str:
    try:
        with MCRcon(host, password, port=port, timeout=timeout) as rcon:
            return rcon.command(command)
    except (MCRconException, OSError, socket.timeout) as e:
        raise RconError(str(e)) from e


# ── broadcast helpers ───────────────────────────────────────────────────────

def broadcast_say(host: str, port: int, password: str, message: str) -> None:
    send_command(host, port, password, f"say {message}")


def broadcast_title(host: str, port: int, password: str, title: str, subtitle: str = "") -> None:
    send_command(host, port, password, f'title @a title {{"text":"{title}"}}')
    if subtitle:
        send_command(host, port, password, f'title @a subtitle {{"text":"{subtitle}"}}')


def broadcast_countdown(host: str, port: int, password: str, seconds: int, reason: str = "server restart") -> None:
    if seconds >= 60:
        minutes = seconds // 60
        msg = f"[Server] {reason} in {minutes} minute{'s' if minutes != 1 else ''}!"
    else:
        msg = f"[Server] {reason} in {seconds} second{'s' if seconds != 1 else ''}!"
    broadcast_say(host, port, password, msg)
    broadcast_title(host, port, password, f"{seconds}s", reason)
