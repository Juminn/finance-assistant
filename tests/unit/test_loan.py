from typing import Any

import httpx
import respx

from app.tools.finlife import BANK, BASE_URL, CREDIT_FINANCE
from app.tools.loan import (
    CreditLoan,
    format_credit_loans,
    format_secured_loans,
    search_credit_loans,
    search_mortgage_loans,
    search_rent_loans,
)

MORTGAGE_URL = f"{BASE_URL}/mortgageLoanProductsSearch.json"
RENT_URL = f"{BASE_URL}/rentHouseLoanProductsSearch.json"
CREDIT_URL = f"{BASE_URL}/creditLoanProductsSearch.json"


def payload(base_rows: list[dict[str, Any]], option_rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "result": {
            "err_cd": "000",
            "err_msg": "정상",
            "total_count": len(base_rows),
            "max_page_no": 1,
            "now_page_no": 1,
            "baseList": base_rows,
            "optionList": option_rows,
        }
    }


def loan_base(fin_co_no: str, cd: str, bank: str, name: str, **extra: Any) -> dict[str, Any]:
    return {
        "dcls_month": "202608",
        "fin_co_no": fin_co_no,
        "fin_prdt_cd": cd,
        "kor_co_nm": bank,
        "fin_prdt_nm": name,
        "join_way": "스마트폰",
        **extra,
    }


def mortgage_option(
    fin_co_no: str, cd: str, rate_min: float | None, rate_max: float | None, **extra: Any
) -> dict[str, Any]:
    return {
        "fin_co_no": fin_co_no,
        "fin_prdt_cd": cd,
        "mrtg_type_nm": "아파트",
        "rpay_type_nm": "분할상환방식",
        "lend_rate_type_nm": "변동금리",
        "lend_rate_min": rate_min,
        "lend_rate_max": rate_max,
        **extra,
    }


@respx.mock
def test_주담대는_상품별_최저금리_옵션만_남기고_오름차순_정렬한다() -> None:
    data = payload(
        base_rows=[
            loan_base("A", "P1", "가은행", "가주담대"),
            loan_base("B", "P2", "나은행", "나주담대"),
        ],
        option_rows=[
            mortgage_option("A", "P1", 4.2, 4.8),
            mortgage_option("A", "P1", 3.9, 4.5, lend_rate_type_nm="고정금리"),
            mortgage_option("B", "P2", 4.1, 4.9),
            mortgage_option("B", "P2", None, 5.0),  # 금리 없음 → 무시
        ],
    )
    respx.get(MORTGAGE_URL).mock(return_value=httpx.Response(200, json=data))

    with httpx.Client() as client:
        loans = search_mortgage_loans(client, api_key="key", top_n=5)

    assert [(loan.bank, loan.rate_min) for loan in loans] == [("가은행", 3.9), ("나은행", 4.1)]
    assert loans[0].rate_type == "고정금리"
    assert loans[0].mortgage_type == "아파트"


@respx.mock
def test_전세대출도_같은_방식으로_정렬한다() -> None:
    data = payload(
        base_rows=[loan_base("A", "P1", "가은행", "가전세대출")],
        option_rows=[
            {
                "fin_co_no": "A",
                "fin_prdt_cd": "P1",
                "rpay_type_nm": "만기일시상환방식",
                "lend_rate_type_nm": "변동금리",
                "lend_rate_min": 3.7,
                "lend_rate_max": 4.2,
            }
        ],
    )
    respx.get(RENT_URL).mock(return_value=httpx.Response(200, json=data))

    with httpx.Client() as client:
        loans = search_rent_loans(client, api_key="key")

    assert loans[0].bank == "가은행"
    assert loans[0].rate_min == 3.7
    assert loans[0].mortgage_type == ""


@respx.mock
def test_신용대출은_대출금리_유형만_쓰고_평균금리_오름차순이다() -> None:
    data = payload(
        base_rows=[
            loan_base("A", "P1", "가은행", "가신용대출", crdt_prdt_type_nm="일반신용대출"),
            loan_base("B", "P2", "나은행", "나신용대출", crdt_prdt_type_nm="마이너스한도대출"),
        ],
        option_rows=[
            {
                "fin_co_no": "A",
                "fin_prdt_cd": "P1",
                "crdt_lend_rate_type": "A",
                "crdt_lend_rate_type_nm": "대출금리",
                "crdt_grad_avg": 5.5,
                "crdt_grad_1": 4.2,
            },
            {
                "fin_co_no": "A",
                "fin_prdt_cd": "P1",
                "crdt_lend_rate_type": "B",  # 기준금리 → 제외
                "crdt_lend_rate_type_nm": "기준금리",
                "crdt_grad_avg": 3.0,
                "crdt_grad_1": 2.8,
            },
            {
                "fin_co_no": "B",
                "fin_prdt_cd": "P2",
                "crdt_lend_rate_type": "A",
                "crdt_lend_rate_type_nm": "대출금리",
                "crdt_grad_avg": 5.1,
                "crdt_grad_1": 4.5,
            },
        ],
    )
    respx.get(CREDIT_URL).mock(return_value=httpx.Response(200, json=data))

    with httpx.Client() as client:
        loans = search_credit_loans(client, api_key="key")

    assert [(loan.bank, loan.rate_avg) for loan in loans] == [("나은행", 5.1), ("가은행", 5.5)]
    assert loans[1].rate_best == 4.2
    assert loans[0].product_type == "마이너스한도대출"


def test_대출_포맷에_은행_금리범위_유형이_들어간다() -> None:
    with httpx.Client() as client, respx.mock:
        respx.get(MORTGAGE_URL).mock(
            return_value=httpx.Response(
                200,
                json=payload(
                    base_rows=[loan_base("A", "P1", "가은행", "가주담대")],
                    option_rows=[mortgage_option("A", "P1", 3.9, 4.5)],
                ),
            )
        )
        loans = search_mortgage_loans(client, api_key="key")
    text = format_secured_loans(loans, kind="주택담보대출")
    assert "가은행" in text
    assert "3.90" in text
    assert "4.50" in text
    assert "202608" in text
    assert "주택담보대출" in text


def test_신용대출_포맷과_빈_목록_안내() -> None:
    assert "없" in format_credit_loans([])
    assert "없" in format_secured_loans([], kind="전세자금대출")


@respx.mock
def test_상한금리_0은_하한으로_치환되지_않는다() -> None:
    data = payload(
        base_rows=[loan_base("A", "P1", "가은행", "가주담대")],
        option_rows=[mortgage_option("A", "P1", 3.5, 0.0)],
    )
    respx.get(MORTGAGE_URL).mock(return_value=httpx.Response(200, json=data))
    with httpx.Client() as client:
        loans = search_mortgage_loans(client, api_key="key")
    assert loans[0].rate_max == 0.0


@respx.mock
def test_신용대출도_기본값이_전_권역이다() -> None:
    respx.get(CREDIT_URL, params={"topFinGrpNo": BANK}).mock(
        return_value=httpx.Response(
            200,
            json=payload(
                [
                    {
                        "fin_co_no": "A",
                        "fin_prdt_cd": "P1",
                        "kor_co_nm": "가은행",
                        "fin_prdt_nm": "가신용",
                        "dcls_month": "202608",
                    }
                ],
                [
                    {
                        "fin_co_no": "A",
                        "fin_prdt_cd": "P1",
                        "crdt_lend_rate_type": "A",
                        "crdt_grad_avg": 6.0,
                        "crdt_grad_1": 5.0,
                    }
                ],
            ),
        )
    )
    respx.get(CREDIT_URL, params={"topFinGrpNo": CREDIT_FINANCE}).mock(
        return_value=httpx.Response(
            200,
            json=payload(
                [
                    {
                        "fin_co_no": "K",
                        "fin_prdt_cd": "C1",
                        "kor_co_nm": "가카드",
                        "fin_prdt_nm": "가카드론",
                        "dcls_month": "202608",
                    }
                ],
                [
                    {
                        "fin_co_no": "K",
                        "fin_prdt_cd": "C1",
                        "crdt_lend_rate_type": "A",
                        "crdt_grad_avg": 4.5,
                        "crdt_grad_1": 3.9,
                    }
                ],
            ),
        )
    )
    respx.get(CREDIT_URL).mock(return_value=httpx.Response(200, json=payload([], [])))

    with httpx.Client() as client:
        loans = search_credit_loans(client, api_key="key", top_n=5)

    assert [loan.bank for loan in loans] == ["가카드", "가은행"]  # 평균금리 낮은 순


def credit_base(fin_co_no: str, cd: str, bank: str, name: str, type_code: str) -> dict[str, Any]:
    type_names = {"1": "일반신용대출", "2": "마이너스한도대출", "3": "장기카드대출(카드론)"}
    return loan_base(
        fin_co_no,
        cd,
        bank,
        name,
        crdt_prdt_type=type_code,
        crdt_prdt_type_nm=type_names[type_code],
    )


def credit_option(fin_co_no: str, cd: str, type_code: str, rate_avg: float) -> dict[str, Any]:
    return {
        "fin_co_no": fin_co_no,
        "fin_prdt_cd": cd,
        "crdt_prdt_type": type_code,
        "crdt_lend_rate_type": "A",
        "crdt_lend_rate_type_nm": "대출금리",
        "crdt_grad_avg": rate_avg,
        "crdt_grad_1": rate_avg - 1,
    }


@respx.mock
def test_신용대출은_고른_종류끼리만_비교한다() -> None:
    # 카드론은 금리가 높아서, 종류를 가리지 않으면 상위 목록에서 늘 잘린다
    data = payload(
        base_rows=[
            credit_base("A", "P1", "가은행", "가신용대출", "1"),
            credit_base("B", "P2", "나은행", "나마이너스", "2"),
            credit_base("K", "C1", "가카드", "장기카드대출", "3"),
            credit_base("L", "C2", "나카드", "장기카드대출", "3"),
        ],
        option_rows=[
            credit_option("A", "P1", "1", 5.5),
            credit_option("B", "P2", "2", 6.1),
            credit_option("K", "C1", "3", 14.2),
            credit_option("L", "C2", "3", 13.1),
        ],
    )
    respx.get(CREDIT_URL).mock(return_value=httpx.Response(200, json=data))

    with httpx.Client() as client:
        everything = search_credit_loans(client, api_key="key", top_n=2)
        general = search_credit_loans(client, api_key="key", loan_type="일반신용대출", top_n=2)
        overdraft = search_credit_loans(client, api_key="key", loan_type="마이너스통장", top_n=2)
        card = search_credit_loans(client, api_key="key", loan_type="카드론", top_n=2)

    assert [loan.bank for loan in everything] == ["가은행", "나은행"]
    assert [loan.bank for loan in general] == ["가은행"]
    assert [loan.bank for loan in overdraft] == ["나은행"]
    assert [(loan.bank, loan.rate_avg) for loan in card] == [("나카드", 13.1), ("가카드", 14.2)]


@respx.mock
def test_상품코드가_같아도_대출_종류가_다르면_따로_비교한다() -> None:
    # 실제 공시에 있는 모양 — 한 은행이 마이너스통장과 카드론에 같은 상품코드를 쓴다
    data = payload(
        base_rows=[
            credit_base("A", "P1", "가은행", "가마이너스", "2"),
            credit_base("A", "P1", "가은행", "가카드론", "3"),
        ],
        option_rows=[credit_option("A", "P1", "2", 7.42), credit_option("A", "P1", "3", 11.68)],
    )
    respx.get(CREDIT_URL).mock(return_value=httpx.Response(200, json=data))

    with httpx.Client() as client:
        everything = search_credit_loans(client, api_key="key")
        card = search_credit_loans(client, api_key="key", loan_type="카드론")

    assert [(loan.name, loan.rate_avg) for loan in everything] == [
        ("가마이너스", 7.42),
        ("가카드론", 11.68),
    ]
    assert [(loan.name, loan.rate_avg) for loan in card] == [("가카드론", 11.68)]


def test_신용대출_포맷은_고른_종류를_밝힌다() -> None:
    loan = CreditLoan(
        bank="가카드",
        name="장기카드대출",
        product_type="장기카드대출(카드론)",
        rate_avg=13.1,
        rate_best=12.1,
        disclosure_month="202612",
    )
    assert "카드론 평균금리" in format_credit_loans([loan], loan_type="카드론")
    assert "개인신용대출 평균금리" in format_credit_loans([loan])
    assert "조회된 마이너스통장 상품이 없습니다" in format_credit_loans(
        [], loan_type="마이너스통장"
    )
