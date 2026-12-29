"""가상 설정과 조회 권한을 결합하는 오프라인 인터페이스."""

from .offline import BalanceReview, review_balances, review_pages

__all__ = ("BalanceReview", "review_balances", "review_pages")
