"""MuMu 12 fast path: screenshots and touches through MuMu's external_renderer_ipc.dll.

The heavy lifting is OAS's ``NemuIpc`` (see ``_oas/nemu_ipc.py``). Back key and
app start still go through adb, exactly like OAS does.
"""
from __future__ import annotations

import logging

import numpy as np

from ..errors import DeviceError
from .adb import AdbDevice
from .base import Device, validate_press_ms

logger = logging.getLogger(__name__)


class NemuDevice(Device):
    name = "nemu_ipc"
    supports_path = True

    def __init__(self, root: str, instance_id: int, adb: AdbDevice | None = None, touch: str = "auto"):
        from ._oas.nemu_ipc import NemuIpc  # Windows only (ctypes DLL)
        from .mumu import find_ipc_dll
        self.ipc = NemuIpc(root, instance_id, ipc_dll=find_ipc_dll(root))
        self.adb = adb
        self.touch = choose_touch(touch, adb)
        if self.touch == "adb":
            self.name = "nemu_ipc+adb_touch"

    def _touch_adb(self) -> bool:
        return self.touch == "adb" and self.adb is not None

    def screenshot(self) -> np.ndarray:
        return self.ipc.screenshot_nemu_ipc()

    def tap(self, x: int, y: int, press_ms: int = 40) -> None:
        if self._touch_adb():
            return self.adb.tap(x, y, press_ms)
        if press_ms and press_ms > 150:
            self.ipc.long_click_nemu_ipc(x, y, duration=press_ms / 1000)
        else:
            # OAS click_nemu_ipc: down, 50-110 ms, tiny jitter, up
            self.ipc.click_nemu_ipc(x, y)

    def assttyys_press(self, x: int, y: int, press_ms: int) -> None:
        press_ms = validate_press_ms(press_ms)
        if self._touch_adb():
            return self.adb.assttyys_press(x, y, press_ms)
        ipc = self.ipc
        primitive = ipc.nemu_ipc
        input_error = None
        try:
            primitive.down(x, y)
            ipc.sleep(press_ms / 1000)
        except BaseException as error:
            input_error = error
            raise
        finally:
            # A failed down may already have dispatched; always attempt release.
            try:
                primitive.up()
            except BaseException as release_error:
                if input_error is not None:
                    raise input_error from release_error
                raise
        # Preserve long_click_nemu_ipc's pause after a successful release.
        ipc.sleep(0.050)

    def swipe(self, p1, p2, duration_ms: int = 400) -> None:
        if self._touch_adb():
            return self.adb.swipe(p1, p2, duration_ms)
        # OAS swipe_nemu_ipc: bezier path from insert_swipe streamed point by point
        self.ipc.swipe_nemu_ipc(p1, p2)

    def assttyys_swipe(self, p1, p2, duration_ms: int) -> None:
        validate_press_ms(duration_ms)
        if self.adb is None:
            raise NotImplementedError("duration-preserving assttyys swipe requires a bound ADB backend")
        # Explicit Shell path, independent of OAS touch; never try IPC first.
        return self.adb.assttyys_swipe(p1, p2, duration_ms)

    def back(self) -> None:
        if self.adb is None:
            raise NotImplementedError("back requires adb")
        self.adb.back()

    def start_app(self, package: str) -> None:
        if self.adb is None:
            raise NotImplementedError("start_app requires adb")
        self.adb.start_app(package)

    def restart_app(self, package: str) -> None:
        if self.adb is None:
            raise DeviceError("游戏重启需要绑定到当前实例的 ADB")
        self.adb.restart_app(package)

    def close_related_apps(self, packages: list[str], mode: str) -> None:
        if self.adb is None:
            raise DeviceError("关闭关联应用需要绑定到当前实例的 ADB")
        self.adb.close_related_apps(packages, mode)

    def app_in_foreground(self, package: str) -> bool:
        return self.adb is not None and self.adb.app_in_foreground(package)

    def close(self) -> None:
        self.ipc.nemu_ipc_release()


def choose_touch(touch: str, adb: AdbDevice | None) -> str:
    """Which channel sends taps and swipes: ``nemu`` (MuMu's dll) or ``adb``.

    v0.1.1 sent taps on MuMu's phone layout through adb because nemu touches landed off-screen
    ((1010,175) -> x=-290). The real cause was a double conversion: the dll already maps frame
    coordinates itself (it knows the display rotation) and ``convert_xy`` mapped them again.
    With ``convert_xy`` now an identity, nemu touch was verified on the phone layout of a real
    MuMu 12 (nx_main), so ``auto`` means ``nemu`` again. ``adb`` stays available as an override
    (instance setting ``nemu_touch: adb``); it needs an adb connection.
    """
    touch = (touch or "auto").lower()
    if touch == "adb" and adb is not None:
        return "adb"
    if touch == "adb":
        logger.warning("nemu_touch: adb 需要 adb 连接，没有 adb，点击仍走 nemu")
    return "nemu"
