"""Announces '_distress._tcp' on the local network so devices find the server without a typed address."""
import socket

try:
    from zeroconf import ServiceInfo
    from zeroconf.asyncio import AsyncZeroconf
except ImportError:
    AsyncZeroconf = None


def local_ip(forced=""):
    """This computer's address on the local network (the one the ESP32 can reach)."""
    if forced:
        return forced
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))     # sends nothing; just picks the outgoing network
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Announcer:
    def __init__(self, log):
        self.log = log
        self.azc = None
        self.info = None
        self.state = "off"
        self.address = None

    async def start(self, port, forced_ip=""):
        if AsyncZeroconf is None:
            self.state = "zeroconf not installed"
            self.log("warn", "mDNS off: the zeroconf package is not installed. Devices need the address typed in.")
            return
        ip = local_ip(forced_ip)
        host = socket.gethostname().split(".")[0]
        self.info = ServiceInfo(
            "_distress._tcp.local.",
            f"Distress server {host}._distress._tcp.local.",
            addresses=[socket.inet_aton(ip)],
            port=port,
            properties={"path": "/api/alert"},
        )
        self.azc = AsyncZeroconf()
        try:
            await self.azc.async_register_service(self.info, allow_name_change=True)
            self.state, self.address = "announcing", f"{ip}:{port}"
            self.log("info", f"Announcing _distress._tcp at {ip}:{port}")
            if ip.startswith(("127.", "169.254.")):
                self.log("warn", f"Announced address {ip} is not reachable from WiFi. Set 'Announce IP' in Settings.")
        except Exception as e:
            self.state = f"failed ({type(e).__name__})"
            self.log("warn", f"Could not announce on the local network ({type(e).__name__}). "
                             "Devices will need the address typed in.")
            self.info = None

    async def stop(self):
        if self.azc:
            if self.info:
                try:
                    await self.azc.async_unregister_service(self.info)
                except Exception:
                    pass
            await self.azc.async_close()
        self.azc, self.info, self.state = None, None, "off"
