"""In-process picker, without shell thumbnails or an application history."""

import os
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from privacy import local_path


def pick(parent, types, *, multiple=False, folders=False):
    dialog = tk.Toplevel(parent)
    dialog.transient(parent)
    dialog.title("로컬 폴더 선택" if folders else "로컬 사진 선택")
    dialog.geometry("750x540")
    dialog.minsize(500, 350)
    dialog.configure(bg="#191b1d")
    dialog.grab_set()
    bar = ttk.Frame(dialog, padding=10)
    bar.pack(fill="x")
    address = tk.StringVar()
    entry = ttk.Entry(bar, textvariable=address, exportselection=False)
    entry.pack(side="left", fill="x", expand=True)
    result = []
    entries = []
    current = None
    status = tk.StringVar()
    panel = ttk.Frame(dialog, padding=(10, 0))
    panel.pack(fill="both", expand=True)
    scroll = ttk.Scrollbar(panel)
    scroll.pack(side="right", fill="y")
    listing = tk.Listbox(
        panel,
        yscrollcommand=scroll.set,
        selectmode="extended" if multiple else "browse",
        exportselection=False,
        activestyle="none",
        bg="#232629",
        fg="#faf6ed",
        selectbackground="#f2be72",
        selectforeground="#101214",
        font=("Malgun Gothic", 11),
        bd=0,
        highlightthickness=0,
    )
    listing.pack(fill="both", expand=True)
    scroll.configure(command=listing.yview)
    footer = ttk.Frame(dialog, padding=10)
    footer.pack(fill="x")
    ttk.Label(footer, textvariable=status).pack(side="left")

    def commit(names):
        try:
            checked = [local_path(n) for n in names]
            if not checked or not all(
                (p.is_dir() if folders else p.is_file() and p.suffix.lower() in types)
                for p in checked
            ):
                raise ValueError
        except (OSError, ValueError):
            status.set("로컬 사진 또는 폴더를 확인하세요.")
            return
        result.extend(checked)
        dialog.destroy()

    def go(name):
        nonlocal current
        try:
            path = local_path(name)
            if not folders and path.is_file():
                commit([path])
                return
            rows = []
            with os.scandir(path) as it:
                for item in it:
                    if item.name.startswith("."):
                        continue
                    try:
                        if item.is_dir(follow_symlinks=False):
                            rows.append((0, item.name))
                        elif (
                            not folders
                            and Path(item.name).suffix.lower() in types
                            and item.is_file(follow_symlinks=False)
                        ):
                            rows.append((1, item.name))
                    except OSError:
                        continue
        except (OSError, ValueError):
            status.set("열 수 없습니다. 동기화되지 않는 로컬 폴더를 선택하세요.")
            return
        current = path
        address.set(str(path))
        entry.xview_moveto(1)
        listing.delete(0, "end")
        entries.clear()
        for kind, label in sorted(rows, key=lambda x: (x[0], x[1].casefold())):
            entries.append((kind, path / label))
            listing.insert("end", ("     " if kind else "▸   ") + label)
        status.set(
            "동기화되지 않는 내 폴더인지 확인하세요."
            if folders
            else (
                "Ctrl 또는 Shift로 여러 장 선택"
                if multiple
                else "사진을 선택하거나 위에 경로를 입력하세요."
            )
        )

    def chosen(event=None):
        selection = [entries[i] for i in listing.curselection()]
        if len(selection) == 1 and selection[0][0] == 0:
            go(selection[0][1])
        elif selection and all(k for k, p in selection):
            commit([p for k, p in selection])

    def visit(event=None):
        go(address.get().strip().strip('"'))

    entry.bind("<Return>", visit)
    listing.bind("<Double-Button-1>", chosen)
    listing.bind("<Return>", chosen)
    dialog.bind("<Escape>", lambda _: dialog.destroy())
    ttk.Button(bar, text="이동", command=visit).pack(side="left")
    ttk.Button(
        bar, text="상위 폴더", command=lambda: go(current.parent) if current else None
    ).pack(side="left")
    ttk.Button(footer, text="취소", command=dialog.destroy).pack(side="right")

    def confirm():
        if current and str(current) == address.get():
            if folders:
                commit([current])
            else:
                chosen()
        else:
            visit()

    ttk.Button(footer, text="현재 폴더" if folders else "열기", command=confirm).pack(
        side="right"
    )
    go(Path.home())
    entry.focus_set()
    parent.wait_window(dialog)
    if multiple:
        return result
    return result[0] if result else None
