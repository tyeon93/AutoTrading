"""가상 잔고 조회 권한과 검토 요청 모형. 실제 인증이나 동작 실행은 제공하지 않는다."""

from .access import ApprovalBook, CredentialRef, Decision, is_allowed

__all__ = ("ApprovalBook", "CredentialRef", "Decision", "is_allowed")
