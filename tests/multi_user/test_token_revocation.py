"""Token revocation — a deleted or disabled account must lose access at once.

Beta-02 finding: ``require_auth`` trusted the signed JWT for its whole
lifetime, so deleting a student from ``/admin/users`` (or disabling the
account) left the old cookie working until ``token_expire_hours`` elapsed.
Campus deployments need the delete/disable switch to be immediate.
"""

from __future__ import annotations

import json

from deeptutor.multi_user import identity as identity_module
from deeptutor.multi_user.identity import delete_user, load_users, save_user
from deeptutor.services.auth import TokenPayload, hash_password


def _payload(username: str, role: str, user_id: str) -> TokenPayload:
    return TokenPayload(username=username, role=role, user_id=user_id)


def _live(payload: TokenPayload):
    from deeptutor.api.routers.auth import _live_token_payload

    return _live_token_payload(payload)


def _disable(username: str) -> None:
    users = load_users()
    users[username]["disabled"] = True
    identity_module._write_users(users)


def test_active_user_token_is_accepted(mu_isolated_root):
    record = save_user("stu_active", hash_password("pw-active-1234"), role="user")

    live = _live(_payload("stu_active", "user", record["id"]))

    assert live is not None
    assert live.username == "stu_active"
    assert live.user_id == record["id"]


def test_deleted_user_token_is_rejected(mu_isolated_root):
    record = save_user("stu_deleted", hash_password("pw-deleted-1234"), role="user")
    payload = _payload("stu_deleted", "user", record["id"])

    assert _live(payload) is not None
    assert delete_user("stu_deleted") is True
    assert _live(payload) is None


def test_disabled_user_token_is_rejected(mu_isolated_root):
    record = save_user("stu_disabled", hash_password("pw-disabled-1234"), role="user")
    payload = _payload("stu_disabled", "user", record["id"])

    _disable("stu_disabled")

    assert _live(payload) is None


def test_role_change_is_reflected_on_the_next_request(mu_isolated_root):
    record = save_user("stu_promoted", hash_password("pw-promoted-1234"), role="user")
    payload = _payload("stu_promoted", "user", record["id"])

    identity_module.set_role("stu_promoted", "admin")

    live = _live(payload)
    assert live is not None
    assert live.role == "admin"


def test_unknown_account_token_passes_unless_tombstoned(mu_isolated_root):
    """A token we signed for a username that has no local record has to survive
    revalidation: external/imported identities (and the bootstrap admin) live
    outside ``users.json``. Only an explicit deletion tombstone kills it."""
    from deeptutor.multi_user.revocation import revoke

    assert _live(_payload("ghost", "user", "u_missing")) is not None

    revoke("ghost", user_id="u_missing", reason="user_deleted")

    assert _live(_payload("ghost", "user", "u_missing")) is None


def test_recreated_username_rejects_the_old_token(mu_isolated_root):
    old = save_user("stu_returning", hash_password("pw-returning-1234"), role="user")
    old_payload = _payload("stu_returning", "user", old["id"])
    identity_module.delete_user("stu_returning")

    assert _live(old_payload) is None

    fresh = save_user("stu_returning", hash_password("pw-returning-5678"), role="user")

    assert _live(old_payload) is None, "the stale token must not survive the same-username re-creation"
    assert _live(_payload("stu_returning", "user", fresh["id"])) is not None


def test_user_id_mismatch_is_rejected(mu_isolated_root):
    save_user("stu_swap", hash_password("pw-swap-1234"), role="user")

    assert _live(_payload("stu_swap", "user", "u_someone_else")) is None


def test_bootstrap_admin_token_still_works(mu_isolated_root, monkeypatch):
    from deeptutor.services import auth as auth_service

    monkeypatch.setattr(auth_service, "AUTH_USERNAME", "operator")
    monkeypatch.setattr(auth_service, "AUTH_PASSWORD_HASH", hash_password("pw-operator-1234"))
    # The bootstrap admin lives in ``auth.json`` rather than ``users.json``; the
    # loader merges it in memory, so the token must survive revalidation even
    # though the store is empty (#849).
    monkeypatch.setattr(auth_service, "AUTH_ENABLED", True)

    live = _live(_payload("operator", "admin", ""))

    assert live is not None
    assert live.role == "admin"
