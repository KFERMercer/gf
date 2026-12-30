"""Exception hierarchy shared across the package.

The driver raises the matching error from the response ret code or HTTP status.
Exit codes follow sysexits.h:
- 1   GENERIC
- 75  TEMPFAIL: RateLimitedError
- 76  RISK: RiskControlError for RGV587 or punish responses
- 77  NOPERM: AuthRequiredError
- 78  CONFIG: SignError
- 79  NOINPUT: NotFoundError, EmptyResultError, or BlockedError
"""

from __future__ import annotations


class GoofishError(Exception):
    exit_code = 1

    def __init__(self, message: str, *, raw: dict | None = None, hint: str | None = None):
        super().__init__(message)
        self.raw = raw
        self.hint = hint


class AuthRequiredError(GoofishError):
    exit_code = 77


class SignError(GoofishError):
    exit_code = 78


class RateLimitedError(GoofishError):
    exit_code = 75


class RiskControlError(GoofishError):
    """Risk control triggered by RGV587, punish, FAIL_SYS_USER_VALIDATE, or similar."""

    exit_code = 76


class NotFoundError(GoofishError):
    exit_code = 79


class EmptyResultError(GoofishError):
    """The query returned no matches."""

    exit_code = 79


class BlockedError(GoofishError):
    """The request was blocked by a captcha page, security check, or abnormal-access rule."""

    exit_code = 79


class PartialResultError(GoofishError):
    """A failed operation still produced consumable data; keep both the data and the failure."""

    def __init__(self, message: str, data: dict, error: dict, *, exit_code: int = 1):
        super().__init__(message)
        self.data = data
        self.error = error
        self.exit_code = exit_code


class BrowserDisplayError(GoofishError):
    """Headed browser has no usable display; preserve actionable refresh errors."""


class BrowserNotFoundError(GoofishError):
    """No browser can be launched: system Chrome is missing or GOOFISH_CHROME_PATH is invalid."""
