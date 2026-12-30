"""Release and compliance scripts.

When these checks fail, a secret or a bad release can reach the public
repository or PyPI.
"""

from __future__ import annotations

import pytest

from scripts import release_candidate
from scripts.check_sensitive_identifiers import scan_text

# Built by concatenation so this file does not trigger its own scan.
ACCOUNT, TRACKNICK = "221" + "4350705775", "xy" + "575986224572"


@pytest.mark.parametrize("suffix", ["", " [skip ci]"])
def test_release_commit_on_main_never_skips_ci(suffix):
    assert (
        release_candidate.merge_subject("chore(main): release 1.2.3" + suffix)
        == "chore(main): release 1.2.3"
    )


@pytest.mark.parametrize(
    "title",
    [
        "chore(main): release 1.2.3 [skip actions]",
        "chore(main): release 1.2.3-rc.1",
        "feat: release 1.2.3",
        "chore(main): release 1.2.3\n[skip ci]",
        "chore(main): release 1.2.3 [skip ci] [skip ci]",
    ],
)
def test_unexpected_release_titles_are_rejected(title):
    with pytest.raises(ValueError, match="标题"):
        release_candidate.merge_subject(title)


@pytest.mark.parametrize(
    "text",
    [
        f'"unb": "{ACCOUNT}"',
        f"'cid':\n  '{ACCOUNT}'",
        f"senderUserId = {ACCOUNT}",
        f"Cookie: unb={ACCOUNT}",
        TRACKNICK,
        f'cookie("unb", "{ACCOUNT}")',
        f'generate_device_id("{ACCOUNT}")',
        f"{ACCOUNT}.PNM",
        f"{ACCOUNT}@goofish",
        f"gf message send {ACCOUNT} {ACCOUNT} --text hi",
    ],
)
def test_real_account_identifiers_cannot_be_committed(text):
    assert scan_text("第一行\n" + text)[0][0] == 2


def test_placeholders_and_public_item_ids_are_allowed():
    assert scan_text('{"unb":"<masked-unb>","cid":"test-cid"}\ngf item get 1045171414271') == []
