from fastapi.testclient import TestClient

from app.database import create_user, list_users
from app.main import app
from app.services.auth import hash_password

ADMIN_PASSWORD = "UserPass12345"
USER_PASSWORD = "UserPass12345"


def _make_user(username, password, *, role="user", status="pending", company_id=None):
    return create_user(username, hash_password(password), role=role, status=status, company_id=company_id)


def _login(client, username, password):
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


def _create_group(client, name="新员工默认权限"):
    response = client.post("/api/admin/permission-groups", json={
        "name": name,
        "description": "",
        "permissions": {"modules": ["orders", "inventory"], "store_modules": [], "admin_modules": []},
    })
    assert response.status_code == 201, response.text
    return response.json()


def test_first_approval_applies_selected_group_without_changing_company():
    admin = _make_user("approve_group_admin", ADMIN_PASSWORD, role="admin", status="approved")
    applicant = _make_user("approve_group_applicant", USER_PASSWORD)
    with TestClient(app) as client:
        _login(client, admin["username"], ADMIN_PASSWORD)
        group = _create_group(client)
        response = client.post(f"/api/admin/users/{applicant['id']}/approve", json={"permission_group_id": group["id"]})
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "approved"
        assert response.json()["company_id"] == applicant["company_id"]
    saved = next(row for row in list_users() if row["id"] == applicant["id"])
    assert saved["modules"] == ["orders", "inventory"]
    assert saved["admin_modules"] == []
    assert saved["store_access"] is False


def test_bulk_first_approval_applies_group_to_all_selected_users():
    admin = _make_user("bulk_approve_group_admin", ADMIN_PASSWORD, role="admin", status="approved")
    applicants = [_make_user("bulk_group_a", USER_PASSWORD), _make_user("bulk_group_b", USER_PASSWORD)]
    with TestClient(app) as client:
        _login(client, admin["username"], ADMIN_PASSWORD)
        group = _create_group(client, "批量新员工")
        response = client.patch("/api/admin/users/bulk", json={
            "user_ids": [user["id"] for user in applicants],
            "status": "approved",
            "permission_group_id": group["id"],
        })
        assert response.status_code == 200, response.text
        assert response.json()["updated"] == 2
        assert all(item["status"] == "approved" for item in response.json()["items"])
    saved = {row["id"]: row for row in list_users()}
    for applicant in applicants:
        row = saved[applicant["id"]]
        assert row["modules"] == ["orders", "inventory"]
        assert row["company_id"] == applicant["company_id"]


def test_delegated_approver_cannot_apply_permission_group():
    from app.database import update_user_credentials

    delegated = _make_user("approve_group_delegated", ADMIN_PASSWORD, status="approved")
    update_user_credentials(delegated["id"], admin_modules=["users"])
    applicant = _make_user("approve_group_delegated_applicant", USER_PASSWORD)
    with TestClient(app) as client:
        _login(client, delegated["username"], ADMIN_PASSWORD)
        group = client.post("/api/admin/permission-groups", json={"name": "防越权", "description": "", "permissions": {"modules": ["orders"]}})
        assert group.status_code == 403
        response = client.post(f"/api/admin/users/{applicant['id']}/approve", json={"permission_group_id": 999999})
        assert response.status_code == 403
    row = next(item for item in list_users() if item["id"] == applicant["id"])
    assert row["status"] == "pending"


def test_bulk_approval_group_does_not_change_each_company_data_scope():
    from app.database import create_company

    admin = _make_user("bulk_company_group_admin", ADMIN_PASSWORD, role="admin", status="approved")
    company_a = create_company("group-company-a", "公司A")
    company_b = create_company("group-company-b", "公司B")
    applicant_a = _make_user("group_applicant_a", USER_PASSWORD, company_id=company_a["id"])
    applicant_b = _make_user("group_applicant_b", USER_PASSWORD, company_id=company_b["id"])
    with TestClient(app) as client:
        _login(client, admin["username"], ADMIN_PASSWORD)
        group = _create_group(client, "跨公司数据域测试")
        response = client.patch("/api/admin/users/bulk", json={
            "user_ids": [applicant_a["id"], applicant_b["id"]],
            "status": "approved",
            "permission_group_id": group["id"],
        })
        assert response.status_code == 200, response.text
    rows = {row["id"]: row for row in list_users()}
    assert rows[applicant_a["id"]]["company_id"] == company_a["id"]
    assert rows[applicant_b["id"]]["company_id"] == company_b["id"]


def test_permission_group_only_applies_to_pending_user_and_missing_group_does_not_approve():
    admin = _make_user("approve_group_pending_admin", ADMIN_PASSWORD, role="admin", status="approved")
    applicant = _make_user("approve_group_pending_user", USER_PASSWORD)
    with TestClient(app) as client:
        _login(client, admin["username"], ADMIN_PASSWORD)
        response = client.post(f"/api/admin/users/{applicant['id']}/approve", json={"permission_group_id": 999999})
        assert response.status_code in (400, 404)
    row = next(item for item in list_users() if item["id"] == applicant["id"])
    assert row["status"] == "pending"
