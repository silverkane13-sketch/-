"""Tkinter GUI. 모든 네트워크 호출은 워커 스레드, UI 갱신은 큐 경유."""
import queue
import threading
import traceback
import webbrowser

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import config, economy, groups, login, store
from .keepalive import spawn as keepalive_spawn
from .session import AuthDead, RobloxSession

POLL_MS = 120
PRESETS = [270, 500, 1000, 2000, 5250, 11000, 24000]


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.session: RobloxSession | None = None
        self.passphrase: str | None = None
        self.logq: queue.Queue[str] = queue.Queue()
        self.busy = threading.Event()
        self.stop = threading.Event()
        self.ka_stop = None
        self.plan: list = []

        root.title("rbxgen — 로벅스 주입 콘솔")
        root.geometry("980x760")
        root.minsize(860, 640)
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self._style()
        self._build_header()
        self._build_tabs()
        self._build_log()
        self._build_status()
        self.root.after(POLL_MS, self._pump)

    # ---------- 스타일 ----------
    def _style(self):
        st = ttk.Style()
        try:
            st.theme_use("vista")
        except tk.TclError:
            pass
        st.configure("Head.TLabel", font=("Segoe UI", 11, "bold"))
        st.configure("Mono.TLabel", font=("Consolas", 9))
        st.configure("Go.TButton", font=("Segoe UI", 10, "bold"))

    # ---------- 헤더 ----------
    def _build_header(self):
        f = ttk.Frame(self.root, padding=(12, 10))
        f.pack(fill="x")
        self.acct = ttk.Label(f, text="계정: 불러오지 않음", style="Head.TLabel")
        self.acct.pack(side="left")
        ttk.Button(f, text="로그아웃", command=self.do_logout).pack(side="right", padx=4)
        ttk.Button(f, text="새로고침", command=self.do_whoami).pack(side="right", padx=4)
        ttk.Button(f, text="세션 로테이션", command=self.do_rotate).pack(side="right", padx=4)

    # ---------- 탭 ----------
    def _build_tabs(self):
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=12, pady=6)
        self.nb = nb

        self.tab_buy = ttk.Frame(nb, padding=12)
        self.tab_group = ttk.Frame(nb, padding=12)
        self.tab_account = ttk.Frame(nb, padding=12)
        self.tab_settings = ttk.Frame(nb, padding=12)

        nb.add(self.tab_buy, text="로벅스 구매")
        nb.add(self.tab_group, text="그룹 지급")
        nb.add(self.tab_account, text="계정")
        nb.add(self.tab_settings, text="설정")

        self._build_buy(self.tab_buy)
        self._build_group(self.tab_group)
        self._build_account(self.tab_account)
        self._build_settings(self.tab_settings)

    def _build_buy(self, p):
        row = ttk.Frame(p)
        row.pack(fill="x")
        ttk.Label(row, text="지급할 로벅스").pack(side="left")
        self.amount = tk.StringVar(value="24000")
        e = ttk.Entry(row, textvariable=self.amount, width=12, font=("Consolas", 12))
        e.pack(side="left", padx=8)

        pre = ttk.Frame(p)
        pre.pack(fill="x", pady=6)
        for v in PRESETS:
            ttk.Button(pre, text=f"{v:,}", width=8,
                       command=lambda v=v: self.amount.set(str(v))).pack(side="left", padx=2)

        ttk.Label(p, text=f"1회 트랜잭션 상한 {config.MAX_PER_TX:,} R$ — 초과분은 자동 분할",
                  foreground="#666").pack(anchor="w", pady=(4, 0))

        act = ttk.Frame(p)
        act.pack(fill="x", pady=10)
        self.btn_preview = ttk.Button(act, text="분해 미리보기", command=self.do_preview)
        self.btn_preview.pack(side="left")
        self.btn_buy = ttk.Button(act, text="실행", style="Go.TButton", command=self.do_buy)
        self.btn_buy.pack(side="left", padx=8)
        self.btn_abort = ttk.Button(act, text="중단", command=self.do_abort,
                                    state="disabled")
        self.btn_abort.pack(side="left")

        self.no_confirm = tk.BooleanVar(value=False)
        ttk.Checkbutton(p, text="확인 대화상자 생략", variable=self.no_confirm).pack(anchor="w")

        cols = ("robux", "product", "usd")
        self.tree = ttk.Treeview(p, columns=cols, show="headings", height=9)
        for c, t, w in zip(cols, ("로벅스", "product id", "USD"), (120, 120, 120)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="e")
        self.tree.pack(fill="both", expand=True, pady=8)

        self.total_lbl = ttk.Label(p, text="—", style="Head.TLabel")
        self.total_lbl.pack(anchor="w")

    def _build_group(self, p):
        g = ttk.Frame(p)
        g.pack(fill="x", pady=4)
        self.gid = tk.StringVar()
        self.guid = tk.StringVar()
        self.gamt = tk.StringVar()
        for label, var in (("그룹 ID", self.gid), ("수신자 ID", self.guid),
                           ("금액 (R$)", self.gamt)):
            ttk.Label(g, text=label, width=10).pack(side="left")
            ttk.Entry(g, textvariable=var, width=14).pack(side="left", padx=(0, 10))

        b = ttk.Frame(p)
        b.pack(fill="x", pady=10)
        ttk.Button(b, text="그룹 잔고 확인", command=self.do_funds).pack(side="left")
        ttk.Button(b, text="지급", style="Go.TButton",
                   command=self.do_payout).pack(side="left", padx=8)

        ttk.Label(p, text="공짜 경로. 그룹 잔고가 필요하고 수신자는 가입 14일 경과해야 한다.",
                  foreground="#666").pack(anchor="w")

    def _build_account(self, p):
        self.acct_info = tk.Text(p, height=8, font=("Consolas", 10), state="disabled")
        self.acct_info.pack(fill="x", pady=6)
        ttk.Button(p, text="내 정보 조회", command=self.do_whoami).pack(anchor="w")

        box = ttk.LabelFrame(p, text="자동 로그인 (캡차 솔버 필요)", padding=10)
        box.pack(fill="x", pady=12)
        self.luser = tk.StringVar()
        self.lpass = tk.StringVar()
        self.ltwo = tk.StringVar()
        self.lkey = tk.StringVar()
        for label, var, show in (("아이디", self.luser, None),
                                 ("비밀번호", self.lpass, "*"),
                                 ("2FA 코드", self.ltwo, None),
                                 ("anti-captcha 키", self.lkey, None)):
            r = ttk.Frame(box)
            r.pack(fill="x", pady=2)
            ttk.Label(r, text=label, width=16).pack(side="left")
            ttk.Entry(r, textvariable=var, show=show).pack(side="left", fill="x", expand=True)
        ttk.Button(box, text="로그인", command=self.do_login).pack(anchor="w", pady=6)

    def _build_settings(self, p):
        ttk.Label(p, text=f"저장 위치: {config.HOME}", style="Mono.TLabel").pack(anchor="w")

        r1 = ttk.Frame(p)
        r1.pack(fill="x", pady=8)
        ttk.Label(r1, text="패스프레이즈", width=14).pack(side="left")
        self.pass_var = tk.StringVar()
        ttk.Entry(r1, textvariable=self.pass_var, show="*").pack(side="left", fill="x", expand=True)
        ttk.Button(r1, text="적용", command=self.do_set_pass).pack(side="left", padx=6)

        r2 = ttk.Frame(p)
        r2.pack(fill="x", pady=6)
        ttk.Button(r2, text="쿠키 파일에서 가져오기", command=self.do_import_file).pack(side="left")
        ttk.Button(r2, text="쿠키 삭제", command=self.do_wipe).pack(side="left", padx=6)
        ttk.Button(r2, text="C용 평문 내보내기", command=self.do_export).pack(side="left")

        box = ttk.LabelFrame(p, text="쿠키 직접 붙여넣기", padding=10)
        box.pack(fill="both", expand=True, pady=10)
        self.paste = tk.Text(box, height=6, font=("Consolas", 8), wrap="char")
        self.paste.pack(fill="both", expand=True)
        ttk.Button(box, text="저장 후 연결", command=self.do_import_paste).pack(anchor="w", pady=6)

        r3 = ttk.Frame(p)
        r3.pack(fill="x", pady=6)
        ttk.Label(r3, text="keepalive (분)").pack(side="left")
        self.ka_min = tk.StringVar(value="25")
        ttk.Entry(r3, textvariable=self.ka_min, width=6).pack(side="left", padx=6)
        ttk.Button(r3, text="시작", command=self.do_ka_start).pack(side="left")
        ttk.Button(r3, text="정지", command=self.do_ka_stop).pack(side="left", padx=6)

    def _build_log(self):
        f = ttk.LabelFrame(self.root, text="로그", padding=6)
        f.pack(fill="both", expand=False, padx=12, pady=(0, 6))
        self.logw = tk.Text(f, height=12, font=("Consolas", 9), state="disabled",
                            bg="#111", fg="#ddd", insertbackground="#ddd")
        sb = ttk.Scrollbar(f, command=self.logw.yview)
        self.logw.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.logw.pack(fill="both", expand=True)
        self.logw.tag_config("err", foreground="#ff6b6b")
        self.logw.tag_config("ok", foreground="#6bff9c")
        self.logw.tag_config("warn", foreground="#ffd166")

    def _build_status(self):
        f = ttk.Frame(self.root, padding=(12, 4))
        f.pack(fill="x")
        self.status = ttk.Label(f, text="대기")
        self.status.pack(side="left")

    # ---------- 로그 ----------
    def log(self, msg: str):
        self.logq.put(str(msg))

    def _pump(self):
        try:
            while True:
                msg = self.logq.get_nowait()
                tag = ""
                if msg.startswith(("FAIL", "[x]", "[-]", "AUTH")) or "거부" in msg:
                    tag = "err"
                elif msg.startswith(("OK", "[+]")):
                    tag = "ok"
                elif msg.startswith(("PAYMENT", "[!]", "경고")):
                    tag = "warn"
                self.logw.configure(state="normal")
                self.logw.insert("end", msg + "\n", tag)
                self.logw.see("end")
                self.logw.configure(state="disabled")
        except queue.Empty:
            pass
        self.root.after(POLL_MS, self._pump)

    def _set_busy(self, on: bool):
        state = "disabled" if on else "normal"
        for b in (self.btn_buy, self.btn_preview):
            b.configure(state=state)
        self.btn_abort.configure(state="normal" if on else "disabled")
        self.status.configure(text="작업 중…" if on else "대기")

    def _bg(self, fn, *a, **kw):
        if self.busy.is_set():
            self.log("[!] 이미 실행 중")
            return
        self.busy.set()
        self.stop.clear()
        self.root.after(0, self._set_busy, True)

        def wrap():
            try:
                fn(*a, **kw)
            except AuthDead as e:
                self.log(f"[x] 세션 만료: {e}")
            except Exception as e:
                self.log(f"[x] {type(e).__name__}: {e}")
                self.log(traceback.format_exc(limit=3))
            finally:
                self.busy.clear()
                self.root.after(0, self._set_busy, False)

        threading.Thread(target=wrap, daemon=True).start()

    def _need(self) -> bool:
        if not self.session:
            self.log("[!] 세션이 없다 — 설정 탭에서 쿠키를 넣어라")
            return False
        return True

    def _connect(self):
        cookie, err = store.try_load(self.passphrase)
        if err:
            self.log(f"[!] {err}")
            return
        self.session = RobloxSession(cookie, self.passphrase)
        self.log("[+] 세션 생성")
        self.do_whoami()

    # ---------- 동작 ----------
    def do_whoami(self):
        if not self._need():
            return

        def job():
            me = self.session.whoami()
            bal = economy.balance(self.session, me["id"])
            txt = (f'id       : {me["id"]}\nname     : {me["name"]}\n'
                   f'robux    : {bal}\ndisplay  : {me.get("displayName")}\n')
            def apply():
                self.acct.configure(text=f'계정: {me["name"]} ({me["id"]})')
                self.acct_info.configure(state="normal")
                self.acct_info.delete("1.0", "end")
                self.acct_info.insert("1.0", txt)
                self.acct_info.configure(state="disabled")
            self.root.after(0, apply)
            self.log(f"[+] {me['name']} / {bal} R$")

        self._bg(job)

    def do_rotate(self):
        if not self._need():
            return
        self._bg(lambda: self.log(
            "[+] rotated" if self.session.refresh() else "[!] no rotation"))

    def do_logout(self):
        self.session = None
        self.acct.configure(text="계정: 불러오지 않음")
        self.acct_info.configure(state="normal")
        self.acct_info.delete("1.0", "end")
        self.acct_info.configure(state="disabled")
        self.log("[+] 세션 해제")

    def do_preview(self):
        try:
            amount = int(self.amount.get().replace(",", ""))
        except ValueError:
            self.log("[!] 금액이 숫자가 아님")
            return
        plan = economy.resolve_tiers(amount)
        granted, cents = economy.plan_cost(plan)
        self.plan = plan
        self.tree.delete(*self.tree.get_children())
        for robux, pid, c in plan:
            self.tree.insert("", "end", values=(f"{robux:,}", pid, f"${c / 100:.2f}"))
        self.total_lbl.configure(
            text=f"지급 {granted:,} R$ / 결제 ${cents / 100:.2f} / {len(plan)}건")

    def do_buy(self):
        if not self._need():
            return
        try:
            amount = int(self.amount.get().replace(",", ""))
        except ValueError:
            self.log("[!] 금액이 숫자가 아님")
            return

        self.do_preview()
        _, cents = economy.plan_cost(economy.resolve_tiers(amount))

        if not self.no_confirm.get():
            if not messagebox.askyesno(
                    "결제 확인",
                    f"{amount:,} R$ 요청\n예상 결제 ${cents / 100:.2f}\n\n진행할까?"):
                self.log("[!] 사용자 취소")
                return

        def job():
            res = economy.buy(self.session, amount, log=self.log,
                              should_stop=self.stop.is_set)
            for r in res.get("results", []):
                if not r["purchased"]:
                    url = r["payment_url"]
                    self.log(f"[!] 결제창: {url}")
                    self.root.after(0, lambda u=url: webbrowser.open(u))
            self.log(f"[+] 완료 delta {res['after'] - res['before']:+d}")

        self._bg(job)

    def do_abort(self):
        self.stop.set()
        self.log("[!] 중단 신호 전송")

    def do_funds(self):
        if not self._need():
            return
        try:
            gid = int(self.gid.get())
        except ValueError:
            self.log("[!] 그룹 ID 오류")
            return
        self._bg(lambda: self.log(f"[i] 그룹 잔고: {groups.group_funds(self.session, gid)} R$"))

    def do_payout(self):
        if not self._need():
            return
        try:
            gid, uid, amt = int(self.gid.get()), int(self.guid.get()), int(self.gamt.get())
        except ValueError:
            self.log("[!] 입력 오류")
            return
        if not messagebox.askyesno("지급 확인", f"{amt:,} R$ → {uid}\n진행할까?"):
            return
        self._bg(lambda: self.log(f"[+] {groups.payout(self.session, gid, uid, amt, log=self.log)}"))

    def do_login(self):
        u, pw = self.luser.get().strip(), self.lpass.get()
        if not u or not pw:
            self.log("[!] 아이디/비밀번호 필요")
            return
        solver = login.anticaptcha_solver(self.lkey.get()) if self.lkey.get() else None

        def job():
            cookie = login.login(u, pw, solver, self.ltwo.get() or None)
            store.save(cookie, self.passphrase)
            self.session = RobloxSession(cookie, self.passphrase)
            self.log("[+] 로그인 성공")
            self.do_whoami()

        self._bg(job)

    def do_set_pass(self):
        self.passphrase = self.pass_var.get() or None
        self.log("[+] 패스프레이즈 적용" if self.passphrase else "[+] 패스프레이즈 해제")
        if self.session:
            self.session.passphrase = self.passphrase

    def do_import_file(self):
        path = filedialog.askopenfilename(title="쿠키 파일")
        if not path:
            return
        try:
            raw = open(path, encoding="utf-8").read().strip()
        except OSError as e:
            self.log(f"[x] {e}")
            return
        store.save(raw, self.passphrase)
        self.log("[+] 저장")
        self._connect()

    def do_import_paste(self):
        raw = self.paste.get("1.0", "end").strip()
        if not raw:
            self.log("[!] 비어 있음")
            return
        store.save(raw, self.passphrase)
        self.paste.delete("1.0", "end")
        self.log("[+] 저장")
        self._connect()

    def do_wipe(self):
        if messagebox.askyesno("삭제", "저장된 쿠키를 지울까?"):
            store.wipe()
            self.do_logout()
            self.log("[+] 삭제")

    def do_export(self):
        try:
            p = store.export_raw(self.passphrase)
            self.log(f"[+] {p} — C 클라이언트용")
        except SystemExit as e:
            self.log(f"[!] {e}")

    def do_ka_start(self):
        if not self._need():
            return
        if self.ka_stop:
            self.log("[!] 이미 실행 중")
            return
        try:
            mins = int(self.ka_min.get())
        except ValueError:
            mins = 25
        _, self.ka_stop = keepalive_spawn(self.session, mins, mins * 2)
        self.log(f"[+] keepalive 시작 ({mins}분)")

    def do_ka_stop(self):
        if self.ka_stop:
            self.ka_stop.set()
            self.ka_stop = None
            self.log("[+] keepalive 정지")

    def on_close(self):
        self.stop.set()
        if self.ka_stop:
            self.ka_stop.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    app = App(root)
    cookie, _err = store.try_load()
    if cookie:
        app.session = RobloxSession(cookie)
        app.log("[+] 저장된 세션 자동 로드")
        app.do_whoami()
    else:
        app.log("[!] 저장된 쿠키 없음 — 설정 탭에서 넣어라")
    root.mainloop()