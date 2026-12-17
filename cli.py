import argparse
import getpass
import json
import os
import subprocess
import sys

from . import config, economy, groups, login, store
from .keepalive import run as keepalive_run
from .session import RobloxSession


def _session(args) -> RobloxSession:
    return RobloxSession(store.load(getattr(args, "passphrase", None)),
                         getattr(args, "passphrase", None))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="rbxgen")
    p.add_argument("--passphrase")
    sub = p.add_subparsers(dest="cmd", required=True)

    for name in ("import-cookie", "status", "selftest", "refresh", "tiers", "gui"):
        sub.add_parser(name)

    lp = sub.add_parser("login")
    lp.add_argument("-u", "--user", required=True)
    lp.add_argument("--anticaptcha-key")
    lp.add_argument("--twofa")

    bp = sub.add_parser("buy")
    bp.add_argument("amount", type=int)
    bp.add_argument("--dry-run", action="store_true")
    bp.add_argument("--yes", action="store_true")
    bp.add_argument("--user-id", type=int)
    bp.add_argument("--timeout", type=int, default=120)

    pp = sub.add_parser("payout")
    pp.add_argument("group_id", type=int)
    pp.add_argument("user_id", type=int)
    pp.add_argument("amount", type=int)
    pp.add_argument("--dry-run", action="store_true")

    kp = sub.add_parser("keepalive")
    kp.add_argument("--min", type=int, default=20)
    kp.add_argument("--max", type=int, default=40)
    kp.add_argument("--once", action="store_true")
    kp.add_argument("--detach", action="store_true")

    args = p.parse_args(argv)

    if args.cmd == "gui":
        from .gui import main as gui_main
        gui_main()
        return 0

    if args.cmd == "import-cookie":
        store.save(getpass.getpass("cookie: ").strip(), args.passphrase)
        print("saved ->", config.COOKIE_FILE)
        return 0

    if args.cmd == "login":
        solver = login.anticaptcha_solver(args.anticaptcha_key) if args.anticaptcha_key else None
        store.save(login.login(args.user, getpass.getpass("password: "), solver, args.twofa),
                   args.passphrase)
        print("logged in")
        return 0

    if args.cmd == "keepalive" and args.detach:
        rest = [a for a in (argv or sys.argv[1:]) if a != "--detach"]
        flags = 0
        if os.name == "nt":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen([sys.executable, "-m", "rbxgen", *rest],
                         creationflags=flags, close_fds=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("detached")
        return 0

    s = _session(args)

    if args.cmd == "status":
        me = s.whoami()
        print(json.dumps({"id": me["id"], "name": me["name"],
                          "robux": economy.balance(s, me["id"])}, indent=2))
        return 0

    if args.cmd == "refresh":
        print("rotated" if s.refresh() else "no rotation")
        return 0

    if args.cmd == "selftest":
        me = s.whoami()
        print(f"auth OK as {me['name']} ({me['id']})")
        print("refresh:", "ok" if s.refresh() else "no-rotation")
        return 0

    if args.cmd == "tiers":
        economy.refresh_tiers(economy.bootstrap(s))
        for robux, pid, cents in economy.TIERS:
            print(f"{robux:>6} R$  product {pid:<5}  ${cents / 100:>7.2f}")
        return 0

    if args.cmd == "buy":
        plan = economy.resolve_tiers(args.amount)
        total = economy.plan_cost(plan)[1] / 100
        if not args.dry_run and not args.yes:
            if input(f"{len(plan)}건 / ${total:.2f} 진행? [y/N] ").strip().lower() != "y":
                return 1
        print(json.dumps(economy.buy(s, args.amount, args.dry_run,
                                     args.user_id, args.timeout),
                         indent=2, default=str))
        return 0

    if args.cmd == "payout":
        print(json.dumps(groups.payout(s, args.group_id, args.user_id,
                                       args.amount, args.dry_run), indent=2))
        return 0

    if args.cmd == "keepalive":
        keepalive_run(s, args.min, args.max, args.once)
        return 0

    return 1