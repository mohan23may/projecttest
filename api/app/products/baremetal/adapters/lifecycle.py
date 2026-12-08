"""LifecycleAdapter (programme B.2, B.6, B.7): talks to a host's management controller.

`redfish` is a real DMTF Redfish client (ComputerSystem, UpdateService firmware inventory and SimpleUpdate,
ComputerSystem.Reset, boot source override, Bios.ResetBios, Drive.SecureErase, Manager NetworkProtocol). It is tested
against sushy-tools' emulator with its fake driver and against recorded Redfish JSON. `nico` (NVIDIA NCX Infra
Controller) and `bcm` (Base Command Manager) are not built: no API reference is available here.
"""
from contextlib import closing
from typing import Protocol

import httpx

from .... import config

# Firmware every tenant-ready host must run (B.2). Versions are illustrative; operations own the real baseline.
FIRMWARE_BASELINE = {"BIOS": "2.4.1", "BMC": "7.10", "GPU": "96.00.A5", "NIC": "28.43.1014"}


class LifecycleAdapter(Protocol):
    def discover(self, bmc_address: str) -> dict: ...                       # system, serial, power, health, firmware
    def apply_firmware(self, bmc_address: str, baseline: dict) -> dict: ...  # returns the firmware after the update
    def power(self, bmc_address: str, action: str) -> None: ...             # On | ForceOff | ForceRestart | GracefulRestart
    def set_boot(self, bmc_address: str, target: str, once: bool = True) -> None: ...   # Pxe | Hdd | UefiHttp
    def sanitise(self, bmc_address: str) -> list[dict]: ...                 # steps: {step, ok, required, detail}


class MockLifecycle:
    """Records what it was asked to do. Hosts start on old firmware; `fail_sanitise` holds BMC addresses whose wipe
    fails, `power_states` the last power action per BMC."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.firmware: dict[str, dict] = {}
        self.power_states: dict[str, str] = {}
        self.boot: dict[str, str] = {}
        self.fail_sanitise: set[str] = set()
        self.serials: dict[str, str] = {}      # bmc -> serial the controller reports; default: whatever the caller expects

    def discover(self, bmc_address):
        self.calls.append(("discover", bmc_address))
        fw = self.firmware.setdefault(bmc_address, {"BIOS": "2.1.0", "BMC": "7.02", "GPU": "96.00.61", "NIC": "28.39.1002"})
        return {"system_id": "System.Embedded.1", "serial": self.serials.get(bmc_address), "manufacturer": "Mock",
                "model": "Mock GPU server", "power_state": self.power_states.get(bmc_address, "Off"), "health": "OK",
                "firmware": dict(fw)}

    def apply_firmware(self, bmc_address, baseline):
        self.calls.append(("apply_firmware", bmc_address))
        self.firmware[bmc_address] = dict(baseline)
        return dict(baseline)

    def power(self, bmc_address, action):
        self.calls.append(("power", bmc_address, action))
        self.power_states[bmc_address] = "Off" if action in ("ForceOff", "GracefulShutdown") else "On"

    def set_boot(self, bmc_address, target, once=True):
        self.calls.append(("set_boot", bmc_address, target, once))
        self.boot[bmc_address] = target

    def sanitise(self, bmc_address):
        self.calls.append(("sanitise", bmc_address))
        ok = bmc_address not in self.fail_sanitise
        return [{"step": "bios_reset", "ok": True, "required": True, "detail": "BIOS settings reset to defaults"},
                {"step": "drive_secure_erase", "ok": ok, "required": True,
                 "detail": "NVMe cryptographic erase on all drives" if ok else "drive 2 did not confirm erase"},
                {"step": "firmware_reflash", "ok": True, "required": True, "detail": "firmware re-applied at baseline"},
                {"step": "bmc_lockdown", "ok": True, "required": True, "detail": "IPMI and host interface disabled; tenant BMC accounts removed"}]


class RedfishLifecycle:
    """`bmc_address` is a host name or URL of the controller, optionally with the system path
    (`https://10.0.0.5/redfish/v1/Systems/1`). Without one the first member of /redfish/v1/Systems is used.
    Credentials come from REDFISH_USERNAME / REDFISH_PASSWORD at call time; nothing is stored."""

    def __init__(self, transport: httpx.BaseTransport | None = None, firmware_repo: str = "http://firmware.internal/baseline",
                 username: str | None = None, password: str | None = None) -> None:
        self.transport = transport
        self.firmware_repo = firmware_repo.rstrip("/")
        self.username = config.REDFISH_USERNAME if username is None else username
        self.password = config.REDFISH_PASSWORD if password is None else password

    def _client(self, bmc_address: str) -> tuple[httpx.Client, str]:
        addr = bmc_address if "://" in bmc_address else f"https://{bmc_address}"
        base, _, system = addr.partition("/redfish/v1/Systems/")
        auth = (self.username, self.password) if self.username else None
        c = httpx.Client(base_url=base.rstrip("/"), auth=auth, verify=config.REDFISH_VERIFY_TLS, timeout=30,
                         transport=self.transport, trust_env=False, headers={"Accept": "application/json"})
        if system:
            return c, f"/redfish/v1/Systems/{system.strip('/')}"
        r = c.get("/redfish/v1/Systems")
        r.raise_for_status()
        return c, r.json()["Members"][0]["@odata.id"]

    @staticmethod
    def _manager(c: httpx.Client, system: dict) -> str | None:
        links = (system.get("Links") or {}).get("ManagedBy") or []
        if links:
            return links[0]["@odata.id"]
        r = c.get("/redfish/v1/Managers")
        members = r.json().get("Members", []) if r.status_code == 200 else []
        return members[0]["@odata.id"] if members else None

    def _firmware(self, c: httpx.Client, system: dict) -> dict:
        """UpdateService FirmwareInventory when the controller has it; else the system's BIOS and the BMC's version."""
        fw: dict = {}
        r = c.get("/redfish/v1/UpdateService/FirmwareInventory")
        if r.status_code == 200:
            for m in r.json().get("Members", []):
                item = c.get(m["@odata.id"]).json()
                fw[item.get("Id") or item.get("Name")] = item.get("Version")
            return fw
        if system.get("BiosVersion"):
            fw["BIOS"] = system["BiosVersion"]
        mgr = self._manager(c, system)
        if mgr:
            m = c.get(mgr)
            if m.status_code == 200 and m.json().get("FirmwareVersion"):
                fw["BMC"] = m.json()["FirmwareVersion"]
        return fw

    def discover(self, bmc_address):
        c, path = self._client(bmc_address)
        with closing(c):
            r = c.get(path)
            r.raise_for_status()
            s = r.json()
            return {"system_id": s.get("Id"), "serial": s.get("SerialNumber"), "manufacturer": s.get("Manufacturer"),
                    "model": s.get("Model"), "power_state": s.get("PowerState"),
                    "health": (s.get("Status") or {}).get("Health"), "uuid": s.get("UUID"), "name": s.get("Name"),
                    "firmware": self._firmware(c, s)}

    def apply_firmware(self, bmc_address, baseline):
        """One UpdateService.SimpleUpdate per component that differs from the baseline; returns the inventory after."""
        c, path = self._client(bmc_address)
        with closing(c):
            s = c.get(path).json()
            current = self._firmware(c, s)
            for component, version in baseline.items():
                if current.get(component) != version:
                    r = c.post("/redfish/v1/UpdateService/Actions/UpdateService.SimpleUpdate",
                               json={"ImageURI": f"{self.firmware_repo}/{component}-{version}.bin", "Targets": [path],
                                     "TransferProtocol": "HTTP"})
                    r.raise_for_status()
            return self._firmware(c, c.get(path).json())

    def power(self, bmc_address, action):
        c, path = self._client(bmc_address)
        with closing(c):
            c.post(f"{path}/Actions/ComputerSystem.Reset", json={"ResetType": action}).raise_for_status()

    def set_boot(self, bmc_address, target, once=True):
        c, path = self._client(bmc_address)
        with closing(c):
            c.patch(path, json={"Boot": {"BootSourceOverrideTarget": target,
                                         "BootSourceOverrideEnabled": "Once" if once else "Continuous"}}).raise_for_status()

    def sanitise(self, bmc_address):
        """Reset BIOS settings, secure-erase drives where the controller supports it, boot the wipe image over the network
        (the wipe image erases what the controller cannot and re-applies firmware), and lock the management interface.
        A step the controller does not support is reported as not ok rather than skipped silently."""
        c, path = self._client(bmc_address)
        steps = []
        with closing(c):
            system = c.get(path).json()
            bios = (system.get("Bios") or {}).get("@odata.id") or f"{path}/Bios"
            b = c.get(bios)
            target = ((b.json().get("Actions") or {}).get("#Bios.ResetBios") or {}).get("target") if b.status_code == 200 else None
            ok = bool(target) and c.post(target, json={}).status_code < 300
            steps.append({"step": "bios_reset", "ok": ok, "required": False,
                          "detail": "Bios.ResetBios accepted" if ok else f"Bios.ResetBios not supported (HTTP {b.status_code})"})
            erased, total = 0, 0
            st = c.get((system.get("Storage") or {}).get("@odata.id") or f"{path}/Storage")
            if st.status_code == 200:
                for m in st.json().get("Members", []):
                    for d in c.get(m["@odata.id"]).json().get("Drives", []):
                        total += 1
                        drive = c.get(d["@odata.id"]).json()
                        t = ((drive.get("Actions") or {}).get("#Drive.SecureErase") or {}).get("target")
                        if t and c.post(t, json={}).status_code < 300:
                            erased += 1
            steps.append({"step": "drive_secure_erase", "ok": total > 0 and erased == total, "required": False,
                          "detail": f"{erased} of {total} drives erased by the controller; the wipe image erases the rest"})
            r1 = c.patch(path, json={"Boot": {"BootSourceOverrideTarget": "Pxe", "BootSourceOverrideEnabled": "Once"}})
            r2 = c.post(f"{path}/Actions/ComputerSystem.Reset", json={"ResetType": "ForceRestart"})
            steps.append({"step": "boot_wipe_image", "ok": r1.status_code < 300 and r2.status_code < 300, "required": True,
                          "detail": "network boot into the wipe image (erase and firmware re-flash)"})
            mgr = self._manager(c, system)
            r = c.patch(f"{mgr}/NetworkProtocol", json={"IPMI": {"ProtocolEnabled": False}}) if mgr else None
            ok = r is not None and r.status_code < 300
            steps.append({"step": "bmc_lockdown", "ok": ok, "required": True,
                          "detail": "IPMI disabled on the manager" if ok else
                          f"Manager NetworkProtocol not available (HTTP {r.status_code if r is not None else 'none'})"})
        return steps


class NotBuiltNICo:
    def __getattr__(self, name):
        raise NotImplementedError("NVIDIA NICo lifecycle adapter is blocked until NVIDIA supplies the NICo API reference "
                                  "and partner access (programme 3.1, B.2)")


class NotBuiltBaseCommandManager:
    def __getattr__(self, name):
        raise NotImplementedError("Base Command Manager adapter is blocked until a licensed BCM head node and its API "
                                  "reference are available (programme 3.1, B.2)")


_instance = None


def get_lifecycle() -> LifecycleAdapter:
    global _instance
    if _instance is None:
        kind = config.BM_LIFECYCLE_ADAPTER
        _instance = (RedfishLifecycle() if kind == "redfish" else NotBuiltNICo() if kind == "nico"
                     else NotBuiltBaseCommandManager() if kind == "bcm" else MockLifecycle())
    return _instance
