import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from virtualdevice.server.members import Members
from virtualdevice.server.store import Store, password_hash


@pytest.fixture
def workspace(tmp_path):
    store = Store(str(tmp_path / "server.sqlite3"))
    try:
        owner = store.ensure_user("owner@example.test", "Owner", "operator", "owner-password")
        yield store, Members(store), owner["id"]
    finally:
        store.close()


def test_member_creation_reserves_role_and_scope_with_a_one_time_invitation(workspace):
    store, members, administrator_id = workspace
    member, code, expires = members.create(name="New operator", email="MEMBER@example.test", role="operator")
    assert member == {"id": member["id"], "email": "member@example.test", "name": "New operator",
                      "role": "operator", "disabled": False, "invitation_pending": True}
    assert time.time() + 23 * 3600 < expires <= time.time() + 24 * 3600
    saved = store.user("member@example.test")
    assert saved["password"] == ""
    assert store.card_access(saved["id"]) == {}
    assert members.list(administrator_id) == [member]
    assert members.create(name="Duplicate", email="member@example.test", role="viewer") is None
    stored = store.db.execute("SELECT code_hash FROM member_invitations WHERE user_id=?", (member["id"],)).fetchone()
    assert code not in stored["code_hash"]

    hashed = password_hash("member-password")
    assert members.activate(code, hashed) == {**saved, "password": hashed}
    assert members.activate(code, password_hash("different-password")) is None
    assert members.renew(member["id"], administrator_id) is None
    assert members.list(administrator_id) == [{**member, "invitation_pending": False}]


def test_expired_invites_can_be_replaced_without_adopting_legacy_accounts(workspace):
    store, members, administrator_id = workspace
    legacy = store.ensure_user("legacy@example.test", "Legacy", "viewer")
    demo = store.ensure_user("operator@demo.local", "Demo", "operator")
    member, expired, _ = members.create(name="Invitee", email="invitee@example.test", role="viewer")
    with store.db:
        store.db.execute("UPDATE member_invitations SET expires=0")
    assert members.activate(expired, "new-hash") is None
    assert members.renew(legacy["id"], administrator_id) is None
    assert members.change_role(administrator_id, "viewer", administrator_id) is None
    assert members.change_role(demo["id"], "viewer", administrator_id) is None
    assert members.create(name="Invalid", email="new@demo.local", role="viewer") is None
    by_email = {account["email"]: account for account in members.list(administrator_id)}
    assert list(by_email) == ["invitee@example.test", "legacy@example.test"]
    assert by_email[legacy["email"]]["invitation_pending"] is False
    assert by_email[member["email"]]["invitation_pending"] is True

    updated, replacement, _ = members.renew(member["id"], administrator_id)
    assert updated == member
    assert replacement != expired
    store.disable_user(member["email"])
    assert members.activate(replacement, "new-hash") is None
    assert members.renew(member["id"], administrator_id) is None


def test_role_change_fences_sessions_and_never_revives_old_control_permissions(workspace):
    store, members, administrator_id = workspace
    member = store.ensure_user("member@example.test", "Member", "operator", "member-password")
    member_id = member["id"]
    store.set_card_access(member_id, {"lab:a": "operator", "lab:b": "viewer"})
    cookie = store.new_session(member_id, 300)
    pairing, _ = store.issue_agent_code(member_id, 300)

    same, changed = members.change_role(member_id, "operator", administrator_id)
    assert same["role"] == "operator" and not changed
    assert store.session(cookie) is not None

    viewer, changed = members.change_role(member_id, "viewer", administrator_id)
    assert viewer["role"] == "viewer" and changed
    assert store.session(cookie) is None
    assert store.card_access(member_id) == {"lab:a": "viewer", "lab:b": "viewer"}
    member, changed = members.change_role(member_id, "operator", administrator_id)
    assert member["role"] == "operator" and changed
    assert store.card_access(member_id) == {"lab:a": "viewer", "lab:b": "viewer"}
    assert store.redeem_agent_code(pairing, "Other computer") is None


def test_invitation_can_only_be_claimed_by_one_connection(tmp_path):
    database = str(tmp_path / "workspace.sqlite3")
    first, second = Store(database), Store(database)
    try:
        members, other_members = Members(first), Members(second)
        member, code, _ = members.create(name="Viewer", email="viewer@example.test", role="viewer")
        start = Barrier(2)

        def activate(accounts, password):
            hashed = password_hash(password)
            start.wait(timeout=5)
            return accounts.activate(code, hashed)

        with ThreadPoolExecutor(max_workers=2) as executor:
            requests = [executor.submit(activate, accounts, password) for accounts, password in (
                (members, "first-password"), (other_members, "second-password"),
            )]
            (winner,) = [result for request in requests if (result := request.result(timeout=10)) is not None]
        assert winner["id"] == member["id"]
        assert first.user(member["email"])["password"] == winner["password"]
    finally:
        second.close()
        first.close()
