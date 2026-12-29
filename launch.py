"""Local CLI and desktop entry point. Run with Python in isolated mode."""

import argparse
import os
import sys
from pathlib import Path


class PrivateParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse errors can repeat private paths and unsupported arguments.
        super().error("입력 옵션을 확인하세요. 사용법은 --help로 볼 수 있습니다.")


def main():
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
    from privacy import offline, output_folder, local_path

    sys.addaudithook(offline)
    os.environ["OPENCV_OPENCL_RUNTIME"] = "disabled"
    os.environ["OPENCV_LOG_LEVEL"] = "OFF"
    import framecraft as fc
    from studio_plan import choose

    parser = PrivateParser(
        prog="launch.py", allow_abbrev=False,
        description="Photo Gosu  |  Framecraft Local  |  오프라인 사진 작업실"
    )
    parser.add_argument("--version", action="version", version=fc.VERSION)
    parser.add_argument("--input", nargs="+", type=str, help="처리할 로컬 사진")
    parser.add_argument("--output", help="새 사본을 저장할 로컬 폴더")
    parser.add_argument(
        "--mode", choices=("story", "focus", "soft", "silver", "classic", "original"),
        default="story",
        help="story 추천, classic 2.0 보정, original 보정 없이 사본 저장",
    )
    parser.add_argument("--format", choices=("png16", "png", "jpg"), default="png16")
    parser.add_argument(
        "--angle", type=float, help="수평 조정 각도 -5~5. 0은 자동 수평 끄기"
    )
    parser.add_argument(
        "--radial", type=float, default=0, help="렌즈 왜곡 계수 -0.10~0.10"
    )
    parser.add_argument(
        "--perspective",
        type=float,
        nargs=2,
        default=(0, 0),
        help="가로 세로 원근 계수 각각 -0.09~0.09",
    )
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.mode == "original" and (args.angle or args.radial or any(args.perspective)):
        parser.error("original")
    if args.self_test:
        import numpy as np

        x = np.linspace(0, 1, 128 * 192 * 3, dtype="float32").reshape(128, 192, 3)
        for m in ("story", "soft", "silver"):
            y = fc.develop(x, choose(x, m))
            if not np.isfinite(y).all() or not fc.save_bytes(y, "png16").startswith(
                b"\x89PNG"
            ):
                return 2
        try:
            sys.audit("socket.connect", None, None)
        except PermissionError:
            print("Framecraft Local", fc.VERSION, "OK")
            return 0
        return 2
    if args.input:
        errors = 0
        for i, path in enumerate(args.input, 1):
            x = None
            try:
                folder = local_path(args.output) if args.output else output_folder()
                x, notes = fc.read(local_path(path))
                plan = choose(x, args.mode)
                if args.radial or any(args.perspective) or args.angle is not None:
                    plan = fc.replace(
                        plan,
                        angle=args.angle or 0,
                        radial=args.radial,
                        perspective=tuple(args.perspective),
                        frame=(),
                    )
                result, _, warnings = fc.export(
                    path, folder, x, plan, args.format, None, notes
                )
                print(i, result.name, *warnings)
            except Exception as exc:
                errors += 1
                print(
                    i,
                    type(exc).__name__,
                    "처리 실패. 파일 형식과 로컬 경로를 확인하세요.",
                    file=sys.stderr,
                )
            finally:
                x = None
        return int(errors > 0)
    if len(sys.argv) > 1:
        parser.error("--input 옵션으로 사진을 선택하세요.")
    import studio

    root = studio.tk.Tk()
    root.report_callback_exception = lambda *args: studio.messagebox.showerror(
        "Framecraft", "처리 중 문제가 발생했습니다. 로컬 경로와 파일을 확인하세요."
    )
    app = studio.Studio(root)
    app.r.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
