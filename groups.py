from .session import RobloxSession

CHUNK_MAX = 1_000_000


def group_funds(s: RobloxSession, gid: int) -> int:
    r = s.get(f"https://groups.roblox.com/v1/groups/{gid}/currency")
    r.raise_for_status()
    return int(r.json().get("robux", 0))


def can_receive(s: RobloxSession, gid: int, uid: int) -> tuple[bool, str]:
    r = s.get(f"https://groups.roblox.com/v1/groups/{gid}/payouts/can-receive-payouts/{uid}")
    if r.status_code == 404:
        return True, "unknown (404)"
    if r.status_code != 200:
        return True, f"unknown ({r.status_code})"
    j = r.json()
    return bool(j.get("canReceivePayouts", True)), j.get("reason", "")


def payout(s: RobloxSession, gid: int, uid: int, amount: int,
           dry_run: bool = False, log=print) -> dict:
    if amount < 1:
        raise ValueError("최소 1 R$")
    funds = group_funds(s, gid)
    if amount > funds:
        raise ValueError(f"그룹 잔고 부족: {funds} R$ < {amount} R$")

    ok, why = can_receive(s, gid, uid)
    if not ok:
        raise ValueError(f"수신 불가: {why} (가입 14일 규칙 확인)")

    body = {"PayoutType": "FixedAmount",
            "Recipients": [{"recipientId": uid, "recipientType": "User",
                            "amount": amount}]}
    if dry_run:
        return {"dry_run": True, "body": body, "funds": funds}

    log(f"지급 {amount} R$ → {uid}")
    r = s.post(f"https://groups.roblox.com/v1/groups/{gid}/payouts", json=body)
    if r.status_code != 200:
        raise RuntimeError(f"{r.status_code} {r.text[:400]}")
    return {"sent": amount, "funds_before": funds,
            "funds_after": group_funds(s, gid)}