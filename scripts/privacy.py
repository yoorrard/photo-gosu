"""Path policy for the stand-alone, local-only application."""

import os
import stat
import sys
from pathlib import Path


def local_path(path):
    raw = os.fspath(path)
    if (
        not raw
        or raw.replace("\\", "/").startswith("//")
        or "://" in raw
        or "\x00" in raw
    ):
        raise ValueError("로컬 디스크 경로가 필요합니다.")
    if sys.platform == "win32":
        from pathlib import PureWindowsPath

        win = PureWindowsPath(raw)
        for part in win.parts:
            if part not in (win.anchor, "..", ".") and (
                part.endswith((" ", "."))
                or PureWindowsPath(part).is_reserved()
                or ":" in part
            ):
                raise ValueError("장치명 또는 잘못된 경로입니다.")
    p = Path(os.path.abspath(raw))
    if sys.platform == "win32":
        import ctypes

        if (
            len(p.drive) != 2
            or ":" in str(p)[2:]
            or ctypes.windll.kernel32.GetDriveTypeW(p.anchor) not in (2, 3, 6)
        ):
            raise ValueError("로컬 디스크만 사용하세요.")
        for key in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
            if os.getenv(key) and p.is_relative_to(Path(os.environ[key])):
                raise ValueError("동기화되지 않는 로컬 폴더를 사용하세요.")
    for part in [*reversed(p.parents), p]:
        try:
            st = part.lstat()
        except FileNotFoundError:
            break
        if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
            raise ValueError("바로가기, 연결 폴더 및 온라인 파일을 사용할 수 없습니다.")
        if not (stat.S_ISDIR(st.st_mode) or stat.S_ISREG(st.st_mode)):
            raise ValueError("일반 파일 또는 디렉터리만 사용할 수 있습니다.")
    return p


def output_folder():
    base = (
        Path(os.environ["LOCALAPPDATA"])
        if sys.platform == "win32"
        else Path.home() / ".local" / "share"
    )
    return local_path(base / "Framecraft" / "Prints")


def offline(event, args):
    if event.startswith("socket.") or event in (
        "subprocess.Popen",
        "os.system",
        "os.exec",
        "os.posix_spawn",
    ):
        raise PermissionError("네트워크 연결은 비활성화되어 있습니다.")
