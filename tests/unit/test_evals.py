import os

import pytest
from langchain_core.messages import AIMessage, HumanMessage

import evals.run_evals as run_evals
from evals.run_evals import (
    GOLDEN_PATH,
    HOLDOUT_PATH,
    EvalRecord,
    configure_tracing,
    dataset_path,
    evaluate,
    load_golden,
    print_wrong,
    to_messages,
)


def test_골든셋_파일을_로드한다() -> None:
    records = load_golden()
    assert len(records) >= 80
    assert all(r.intent in ("deposit", "loan", "general", "out_of_scope") for r in records)
    assert all(r.tier in ("core", "boundary") for r in records)


def test_골든셋에_범위_밖_문항이_tier별로_들어있다() -> None:
    # 거절 정책이 회귀하면 여기서 잡혀야 하므로 core·boundary 양쪽에 문항을 둔다
    off_topic = [r for r in load_golden() if r.intent == "out_of_scope"]
    assert sum(1 for r in off_topic if r.tier == "core") >= 5
    assert sum(1 for r in off_topic if r.tier == "boundary") >= 3


def test_골든셋에_중복_문항이_없다() -> None:
    questions = [r.question for r in load_golden()]
    assert len(set(questions)) == len(questions)


def test_골든셋에_멀티턴_문항이_들어있다() -> None:
    # router 프롬프트가 약속하는 맥락 라우팅("두 번째 거 자세히" → deposit)은
    # 단일턴 문항만으로는 회귀를 잡을 수 없다
    with_history = [r for r in load_golden() if r.history]
    assert len(with_history) >= 4
    for record in with_history:
        assert all(
            turn["role"] in ("user", "assistant") and turn["content"] for turn in record.history
        )


def test_확인용_묶음은_골든셋과_같은_형식이고_문항이_겹치지_않는다() -> None:
    # 겹치면 프롬프트를 다듬을 때 이미 본 문항이 되어 과적합을 잡지 못한다
    def key(record: EvalRecord) -> str:
        return "".join(ch for ch in record.question if ch.isalnum())

    holdout = load_golden(HOLDOUT_PATH)
    assert len(holdout) >= 100
    assert {r.intent for r in holdout} == {"deposit", "loan", "general", "out_of_scope"}
    assert {r.tier for r in holdout} == {"core", "boundary"}
    keys = [key(r) for r in holdout]
    assert len(set(keys)) == len(keys)
    assert set(keys).isdisjoint(key(r) for r in load_golden())


def test_holdout_플래그가_있을_때만_확인용_묶음을_고른다() -> None:
    assert dataset_path([]) == GOLDEN_PATH
    assert dataset_path(["--trace"]) == GOLDEN_PATH
    assert dataset_path(["--trace", "--holdout"]) == HOLDOUT_PATH


def test_확인용_묶음의_오답은_건수만_출력한다(capsys: pytest.CaptureFixture[str]) -> None:
    # 틀린 문항을 보고 프롬프트를 고치면 그 순간 확인용이 아니게 된다
    report = evaluate([EvalRecord("카드 대출 금리", "loan")], classify=lambda r: "general")
    print_wrong(report, holdout=True)
    hidden = capsys.readouterr().out
    assert "1건" in hidden
    assert "카드 대출 금리" not in hidden

    print_wrong(report, holdout=False)
    assert "카드 대출 금리" in capsys.readouterr().out


def test_이력은_역할에_맞는_대화_메시지로_변환된다() -> None:
    history = [
        {"role": "user", "content": "1년 정기예금 비교해줘"},
        {"role": "assistant", "content": "1위 A은행 연 3.5%입니다."},
    ]
    messages = to_messages(history)
    assert [type(m) for m in messages] == [HumanMessage, AIMessage]
    assert [m.content for m in messages] == ["1년 정기예금 비교해줘", "1위 A은행 연 3.5%입니다."]


def test_이력이_없으면_빈_메시지_목록이다() -> None:
    assert to_messages([]) == []
    assert EvalRecord(question="예금 비교", intent="deposit").history == []


def test_전부_맞으면_정확도_1이고_오답_목록이_비어있다() -> None:
    records = [
        EvalRecord(question="예금 비교", intent="deposit"),
        EvalRecord(question="안녕", intent="general"),
    ]
    report = evaluate(records, classify=lambda r: r.intent)
    assert report.accuracy == 1.0
    assert report.wrong == []


def test_오답은_질문과_예상_실제_의도를_기록한다() -> None:
    records = [
        EvalRecord(question="예금 비교", intent="deposit"),
        EvalRecord(question="대출 비교", intent="loan"),
    ]
    report = evaluate(records, classify=lambda r: "general")
    assert report.accuracy == 0.0
    assert len(report.wrong) == 2
    assert report.wrong[0].expected == "deposit"
    assert report.wrong[0].actual == "general"


def test_tier별로_정확도를_따로_낸다() -> None:
    # boundary는 원래 낮게 나오므로 core와 섞어서 보면 회귀를 못 잡는다
    records = [
        EvalRecord(question="예금 비교", intent="deposit", tier="core"),
        EvalRecord(question="돈 모으고 싶어", intent="deposit", tier="boundary"),
    ]
    report = evaluate(records, classify=lambda r: "deposit" if r.tier == "core" else "general")
    assert report.subset(tier="core").accuracy == 1.0
    assert report.subset(tier="boundary").accuracy == 0.0
    assert report.accuracy == 0.5


def test_라벨별로_정확도를_따로_낸다() -> None:
    records = [
        EvalRecord(question="예금 비교", intent="deposit"),
        EvalRecord(question="대출 비교", intent="loan"),
    ]
    report = evaluate(records, classify=lambda r: "deposit")
    assert report.subset(intent="deposit").accuracy == 1.0
    assert report.subset(intent="loan").accuracy == 0.0


def test_비어있는_부분집합의_정확도는_0이다() -> None:
    report = evaluate([EvalRecord("안녕", "general")], classify=lambda r: r.intent)
    assert report.subset(tier="boundary").total == 0
    assert report.subset(tier="boundary").accuracy == 0.0


def test_trace_플래그가_없으면_셸에_트레이싱이_켜져_있어도_끈다(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    assert configure_tracing([]) is False
    assert os.environ["LANGSMITH_TRACING"] == "false"


def test_trace_플래그가_있으면_이_실행만_트레이싱을_켠다(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("LANGSMITH_TRACING", raising=False)
    monkeypatch.setattr(run_evals, "load_dotenv", lambda: True)
    assert configure_tracing(["--trace"]) is True
    assert os.environ["LANGSMITH_TRACING"] == "true"
