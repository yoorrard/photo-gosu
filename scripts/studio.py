"""Desktop front end for launch.py."""

import os
import secrets
import sys
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import messagebox, ttk
from picker import pick

import framecraft as fc
from PIL import Image, ImageTk
from privacy import local_path, output_folder
from studio_plan import choose as plan_for
from studio_plan import guide

BG, PANEL, TEXT, SOFT, ACCENT = "#131516", "#222629", "#f4f2ec", "#b4bcbf", "#f4c378"
CONTROLS = [
    ("strength", "강도", 0, 100, 82),
    ("ev", "노출", -200, 200, 0),
    ("warmth", "온기", -100, 100, 0),
    ("saturation", "채도", 0, 180, 100),
    ("detail", "질감", 0, 180, 100),
    ("glare", "빛 번짐 억제", 0, 100, 85),
    ("grain", "입자", 0, 100, 0),
    ("match", "참조 반영", 0, 100, 45),
]


class Studio:
    def __init__(self, root):
        self.r = root
        root.title("Photo Gosu   /   Framecraft Local 2.1.1   /   오프라인 사진 작업실")
        root.geometry(
            f"{min(1240, root.winfo_screenwidth() - 60)}x{min(840, root.winfo_screenheight() - 90)}"
        )
        root.minsize(840, 580)
        root.configure(bg=BG)
        self.path = self.thumb = self.edited = self.ref = self.timer = None
        self.original = False
        self.rendered = None
        self.split = False
        self.divider = 0.50
        self.saved = None
        self.pending = False
        self.expanded = False
        self.serial = 0
        self.spots = []
        self.targets = []
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.font = "맑은 고딕" if sys.platform == "win32" else "sans-serif"
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "TCombobox",
            foreground=TEXT,
            fieldbackground="#353b3f",
            background="#353b3f",
            arrowcolor=ACCENT,
            lightcolor=PANEL,
            darkcolor=PANEL,
            bordercolor=PANEL,
            padding=5,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", "#353b3f")],
            foreground=[("readonly", TEXT)],
            selectbackground=[("readonly", "#353b3f")],
            selectforeground=[("readonly", TEXT)],
        )
        style.configure(
            "Horizontal.TProgressbar",
            troughcolor=BG,
            background=ACCENT,
            borderwidth=0,
            lightcolor=ACCENT,
            darkcolor=ACCENT,
        )

        def label(p, t, size=10, fg=TEXT, bold=False, **kw):
            return tk.Label(
                p,
                text=t,
                bg=p.cget("bg"),
                fg=fg,
                font=(self.font, size, "bold" if bold else "normal"),
                **kw,
            )

        def button(p, t, cmd, hot=False):
            return tk.Button(
                p,
                text=t,
                command=cmd,
                fg=BG if hot else TEXT,
                bg=ACCENT if hot else "#353b3f",
                activebackground="#dcc39a",
                activeforeground=BG,
                relief="flat",
                borderwidth=0,
                cursor="hand2",
                font=(self.font, 10, "bold"),
                padx=10,
                pady=6,
            )

        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", padx=16, pady=12)
        logo = tk.Canvas(head, width=30, height=30, bg=BG, highlightthickness=0)
        logo.pack(side="left", padx=(0, 6))
        for x, y, sx, sy in [
            (3, 3, 1, 1),
            (27, 3, -1, 1),
            (27, 27, -1, -1),
            (3, 27, 1, -1),
        ]:
            logo.create_line(x + sx * 8, y, x, y, x, y + sy * 8, width=2, fill=ACCENT)
        logo.create_oval(10, 10, 20, 20, fill=ACCENT, outline="")
        label(head, "Framecraft", 16, TEXT, True).pack(side="left", padx=(0, 20))
        button(head, "사진 열기", self.choose).pack(side="left")
        self.status = label(
            root,
            "오프라인  ·  원본 유지  ·  촬영 정보 없이 별도 저장",
            10,
            SOFT,
            anchor="w",
        )
        self.status.pack(side="bottom", fill="x", padx=18, pady=8)
        self.bar = tk.Frame(root, bg=BG)
        self.progress = ttk.Progressbar(root, mode="indeterminate", length=210)
        self.progress.pack(side="top", fill="x", padx=16, pady=(0, 6))
        hold = button(self.bar, "길게 눌러 원본", None)
        hold.pack(side="left", padx=8)
        hold.bind("<ButtonPress-1>", lambda _: self.compare(True))
        hold.bind("<ButtonRelease-1>", lambda _: self.compare(False))
        self.split_button = button(self.bar, "전후 비교", self.toggle_split)
        self.split_button.pack(side="left", padx=(0, 12))
        self.filter_button = button(self.bar, "필터 보기", self.gallery)
        self.filter_button.pack(side="left")
        button(self.bar, "예술 보정", lambda: self.gallery(True)).pack(
            side="left", padx=(8, 0)
        )
        self.filter_button.config(state="disabled")
        self.region = button(self.bar, "부분 보정", self.region_mode)
        self.region.pack(side="left", padx=8)
        self.tune = button(self.bar, "세부 조정", self.toggle)
        self.tune.pack(side="left")
        button(self.bar, "초기화", self.reset).pack(side="left", padx=8)
        self.folder_button = button(
            self.bar,
            "저장 폴더 열기",
            lambda: (
                os.startfile(local_path(self.saved.parent))
                if sys.platform == "win32"
                else messagebox.showinfo("폴더", str(self.saved.parent))
            ),
        )
        self.art_button = button(head, "작품 완성", self.artwork, True)
        self.art_button.pack(side="right", padx=(6, 0))
        self.art_button.config(state="disabled")
        self.finish_button = button(head, "자동 완성", self.finish)
        self.finish_button.pack(side="right", padx=(6, 0))
        self.finish_button.config(state="disabled")
        self.save_button = button(head, "현재 보정 저장", self.save)
        self.save_button.pack(side="right")
        self.save_button.config(state="disabled")
        side = self.side = tk.Frame(root, bg=PANEL, width=306)
        side.pack_propagate(False)
        scroll = self.scroll = tk.Canvas(
            side, bg=PANEL, highlightthickness=0, width=286
        )
        bar = ttk.Scrollbar(side, orient="vertical", command=scroll.yview)
        scroll.config(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        scroll.pack(side="left", fill="both", expand=True)
        tools = tk.Frame(scroll, bg=PANEL)
        window = scroll.create_window(0, 0, window=tools, anchor="nw")
        scroll.bind("<Configure>", lambda e: scroll.itemconfig(window, width=e.width))
        tools.bind(
            "<Configure>", lambda _: scroll.configure(scrollregion=scroll.bbox("all"))
        )
        root.bind_all(
            "<MouseWheel>",
            lambda e: scroll.yview_scroll(-1 if e.delta > 0 else 1, "units"),
        )
        panel = tk.Frame(tools, bg=PANEL)
        panel.pack(fill="x", padx=14, pady=12)
        self.hist = tk.Canvas(panel, bg=BG, height=64, highlightthickness=0)
        self.hist.pack(fill="x", pady=(0, 10))
        self.why = label(
            panel,
            "스타일",
            10,
            ACCENT,
            True,
            wraplength=245,
            justify="left",
            anchor="w",
        )
        self.why.pack(fill="x", pady=(0, 7))
        self.look = ttk.Combobox(
            panel,
            state="readonly",
            values=list(fc.LABELS.values()),
            font=(self.font, 11),
        )
        self.look.current(0)
        self.look.pack(fill="x")
        self.look.bind(
            "<<ComboboxSelected>>", lambda _: self.select_style(self.look.current())
        )
        button(panel, "자동 보정 3안 비교", lambda: self.gallery(directions=True)).pack(
            fill="x", pady=(7, 0)
        )
        self.editorial = tk.BooleanVar(value=False)
        tk.Checkbutton(
            panel,
            text="작품 톤  ·  주제와 배경 대비",
            variable=self.editorial,
            bg=PANEL,
            fg=TEXT,
            selectcolor=BG,
            activeforeground=ACCENT,
            activebackground=PANEL,
            command=self.schedule,
            font=(self.font, 10),
        ).pack(anchor="w", pady=4)
        self.values = {}
        for key, title, lo, hi, start in CONTROLS:
            row = tk.Frame(panel, bg=PANEL)
            row.pack(fill="x", pady=4)
            label(row, title, 9, SOFT, anchor="w", width=8).pack(side="left")
            v = tk.IntVar(value=start)
            self.values[key] = v
            val = label(row, "", 9, TEXT, anchor="e", width=5)
            val.pack(side="right")

            def update(*_, v=v, val=val):
                val.config(text=f"{v.get() / 100:.2f}")
                self.schedule()

            val.config(text=f"{start / 100:.2f}")
            v.trace_add("write", update)
            tk.Scale(
                row,
                variable=v,
                from_=lo,
                to=hi,
                resolution=1,
                showvalue=0,
                orient="horizontal",
                bg=PANEL,
                activebackground=TEXT,
                troughcolor="#434848",
                highlightthickness=0,
                bd=0,
                sliderlength=13,
                width=12,
                length=88,
                relief="flat",
            ).pack(fill="x", expand=True, pady=6)
        self.face = tk.BooleanVar(value=False)

        rr = tk.Frame(panel, bg=PANEL)
        rr.pack(fill="x", pady=6)
        self.reference_button = button(rr, "참조 사진 추가", self.choose_ref)
        self.reference_button.pack(side="left")
        button(rr, "해제", self.clear_ref).pack(side="right")
        self.region_label = label(panel, "부분 노출", 10, ACCENT, True)
        self.region_label.pack(anchor="w", pady=(9, 3))
        self.mode = ttk.Combobox(
            panel,
            values=[
                "사용 안 함",
                "밝게   +0.40 EV",
                "어둡게   −0.40 EV",
                "주제 지정  ·  자동 완성용 1~2곳",
            ],
            state="readonly",
        )
        self.mode.current(0)
        self.mode.pack(fill="x")
        self.radius = tk.IntVar(value=24)
        tk.Scale(
            panel,
            label="조절 반경 (%)",
            variable=self.radius,
            from_=3,
            to=65,
            orient="horizontal",
            bg=PANEL,
            fg=SOFT,
            troughcolor=BG,
            highlightthickness=0,
            bd=0,
            activebackground=ACCENT,
        ).pack(fill="x")
        self.exclusive = tk.BooleanVar(value=False)
        tk.Checkbutton(
            panel,
            text="선택 영역만 보정 · PNG 저장",
            variable=self.exclusive,
            command=self.schedule,
            bg=PANEL,
            fg=TEXT,
            selectcolor=BG,
            activeforeground=ACCENT,
            activebackground=PANEL,
            font=(self.font, 9),
        ).pack(anchor="w")
        label(
            panel,
            "사진을 클릭해 위치를 지정하세요.\n주제 지정은 자동 완성·작품 추천에 반영됩니다.",
            9,
            SOFT,
            justify="left",
        ).pack(anchor="w", pady=6)
        row = tk.Frame(panel, bg=PANEL)
        row.pack(fill="x")
        button(row, "한 단계 취소", self.undo).pack(side="left")
        button(row, "초기화", self.reset).pack(side="right")
        label(panel, "내보내기", 10, ACCENT, True).pack(anchor="w", pady=(12, 4))
        self.crop = ttk.Combobox(
            panel,
            values=[
                "원본 전체",
                "추천 구도  ·  가장자리 검토",
                *[
                    "인물 집중  ·  위 여백 줄이기"
                    if r == "focus"
                    else r + "  ·  자르기"
                    for r in fc.optics.RATIOS[2:]
                ],
            ],
            state="readonly",
        )
        self.crop.current(0)
        self.crop.pack(fill="x", pady=(0, 6))
        self.crop.bind("<<ComboboxSelected>>", self.schedule)
        self.scale = ttk.Combobox(
            panel, values=["원래 배율", "1.5배 확대", "2배 확대"], state="readonly"
        )
        self.scale.current(0)
        self.scale.pack(fill="x", pady=(0, 6))
        self.scale.bind("<<ComboboxSelected>>", self.schedule)
        self.fmt = ttk.Combobox(
            panel,
            values=["JPEG  ·  고화질", "PNG  ·  8비트", "PNG  ·  16비트"],
            state="readonly",
        )
        self.fmt.current(2)
        self.fmt.pack(fill="x")
        button(panel, "다른 폴더에 저장…", lambda: self.save(True)).pack(
            fill="x", pady=7
        )
        self.canvas = tk.Canvas(root, bg="#0b0d0e", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, padx=16)
        self.canvas.bind("<Configure>", self.draw)
        self.canvas.bind("<Button-1>", self.point)
        self.canvas.bind("<B1-Motion>", self.slide)
        self.canvas.bind("<Motion>", self.cursor)
        self.canvas.bind("<Leave>", lambda _: self.canvas.delete("brush"))
        self.canvas.bind(
            "<Double-Button-1>", lambda _: self.choose() if self.thumb is None else None
        )
        root.bind("<Control-o>", lambda _: self.choose())
        root.bind("<Control-s>", lambda _: self.save())
        root.bind("<Control-z>", lambda _: self.undo())
        root.protocol("WM_DELETE_WINDOW", self.close)

    def toggle(self):
        self.expanded = not self.expanded
        if self.expanded:
            self.side.pack(side="right", fill="y", padx=(0, 16), before=self.canvas)
        else:
            self.side.pack_forget()
            self.mode.current(0)
        self.tune.config(text="조정 닫기" if self.expanded else "세부 조정")
        if self.expanded:
            self.scroll.yview_moveto(0)

    def region_mode(self):
        if self.split:
            self.toggle_split()
        if not self.expanded:
            self.toggle()
        self.mode.current(1)
        self.scroll.yview_moveto(1)
        self.status.config(
            text="밝히려는 곳을 클릭하세요. 오른쪽에서 어둡게 바꾸거나 범위를 조절할 수 있습니다."
        )

    def cursor(self, event):
        c = self.canvas
        c.delete("brush")
        if self.thumb is None or not self.mode.current() or self.original:
            return
        x, y, w, h = self.rect
        if x <= event.x < x + w and y <= event.y < y + h:
            r = 11 if self.mode.current() == 3 else self.radius.get() * 0.01 * min(w, h)
            c.create_oval(
                event.x - r,
                event.y - r,
                event.x + r,
                event.y + r,
                outline=ACCENT,
                width=1,
                tags="brush",
            )
            c.create_text(
                event.x,
                event.y,
                text={1: "+", 2: "−", 3: "◎"}[self.mode.current()],
                fill=ACCENT,
                tags="brush",
            )

    def select_style(self, index):
        self.exclusive.set(False)
        self.look.current(index)
        self.schedule()

    def artwork(self, blind=False):
        """Choose and save an independent interpretation without disturbing manual edits."""
        if self.thumb is None or self.pending:
            return
        dlg = tk.Toplevel(self.r)
        dlg.title("Framecraft   /   블라인드 비교" if blind else "Framecraft   /   작품 완성")
        dlg.configure(bg=BG)
        dlg.transient(self.r)
        dlg.grab_set()
        dlg.bind("<Escape>", lambda _: dlg.destroy())
        title = tk.Label(
            dlg,
            text="빛과 구도를 분석하고 있습니다…",
            font=(self.font, 12, "bold"),
            bg=BG,
            fg=ACCENT,
        )
        title.grid(row=0, column=0, columnspan=3, pady=(20, 8))
        thumb = self.thumb
        targets = tuple(self.targets)
        columns = 3 if blind else 4
        width = max(160, min(460 if blind else 346, (dlg.winfo_screenwidth() - 105) // columns))
        height = max(190, min(420, dlg.winfo_screenheight() - 345))

        def proposals():
            info = self.info

            shots = []
            story = plan_for(thumb, "story", info)
            modes = ("guided", "story") if targets else ("story", "focus")
            choices = ("original", "classic", "story") if blind else (*modes, "soft", "silver")
            for mode in choices:
                if mode == "guided":
                    opts = guide(thumb, story, targets)
                elif mode == "story":
                    opts = story
                else:
                    opts = plan_for(thumb, mode, info)
                if not blind and any(opts == shown for shown, _, _ in shots):
                    continue
                caption = {
                    "guided": "지정한 주제",
                    "story": "추천 2.1" if blind else "추천",
                    "original": "무보정 사본",
                    "classic": "이전 보정 2.0",
                    "focus": "가까이",
                    "soft": "절제",
                    "silver": "흑백",
                }[mode]
                preview = fc.develop(thumb if blind else fc.small(thumb, 760), opts, info)
                preview = fc.finish.level(preview, opts.angle)
                pic = Image.fromarray(fc.u8(preview))
                w, h = pic.size
                if opts.frame:
                    pic = pic.crop(
                        tuple(round(k * d) for k, d in zip(opts.frame, (w, h, w, h)))
                    )
                pic.thumbnail((width, height), Image.Resampling.LANCZOS)
                shots.append((opts, pic, caption))
            if blind:
                secrets.SystemRandom().shuffle(shots)
            return shots

        def done(shots):
            if not dlg.winfo_exists():
                return
            title.config(text="마음에 드는 사진을 고르면 버전을 보여 드립니다." if blind
                         else "로컬 분석   ·   저장할 사진을 선택하세요")
            title.grid_configure(columnspan=len(shots))
            cards = []
            labels = []
            revealed = False
            def reveal():
                nonlocal revealed
                revealed = True
                for button, label in zip(cards, labels):
                    button.config(text=label)
                title.config(text="저장할 사진을 선택하세요. 원본 파일은 그대로 남습니다.")
                switch.config(state="disabled", text="버전 공개 완료")

            for i, (opts, pic, caption) in enumerate(shots):
                photo = ImageTk.PhotoImage(pic)

                def choose(option=opts, index=i):
                    if blind and not revealed:
                        reveal()
                        cards[index].config(bg="#544128")
                        return
                    dlg.destroy()
                    self.save(plan=option)

                amount = "전체 화면"
                if opts.angle:
                    amount = f"{opts.angle:+.2f}° · 가장자리 재단"
                if opts.frame:
                    x, y, u, v = opts.frame
                    amount = f"면적 {(u - x) * (v - y):.0%} 유지"
                label = f"{caption}   ·   {amount}\n16비트 PNG 저장" if blind else (
                    f"{caption}   ·   {amount}\n{fc.LABELS[opts.style]}   저장"
                )
                labels.append(label)
                card = tk.Button(
                    dlg,
                    image=photo,
                    text="ABC"[i] if blind else label,
                    compound="top",
                    fg=TEXT,
                    bg=PANEL,
                    activebackground="#404342",
                    activeforeground=ACCENT,
                    command=choose,
                    cursor="hand2",
                    font=(self.font, 10, "bold"),
                    width=width,
                    height=height + 60,
                    relief="flat",
                )
                card.photo = photo
                cards.append(card)
                card.grid(row=1, column=i, padx=6, pady=8)

            def compare_versions():
                dlg.destroy()
                self.artwork(blind=True)

            switch = tk.Button(
                dlg, text="버전 먼저 보기" if blind else "원본 · 2.0 · 2.1 블라인드 비교",
                command=reveal if blind else compare_versions, bg=PANEL, fg=ACCENT,
                font=(self.font, 10, "bold"), relief="flat", padx=16, pady=6,
            )
            switch.grid(row=2, column=0, columnspan=len(shots), pady=4)
            tk.Label(
                dlg,
                text=("첫 선택은 저장되지 않습니다. 공개 후 한 번 더 누르면 사본을 저장합니다.\n"
                      "주제 지정과 수동 조정은 제외합니다. 결과가 같은 사진도 있습니다."
                      if blind else
                      "원본에서 새로 보정합니다. 잘리는 손과 글자를 확인하세요.\n"
                      "선택하면 별도 PNG를 저장하고 기존 조정은 유지합니다."),
                font=(self.font, 10),
                bg=BG,
                fg=SOFT,
            ).grid(row=3, column=0, columnspan=len(shots), pady=(8, 16))

        self.job(proposals, done)

    def gallery(self, art=False, directions=False):
        if self.thumb is None or self.pending:
            return
        dlg = tk.Toplevel(self.r)
        dlg.configure(bg=BG)
        dlg.title("필터 보기  ·  내 사진으로 비교")
        dlg.transient(self.r)
        dlg.grab_set()
        header = tk.Label(
            dlg,
            bg=BG,
            fg=ACCENT,
            font=(self.font, 11, "bold"),
            text="미리보기를 만들고 있습니다…",
        )
        header.grid(row=0, column=0, columnspan=3, pady=10)
        small = fc.small(self.thumb, 340 if directions else 208)
        info = self.info
        s = self.settings()
        names = (
            ("print", *fc.PRINTS, *fc.ART)
            if art
            else [n for n in fc.LABELS if n not in (*fc.ART, *fc.PRINTS, "print")]
        )
        variants = [
            ("부드럽게", 0.52, False),
            ("기본", 0.82, False),
            ("작품 자동 선택", 1.0, False),
        ]
        if directions:
            names = ["auto", "auto", "print"]
        preview_settings = [
            fc.replace(s, style=name, local_only=False) for name in names
        ]
        if directions:
            preview_settings = [
                fc.replace(opts, strength=strength, editorial=editorial)
                for opts, (_, strength, editorial) in zip(preview_settings, variants)
            ]

        def previews():
            shots = []
            for opts in preview_settings:
                image = fc.develop(small, opts, info, self.ref)
                im = Image.fromarray(fc.u8(image))
                im.thumbnail(
                    (238, 290) if directions else (208, 116), Image.Resampling.LANCZOS
                )
                shots.append(im)
            return shots

        def choose(i):
            dlg.destroy()
            if directions:
                self.editorial.set(variants[i][2])
                self.values["strength"].set(round(100 * variants[i][1]))
            self.select_style(list(fc.LABELS).index(names[i]))

        def done(images):
            if not dlg.winfo_exists():
                return
            header.configure(
                text="예술 보정   ·   명암, 빛의 색, 부드러운 계조를 비교하세요"
                if art
                else "원하는 느낌을 고르세요   ·   "
                + fc.LABELS[info["style"]]
                + " 추천"
            )
            if directions:
                header.configure(
                    text="같은 구도에서 비교  ·  작품 자동 선택은 빛과 색의 분포를 사용합니다"
                )
            for i, im in enumerate(images):
                pic = ImageTk.PhotoImage(im)
                tile = tk.Button(
                    dlg,
                    image=pic,
                    text=variants[i][0] if directions else fc.LABELS[names[i]],
                    compound="top",
                    bg=PANEL,
                    fg=ACCENT if preview_settings[i] == s else TEXT,
                    font=(self.font, 10, "bold"),
                    command=lambda i=i: choose(i),
                    relief="flat",
                    cursor="hand2",
                    width=240 if directions else 210,
                    height=325 if directions else 149,
                )
                tile.image = pic
                tile.grid(row=i // 3 + 1, column=i % 3, padx=4, pady=4)

        self.job(previews, done)

    def close(self):
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.r.destroy()

    def job(self, func, done):
        if self.pending:
            self.progress.start(14)
        task = self.pool.submit(func)

        def poll():
            if not task.done():
                self.r.after(50, poll)
                return
            try:
                done(task.result())
            except Exception as err:
                self.pending = False
                self.status.config(text="작업을 마치지 못했습니다.")
                messagebox.showerror(
                    "Framecraft",
                    "로컬 경로, 파일 형식, 이미지 크기와 저장 공간을 확인하세요.\n"
                    + type(err).__name__,
                )
            finally:
                if not self.pending:
                    self.progress.stop()

        self.r.after(40, poll)

    def choose(self):
        name = pick(self.r, fc.TYPES)
        if name:
            self.load(Path(name))

    def load(self, p):
        if self.pending:
            return
        self.serial += 1
        self.pending = True
        self.status.config(text="원본을 읽고 있습니다…")

        def load_preview():
            im, _, signature = fc.read_verified(p)
            info = fc.profile(im, True)
            boxes = {}
            for enabled in (True, False):
                for ratio in fc.optics.RATIOS:
                    try:
                        boxes[enabled, ratio] = fc.optics.box(
                            im,
                            ratio,
                            info["faces"] if enabled else [],
                            info["confirmed_faces"] if enabled else [],
                        )
                    except ValueError as err:
                        boxes[enabled, ratio] = str(err)
            return (
                fc.small(im, 1000),
                info,
                im.shape[:2],
                boxes,
                signature,
            )

        def done(res):
            self.pending = False
            self.path = p
            self.bar.pack(
                side="bottom", fill="x", padx=10, pady=(10, 0), before=self.canvas
            )
            self.folder_button.pack_forget()
            if self.split:
                self.toggle_split()
            self.thumb, self.info, self.shape, self.boxes, self.signature = res
            self.reset()
            self.fmt.current(2)
            self.finish_button.config(state="normal")
            self.art_button.config(state="normal")
            self.filter_button.config(state="normal")
            self.save_button.config(state="normal")
            self.edited = None
            self.rendered = None
            self.draw()
            self.schedule()

        self.job(load_preview, done)

    def choose_ref(self):
        if self.pending:
            return
        files = pick(self.r, fc.TYPES, multiple=True)
        if files:
            self.pending = True
            self.status.config(text="참조 사진의 명도대별 색을 읽고 있습니다…")

            def done(value):
                self.ref = value
                self.pending = False
                self.reference_button.config(text=f"참조 {len(files)}장 변경")
                self.schedule()

            self.job(lambda: fc.reference(files), done)

    def clear_ref(self):
        self.ref = None
        self.reference_button.config(text="참조 사진 추가")
        self.schedule()

    def settings(self):
        return fc.Settings(
            style=list(fc.LABELS)[self.look.current()],
            editorial=self.editorial.get(),
            faces=self.face.get(),
            spots=tuple(self.spots),
            local_only=self.exclusive.get(),
            crop="full"
            if self.exclusive.get()
            else fc.optics.RATIOS[self.crop.current()],
            scale=1 if self.exclusive.get() else (1, 1.5, 2)[self.scale.current()],
            **{k: v.get() / 100 for k, v in self.values.items()},
        )

    def schedule(self, *_):
        self.serial += 1
        if self.timer:
            self.r.after_cancel(self.timer)
        self.timer = self.r.after(140, self.refresh)

    def refresh(self):
        self.timer = None
        if self.thumb is None or self.pending:
            return
        current = self.serial
        s, ref, thumb = self.settings(), self.ref, self.thumb
        info = self.info
        if s.style == "print":
            self.why.config(
                text=f"작품 자동 선택  ·  {fc.LABELS[fc.resolve(s.style, info)]}"
            )
        else:
            self.why.config(
                text=f"추천   {fc.LABELS[info['style']]}  ·  {info['reason']}"
            )
        try:
            box = self.boxes[s.faces, s.crop]
            if isinstance(box, str):
                raise ValueError(box)
            self.bounds = tuple(
                round(v * size / dim)
                for v, size, dim in zip(
                    box, list(thumb.shape[1::-1]) * 2, list(self.shape[::-1]) * 2
                )
            )
        except ValueError as err:
            self.crop.current(0)
            self.schedule()
            messagebox.showinfo("구도 유지", str(err))
            return
        if s.local_only:
            self.why.config(text="선택 영역만 보정 · 전체 보정은 꺼집니다.")
            if not s.spots:
                self.edited = thumb
                self.draw()
                self.status.config(text="사진에서 밝기 조절을 원하는 곳을 클릭하세요.")
                return

        def done(result):
            if current != self.serial:
                return
            self.edited = result
            self.rendered = (s, id(ref))
            self.histogram()
            self.draw()
            style = fc.resolve(s.style, info)
            extra = f"   ·   부분 조절 {len(s.spots)}곳" if s.spots else ""
            if info["lights"] and s.glare and s.strength and not s.local_only:
                extra += f"   ·   빛 번짐 억제 {len(info['lights'])}곳"
            if s.crop != "full":
                extra += "   ·   " + (
                    "전체 유지"
                    if self.bounds == (0, 0, thumb.shape[1], thumb.shape[0])
                    else "금색 선 안쪽 저장"
                )
            if s.scale != 1:
                extra += f"   ·   저장 시 {s.scale}배 확대"
            description = "선택 영역만 보정" if s.local_only else fc.LABELS[style]
            self.status.config(
                text=f"{description}   ·   {self.shape[1]} × {self.shape[0]}   ·   축소 미리보기{extra}"
            )

        self.job(
            lambda: fc.develop(thumb, s, info, ref) if current == self.serial else None,
            done,
        )

    def compare(self, v):
        self.original = v
        self.draw()

    def histogram(self):
        if self.edited is None:
            return
        c = self.hist
        c.delete("all")
        for a, col in [(self.thumb, "#798083"), (self.edited, ACCENT)]:
            lum = fc.cv.cvtColor(a, fc.cv.COLOR_RGB2GRAY)
            vals = fc.np.sqrt(fc.np.histogram(lum, 128, (0, 1))[0])
            pts = [
                (4 + 1.96 * i, 59 - 52 * v / max(vals.max(), 1))
                for i, v in enumerate(vals)
            ]
            c.create_line(pts, fill=col, width=1.5, smooth=True)

    def toggle_split(self):
        self.split = not self.split
        self.mode.current(0)
        self.split_button.configure(
            text="비교 닫기" if self.split else "전후 비교",
            fg=ACCENT if self.split else TEXT,
        )
        self.canvas.configure(cursor="sb_h_double_arrow" if self.split else "")
        if self.split:
            self.status.config(
                text="왼쪽은 원본, 오른쪽은 보정본입니다. 경계선을 좌우로 드래그하세요."
            )
        else:
            self.status.config(
                text="오프라인  ·  원본 유지  ·  촬영 정보 없이 별도 저장"
            )
        self.draw()

    def slide(self, e):
        if self.split and self.thumb is not None:
            x, y, w, h = self.rect
            self.divider = max(0.02, min(0.98, (e.x - x) / w))
            self.draw()

    def draw(self, *_):
        c = self.canvas
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if self.thumb is None:
            x, y = w / 2, h / 2
            for px, py, dx, dy in [
                (x - 198, y - 130, 1, 1),
                (x + 198, y - 130, -1, 1),
                (x + 198, y + 130, -1, -1),
                (x - 198, y + 130, 1, -1),
            ]:
                c.create_line(
                    px + dx * 31, py, px, py, px, py + dy * 31, fill="#646763", width=2
                )
            c.create_text(
                x,
                y - 64,
                text="사진 한 장으로 시작하세요",
                font=(self.font, 17, "bold"),
                fill=TEXT,
            )
            c.create_text(
                x,
                y - 25,
                text="빛과 색을 읽고 원본 구도를 유지해 미리 보여 드립니다.",
                font=(self.font, 10),
                fill=SOFT,
            )
            c.create_rectangle(
                x - 83, y + 9, x + 83, y + 52, fill=ACCENT, outline="", tags="open"
            )
            c.create_text(
                x,
                y + 30,
                text="사진 선택하기",
                font=(self.font, 11, "bold"),
                fill=BG,
                tags="open",
            )
            c.tag_bind("open", "<Button-1>", lambda _: self.choose())
            c.create_text(
                x,
                y + 90,
                text="JPEG    PNG    HEIC    TIFF    RAW",
                fill="#a6a6a0",
                font=("Segoe UI", 9),
            )
            return
        a = self.thumb if self.original or self.edited is None else self.edited
        divided = self.split and not self.original and self.edited is not None
        if divided:
            a = a.copy()
            j = round(a.shape[1] * self.divider)
            a[:, :j] = self.thumb[:, :j]
        im = Image.fromarray(fc.u8(a))
        im.thumbnail((max(1, w), max(1, h)), Image.Resampling.LANCZOS)
        self.rect = ((w - im.width) // 2, (h - im.height) // 2, im.width, im.height)
        self.photo = ImageTk.PhotoImage(im)
        c.create_image(*self.rect[:2], image=self.photo, anchor="nw")
        if divided:
            x, y, pw, ph = self.rect
            split = x + round(self.divider * pw)
            c.create_line(split, y, split, y + ph, fill="white", width=2)
            c.create_oval(
                split - 15,
                y + ph / 2 - 15,
                split + 15,
                y + ph / 2 + 15,
                fill=BG,
                outline=TEXT,
            )
            c.create_text(split, y + ph / 2, text="↔", fill=TEXT, font=(self.font, 12))
        if not self.original and self.edited is not None and hasattr(self, "bounds"):
            left, t, r, b = self.bounds
            hh, ww = self.thumb.shape[:2]
            x, y, pw, ph = self.rect
            if (left, t, r, b) != (0, 0, ww, hh):
                c.create_rectangle(
                    x + left * pw / ww,
                    y + t * ph / hh,
                    x + r * pw / ww - 1,
                    y + b * ph / hh - 1,
                    outline=ACCENT,
                    width=2,
                )
        if not self.original and not self.split:
            x, y, w, h = self.rect
            for i, (u, v) in enumerate(self.targets, 1):
                a, b = x + w * u, y + h * v
                c.create_oval(
                    a - 10, b - 10, a + 10, b + 10, outline=ACCENT, fill=BG, width=2
                )
                c.create_text(a, b, text=str(i), fill=ACCENT)
        if self.original:
            c.create_text(
                25,
                22,
                text="원본",
                anchor="w",
                fill=ACCENT,
                font=(self.font, 12, "bold"),
            )

    def point(self, e):
        if self.split:
            self.slide(e)
            return
        if self.thumb is None or self.mode.current() < 1 or self.pending:
            return
        x, y, w, h = self.rect
        if 0 <= e.x - x < w and 0 <= e.y - y < h:
            if self.mode.current() == 3:
                self.targets = (self.targets + [((e.x - x) / w, (e.y - y) / h)])[-2:]
                self.status.config(
                    text="주제 지정 완료  ·  작품 완성에서 결과를 비교하거나 자동 완성으로 저장하세요."
                )
                self.draw()
                return
            self.spots.append(
                (
                    (e.x - x) / w,
                    (e.y - y) / h,
                    self.radius.get() / 100,
                    0.4 if self.mode.current() == 1 else -0.4,
                )
            )
            self.schedule()

    def undo(self):
        if self.targets and (self.mode.current() == 3 or not self.spots):
            self.targets.pop()
            self.draw()
            return
        if self.spots:
            self.spots.pop()
            self.schedule()

    def reset(self):
        self.targets = []
        self.crop.current(0)
        self.scale.current(0)
        self.exclusive.set(False)
        self.radius.set(24)
        self.look.current(0)
        self.face.set(False)
        self.editorial.set(False)
        self.mode.current(0)
        self.spots = []
        for k, _, _, _, value in CONTROLS:
            self.values[k].set(value)
        self.clear_ref()

    def finish(self):
        if self.path and not self.pending:
            self.save(
                plan=guide(
                    self.thumb, plan_for(self.thumb, "story", self.info), self.targets
                )
            )

    def save(self, ask=False, automatic=False, plan=None):
        if not self.path or self.pending:
            return
        if plan is None and self.exclusive.get() and not self.spots:
            self.region_mode()
            return
        folder = pick(self.r, fc.TYPES, folders=True) if ask else output_folder()
        if not folder:
            return
        self.serial += 1
        self.pending = True
        path, s, ref, fmt = (
            self.path,
            self.settings(),
            self.ref,
            ["jpg", "png", "png16"][self.fmt.current()],
        )
        self.status.config(text="원본을 보정하고 저장 결과를 확인하고 있습니다…")
        if plan is not None:
            s, ref, fmt = plan, None, "png16"
        if s.local_only:
            fmt = "png16"
        if automatic and not s.local_only and s.crop == "full":
            s = fc.replace(s, crop="auto")

        def run():
            image, notes, _ = fc.read_verified(path, self.signature)
            res = fc.export(path, folder, image, s, fmt, ref, notes)
            return res, res[1]

        def done(res):
            (out, _, warnings), data = res
            self.pending = False
            x, y, x2, y2 = data["crop_xyxy"]
            w, h = data["source_dimensions"]
            framing = (
                "원본 구도 유지" if (x, y, x2, y2) == (0, 0, w, h) else "구도 조정"
            )
            if automatic:
                self.edited = fc.develop(
                    self.thumb,
                    s,
                    self.info,
                    ref,
                )
                self.bounds = tuple(
                    round(v * size / dim)
                    for v, size, dim in zip(
                        [x, y, x2, y2], list(self.thumb.shape[1::-1]) * 2, [w, h] * 2
                    )
                )
                self.draw()
            self.saved = out
            self.folder_button.pack(side="right")
            verification = (
                "PNG 픽셀 검증 완료" if data["png_verified"] else "JPEG 저장 완료"
            )
            self.status.config(
                text=verification + "   ·   " + framing + "   ·   " + out.name
            )
            if warnings:
                self.why.config(text=warnings[0])
            if plan is not None:
                self.status.config(
                    text=f"작품 저장 완료   ·   {framing}   ·   {out.name}   ·   작업창은 기존 조정을 유지합니다"
                )
            if self.rendered != (self.settings(), id(self.ref)):
                self.schedule()

        self.job(run, done)
