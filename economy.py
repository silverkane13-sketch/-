"""Robux 패키지 구매 재생 — 그룹도 잔고도 없이 동작한다.

브라우저가 /upgrades/robux 에서 하는 일을 그대로 재현한다.
한도: 1회 트랜잭션 최대 24000 R$ (productId 3247). 초과분은 분할한다.
"""
import re
import time
import uuid

from . import config
from .session import RobloxSession

MAX_PER_TX = config.MAX_PER_TX

TIERS: list[tuple[int, int, int]] = [
    (24000, 3247, 19999),
    (11000, 3246, 9999),
    (5250, 3245, 4999),
    (3625, 4747, 3499),
    (2000, 3244, 1999),
    (1500, 4745, 1499),
    (1000, 3243, 999),
    (500, 3242, 499),
    (270, 4759, 299),
]

REASONS = {
    1: "Success", 2: "AlreadyOwned", 3: "ApplicationError", 4: "EconomyDisabled",
    5: "InsufficientFunds", 6: "InsufficientMembership", 7: "InvalidTransaction",
    8: "NotAvailableInRobux", 9: "NotForSale", 10: "PriceChanged",
    11: "SaleExpired", 12: "SupplyExausted", 13: "ContentRatingRestricted",
    14: "UnknownBirthday", 15: "AffiliateSalesDisabled",
    16: "BadAffiliateSaleProduct", 17: "ExceptionOccurred", 18: "IOSOnlyItem",
    19: "InvalidArguments", 20: "TooManyPurchases", 21: "Unauthorized",
    22: "AccountRestrictionsRestricted", 23: "PendingTransactionAlreadyExists",
    24: "SaleUnavailableAtSaleLocation",
}

_CSRF_RE = re.compile(r'name="csrf-token"\s+data-token="([^"]+)"')
_TIER_RE = re.compile(
    r'"productId":"(\d+)","providerProductId":"(\d+)_Robux","robuxAmount":"(\d+)"')
_PRICE_RE = re.compile(r'"units":"(\d+)","nanos":(\d+)')


def refresh_tiers(html: str) -> None:
    global TIERS
    txt = html.replace("&quot;", '"')
    found: list[tuple[int, int, int]] = []
    for m in _TIER_RE.finditer(txt):
        pid, robux = int(m.group(1)), int(m.group(3))
        tail = txt[m.end(): m.end() + 400]
        p = _PRICE_RE.search(tail)
        cents = (int(p.group(1)) * 100 + round(int(p.group(2)) / 1e7)) if p else 0
        found.append((robux, pid, cents))
    found = sorted({f for f in found if f[0] > 0}, reverse=True)
    if len(found) >= 5:
        TIERS = found


def resolve_tiers(amount: int) -> list[tuple[int, int, int]]:
    """1회 24000 상한으로 분해. 최소 티어 미만일 때만 올림."""
    if amount < 1:
        raise ValueError("최소 1 R$")
    plan: list[tuple[int, int, int]] = []
    left = amount

    while left > 0:
        if left <= MAX_PER_TX:
            exact = next((t for t in TIERS if t[0] == left), None)
            if exact:
                plan.append(exact)
                break
        cap = min(left, MAX_PER_TX)
        fit = next((t for t in TIERS if t[0] <= cap), None)
        if fit is None:
            plan.append(TIERS[-1])
            break
        plan.append(fit)
        left -= fit[0]

    return plan


def plan_cost(plan) -> tuple[int, int]:
    total_cents = sum(t[2] for t in plan)
    return sum(t[0] for t in plan), total_cents


def bootstrap(s: RobloxSession) -> str:
    r = s.get(config.ROBUX_PAGE, headers={
        "Referer": "https://www.roblox.com/",
        "Accept": "text/html,application/xhtml+xml"})
    if r.status_code != 200:
        raise RuntimeError(f"페이지 로드 실패 {r.status_code}")
    m = _CSRF_RE.search(r.text)
    if not m:
        raise RuntimeError("CSRF 스크레이프 실패 — 마크업 변경 의심")
    s.set_csrf(m.group(1), ["www.roblox.com", "economy.roblox.com"])
    return r.text


def balance(s: RobloxSession, uid: int) -> int:
    r = s.get(f"{config.ECON}/v1/users/{uid}/currency")
    if r.status_code != 200:
        raise RuntimeError(f"잔고 조회 {r.status_code}")
    return int(r.json().get("robux", 0))


def product_info(s: RobloxSession, pid: int) -> dict:
    r = s.get(f"{config.ECON}/v1/products/{pid}")
    if r.status_code != 200:
        raise RuntimeError(f"product {pid}: {r.status_code} {r.text[:200]}")
    return r.json()


def _price_of(info: dict) -> int:
    for key in ("expectedPrice", "price"):
        v = info.get(key)
        if isinstance(v, int) and v > 0:
            return v
    raise RuntimeError("가격 필드 없음")


def reason_text(reason) -> str:
    code = 0
    if isinstance(reason, int):
        code = reason
    elif isinstance(reason, str):
        code = next((c for c, n in REASONS.items() if n == reason), 0)
    return REASONS.get(code, str(reason))


def payment_url(pid: int) -> str:
    return f"https://www.roblox.com/upgrades/paymentmethods?ctx=robux&id={pid}"


def buy_one(s: RobloxSession, robux: int, pid: int) -> dict:
    info = product_info(s, pid)
    if info.get("purchasable") is False:
        raise RuntimeError(f"{robux} R$ 구매 불가 ({reason_text(info.get('reason'))})")

    body = {
        "expectedCurrency": info.get("currency", 1),
        "expectedPrice": _price_of(info),
        "expectedSellerId": 1,
        "saleLocationType": "Website",
    }
    idem = str(uuid.uuid4())

    r = s.post(f"{config.ECON}/v1/purchases/products/{pid}", json=body, headers={
        "Referer": config.ROBUX_PAGE,
        "X-Roblox-Idempotency-Key": idem})
    if r.status_code != 200:
        raise RuntimeError(f"{robux} R$ HTTP {r.status_code}: {r.text[:300]}")

    data = r.json()
    if data.get("purchased"):
        return {"robux": robux, "product_id": pid, "purchased": True,
                "idempotency_key": idem, "raw": data}
    if data.get("showDivId") or data.get("pendingTransaction"):
        return {"robux": robux, "product_id": pid, "purchased": False,
                "payment_url": payment_url(pid), "idempotency_key": idem, "raw": data}
    raise RuntimeError(f"{robux} R$ 거부: {reason_text(data.get('reason'))}")


def confirm(s: RobloxSession, uid: int, before: int, timeout: int = 120,
            step: int = 5, should_stop=None) -> int:
    deadline = time.time() + timeout
    last = before
    while time.time() < deadline:
        if should_stop and should_stop():
            break
        time.sleep(step)
        try:
            last = balance(s, uid)
        except Exception:
            continue
        if last > before:
            return last
    return last


def buy(s: RobloxSession, amount: int, dry_run: bool = False,
        verify_uid: int | None = None, poll_timeout: int = 120,
        log=print, should_stop=None) -> dict:
    html = bootstrap(s)
    refresh_tiers(html)
    plan = resolve_tiers(amount)
    granted, total_cents = plan_cost(plan)

    log("plan: " + " + ".join(f"{t[0]}R$ (product {t[1]})" for t in plan))
    log(f"지급 {granted} R$ / 결제 ${total_cents / 100:.2f} / {len(plan)}건")

    if dry_run:
        return {"dry_run": True, "plan": plan, "total_usd": total_cents / 100}

    me = s.whoami()
    uid = int(me["id"])
    if verify_uid and int(verify_uid) != uid:
        raise RuntimeError(f"쿠키 주인 {me['name']}({uid}) ≠ 지정 {verify_uid}")

    before = balance(s, uid)
    log(f"잔고 before: {before} R$")

    results, stopped = [], False
    for robux, pid, _cents in plan:
        if should_stop and should_stop():
            log("중단 요청 — 남은 건 건너뜀")
            stopped = True
            break
        try:
            res = buy_one(s, robux, pid)
        except Exception as e:
            log(f"FAIL {robux} R$: {e}")
            stopped = True
            break
        results.append(res)
        if not res["purchased"]:
            log(f"PAYMENT_REQUIRED {robux} R$ → {res['payment_url']}")
            stopped = True
            break
        log(f"OK {robux} R$")

    after = confirm(s, uid, before, poll_timeout, should_stop=should_stop)
    log(f"잔고 after: {after} R$ (delta {after - before:+d})")
    if after == before and not stopped:
        log("경고: 잔고 변화 없음 — pending 처리 중일 수 있음")

    return {"plan": plan, "results": results, "before": before, "after": after}