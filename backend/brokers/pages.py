"""API-002 · 한국투자와 NH의 가상 연속 응답을 한 회차의 결과로 변환한다."""

from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256

from backend.contracts import AccountScope
from .virtual import VirtualReply, _check_scope


def _continuation(
    broker: str, tr_cont: str | None, cts_flag: str | None, cts: str | None
) -> tuple[bool | None, bytes | None]:
    """가상 헤더를 해석한다. 형식이 불명확하면 마지막 페이지로 가정하지 않는다."""
    if broker == "kis":
        if cts_flag is None and cts is None and type(tr_cont) is str:
            if tr_cont in ("M", "F"):
                return True, None
            if tr_cont in ("D", "E"):
                return False, None
    elif tr_cont is None and type(cts_flag) is str:
        if cts_flag == "N" and (cts is None or (type(cts) is str and not cts)):
            return False, None
        if cts_flag == "Y" and type(cts) is str and cts.strip() and cts.isprintable():
            # 같은 연속 키 반복만 검사하고 원문은 저장하지 않는다.
            return True, sha256(cts.encode()).digest()
    return None, None


@dataclass(frozen=True, slots=True, repr=False)
class BalancePage:
    """한 가상 페이지. success는 호출자가 명시한 업무 성공 여부다.

    실서버의 성공 코드와 헤더 조합은 미검증이다. rsp_cd만으로 성공을 추정하지 않는다.
    원문을 남기지 않고 계좌와 회차, 순번, 시각, 요약 검증 결과만 보존한다.
    """

    scope: AccountScope
    round_id: str
    number: int
    observed_at: datetime
    _more: bool
    _cursor: bytes | None
    _reply: VirtualReply

    def __init__(
        self,
        scope: AccountScope,
        round_id: str,
        number: int,
        observed_at: datetime,
        *,
        success: bool,
        payload: object = None,
        tr_cont: str | None = None,
        cts_flag: str | None = None,
        cts: str | None = None,
        timeout: bool = False,
    ) -> None:
        _check_scope(scope)
        if type(round_id) is not str or not round_id.strip() or not round_id.isprintable():
            raise ValueError("조회 회차 식별자가 필요합니다.")
        if type(number) is not int or number < 1:
            raise ValueError("페이지 순번은 1부터 시작하는 정수입니다.")
        if type(success) is not bool or type(timeout) is not bool or (success and timeout):
            raise ValueError("가상 업무 결과와 시간 초과 여부가 일치해야 합니다.")
        try:
            if type(observed_at) is not datetime or observed_at.utcoffset() is None:
                raise ValueError
            at = observed_at.astimezone(UTC)
        except Exception:
            raise ValueError("시간대가 있는 가상 조회 시각이 필요합니다.") from None

        more, cursor = _continuation(scope.broker_id, tr_cont, cts_flag, cts)
        if timeout:
            reply = VirtualReply(scope, at, "timeout")
        elif not success or more is None:
            reply = VirtualReply(scope, at, "failed")
        else:
            reply = VirtualReply(scope, at, "ok", payload)
        object.__setattr__(self, "scope", scope)
        object.__setattr__(self, "round_id", round_id)
        object.__setattr__(self, "number", number)
        object.__setattr__(self, "observed_at", at)
        object.__setattr__(self, "_more", more is True and reply.snapshot.status == "ok")
        object.__setattr__(self, "_cursor", cursor)
        object.__setattr__(self, "_reply", reply)


def normalize_pages(pages: list[BalancePage] | tuple[BalancePage, ...]) -> VirtualReply:
    """권한 확인 후 전달된 동일 계좌의 연속 페이지를 수신 순서대로 대조한다."""
    if type(pages) not in (tuple, list) or any(type(p) is not BalancePage for p in pages):
        raise TypeError("가상 잔고 페이지 목록이나 튜플이 필요합니다.")
    if not pages:
        raise ValueError("조회 페이지가 필요합니다.")
    first = pages[0]
    seen = set()
    for index, page in enumerate(pages):
        if page.scope != first.scope or page.round_id != first.round_id:
            raise ValueError("계좌 또는 조회 회차가 섞여 있습니다.")
        if page.number != index + 1 or (index and (
            not pages[index - 1]._more or page.observed_at < pages[index - 1].observed_at
        )):
            raise ValueError("조회 순번과 연속 여부 또는 시각이 일치하지 않습니다.")
        if page._cursor is not None:
            if page._cursor in seen:
                raise ValueError("연속 조회 키가 반복되었습니다.")
            seen.add(page._cursor)

    last = pages[-1]
    if last._reply.snapshot.status != "ok":
        return last._reply
    # 각 페이지의 계좌 전체 평가액은 반복될 수 있다. 서로 다르면 합산도 선택도 하지 않는다.
    if any(p._reply.snapshot.balance_krw != first._reply.snapshot.balance_krw for p in pages):
        return VirtualReply(last.scope, last.observed_at, "failed")
    if last._more:
        return VirtualReply(last.scope, last.observed_at, "partial")
    return last._reply
