"""대출 상품 비교 도구 — 주택담보·전세자금·개인신용."""

from collections.abc import Sequence
from typing import Any, Literal

import httpx
from pydantic import BaseModel

from app.tools.finlife import (
    ALL_GROUPS,
    fetch_all_groups,
    to_float,
)
from app.tools.finlife import (
    CREDIT_ENDPOINT as _CREDIT_ENDPOINT,
)
from app.tools.finlife import (
    MORTGAGE_ENDPOINT as _MORTGAGE_ENDPOINT,
)
from app.tools.finlife import (
    RENT_ENDPOINT as _RENT_ENDPOINT,
)

CreditLoanType = Literal["전체", "일반신용대출", "마이너스통장", "카드론"]

# 사용자가 부르는 이름 → 공시의 대출종류 코드(crdt_prdt_type)
_CREDIT_TYPE_CODES: dict[CreditLoanType, str] = {
    "일반신용대출": "1",
    "마이너스통장": "2",  # 공시 이름은 마이너스한도대출
    "카드론": "3",  # 공시 이름은 장기카드대출(카드론)
}


class SecuredLoan(BaseModel):
    """담보가 있는 대출(주담대·전세) — 상품별 최저금리 옵션 기준."""

    bank: str
    name: str
    mortgage_type: str  # 담보 유형 (전세대출은 빈 문자열)
    repay_type: str
    rate_type: str  # 고정금리 / 변동금리
    rate_min: float
    rate_max: float
    disclosure_month: str


class CreditLoan(BaseModel):
    bank: str
    name: str
    product_type: str  # 일반신용대출 / 마이너스한도대출 등
    rate_avg: float
    rate_best: float  # 신용점수 900점 초과 구간 금리
    disclosure_month: str


def _search_secured(
    client: httpx.Client,
    endpoint: str,
    *,
    api_key: str,
    bank_groups: Sequence[str],
    top_n: int,
) -> list[SecuredLoan]:
    bases, options = fetch_all_groups(client, endpoint, api_key=api_key, groups=bank_groups)

    best: dict[tuple[str, str], SecuredLoan] = {}
    for option in options:
        rate_min = to_float(option.get("lend_rate_min"))
        if rate_min is None:
            continue
        key = (option["fin_co_no"], option["fin_prdt_cd"])
        base = bases.get(key)
        if base is None:
            continue
        rate_max = to_float(option.get("lend_rate_max"))
        candidate = SecuredLoan(
            bank=base["kor_co_nm"],
            name=base["fin_prdt_nm"],
            mortgage_type=option.get("mrtg_type_nm") or "",
            repay_type=option.get("rpay_type_nm") or "",
            rate_type=option.get("lend_rate_type_nm") or "",
            rate_min=rate_min,
            rate_max=rate_min if rate_max is None else rate_max,
            disclosure_month=base.get("dcls_month") or "",
        )
        if key not in best or candidate.rate_min < best[key].rate_min:
            best[key] = candidate

    loans = sorted(best.values(), key=lambda loan: loan.rate_min)
    return loans[:top_n]


def search_mortgage_loans(
    client: httpx.Client, *, api_key: str, bank_groups: Sequence[str] = ALL_GROUPS, top_n: int = 5
) -> list[SecuredLoan]:
    """주택담보대출을 상품별 최저금리 기준 오름차순으로 반환한다."""
    return _search_secured(
        client, _MORTGAGE_ENDPOINT, api_key=api_key, bank_groups=bank_groups, top_n=top_n
    )


def search_rent_loans(
    client: httpx.Client, *, api_key: str, bank_groups: Sequence[str] = ALL_GROUPS, top_n: int = 5
) -> list[SecuredLoan]:
    """전세자금대출을 상품별 최저금리 기준 오름차순으로 반환한다."""
    return _search_secured(
        client, _RENT_ENDPOINT, api_key=api_key, bank_groups=bank_groups, top_n=top_n
    )


def _credit_key(row: dict[str, Any]) -> tuple[str, str, str | None]:
    """상품과 금리 행을 잇는 키. 한 은행이 마이너스통장과 카드론에 같은 상품코드를 쓰기도 한다."""
    return (row["fin_co_no"], row["fin_prdt_cd"], row.get("crdt_prdt_type"))


def search_credit_loans(
    client: httpx.Client,
    *,
    api_key: str,
    bank_groups: Sequence[str] = ALL_GROUPS,
    loan_type: CreditLoanType = "전체",
    top_n: int = 5,
) -> list[CreditLoan]:
    """개인신용대출을 평균금리 오름차순으로 반환한다. 대출금리 유형(A) 옵션만 사용한다.

    loan_type을 주면 그 종류끼리만 비교한다. 카드론은 금리가 높아서 종류를 가리지 않으면
    상위 목록에 들지 못한다.
    """
    bases, options = fetch_all_groups(client, _CREDIT_ENDPOINT, api_key=api_key, groups=bank_groups)
    products: dict[tuple[str, str, str | None], dict[str, Any]] = {}
    for base in bases.values():
        products.setdefault(_credit_key(base), base)
    type_code = _CREDIT_TYPE_CODES.get(loan_type)

    best: dict[tuple[str, str, str | None], CreditLoan] = {}
    for option in options:
        if option.get("crdt_lend_rate_type") != "A":
            continue
        if option.get("crdt_grad_avg") is None:
            continue
        if type_code is not None and option.get("crdt_prdt_type") != type_code:
            continue
        key = _credit_key(option)
        base = products.get(key)
        if base is None:
            continue
        candidate = CreditLoan(
            bank=base["kor_co_nm"],
            name=base["fin_prdt_nm"],
            product_type=base.get("crdt_prdt_type_nm") or "",
            rate_avg=float(option["crdt_grad_avg"]),
            rate_best=float(option.get("crdt_grad_1") or 0.0),
            disclosure_month=base.get("dcls_month") or "",
        )
        if key not in best or candidate.rate_avg < best[key].rate_avg:
            best[key] = candidate

    loans = sorted(best.values(), key=lambda loan: loan.rate_avg)
    return loans[:top_n]


def format_secured_loans(loans: list[SecuredLoan], *, kind: str) -> str:
    if not loans:
        return f"조회된 {kind} 상품이 없습니다."

    lines = [f"[공시월 {loans[0].disclosure_month} 기준] {kind} 최저금리 상위 상품:"]
    for rank, loan in enumerate(loans, start=1):
        detail = f"{loan.rate_type}, {loan.repay_type}"
        if loan.mortgage_type:
            detail += f", 담보: {loan.mortgage_type}"
        lines.append(
            f"{rank}. {loan.bank} {loan.name} — {loan.rate_min:.2f}% ~ {loan.rate_max:.2f}%"
            f" ({detail})"
        )
    return "\n".join(lines)


def format_credit_loans(loans: list[CreditLoan], *, loan_type: CreditLoanType = "전체") -> str:
    kind = "개인신용대출" if loan_type == "전체" else loan_type
    if not loans:
        return f"조회된 {kind} 상품이 없습니다."

    lines = [f"[공시월 {loans[0].disclosure_month} 기준] {kind} 평균금리 상위 상품:"]
    for rank, loan in enumerate(loans, start=1):
        lines.append(
            f"{rank}. {loan.bank} {loan.name} — 평균 {loan.rate_avg:.2f}%"
            f" / 900점 초과 {loan.rate_best:.2f}% ({loan.product_type})"
        )
    return "\n".join(lines)
