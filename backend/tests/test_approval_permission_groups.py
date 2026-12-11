"""首次审核时可给新用户套用全局权限组。"""

from fastapi.testclient import TestClient

from app.database import create_user, list_users
from app.main import app
from app.services.auth import hash_password

ADMIN_PASSWORD = "{{SECRET_4ftd9x2q}}"
USER_PASSWORD = "{{SECRET_c5m8v1wn}}"


def _make_user(username: str, password: str, *, role: str = "user", status: str = "pending"):
    return create_user(
        username,
        hash_password(password),
        role=role,
        status=status,
        categories=["A"],
    )


def _login(client: TestClient, username: str, password: str) -> None:
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text


def _create_group(client: TestClient, name: str = "新员工") -> dict:
    response = client.post(
        "/api/admin/permission-groups",
        json={
            "name": name,
            "description": "新用户初始权限",
            "permissions": {
                "modules": ["orders", "inventory"],
                "store_modules": [],
                "categories": ["A"],
                "admin_modules": [],
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_first_approval_applies_selected_group_without_changing_company():
    admin = _make_user("approve_group_admin", ADMIN_PASSWORD, role="admin", status="approved")
    applicant = _make_user("approve_group_applicant", USER_PASSWORD)
    with TestClient(app) as client:
        _login(client, admin["username"], ADMIN_PASSWORD)
        group = _create_group(client)
        response = client.post(
            f"/api/admin/users/{applicant['id']}/approve",
            json={"permission_group_id": group["id"]},
        )
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "approved"
        assert response.json()["company_id"] == applicant["company_id"]

    saved = next(row for row in list_users() if row["id"] == applicant["id"])
    assert saved["modules"] == ["orders", "inventory"]
    assert saved["categories"] == ["A"]
    assert saved["admin_modules"] == []
    assert saved["store_access"] is False


def test_bulk_first_approval_applies_group_to_all_selected_users():
    admin = _make_user("bulk_approve_group_admin", ADMIN_PASSWORD, role="admin", status="approved")
    applicants = [
        _make_user("bulk_group_a", USER_PASSWORD),
        _make_user("bulk_group_b", USER_PASSWORD),
    ]
    with TestClient(app) as client:
        _login(client, admin["username"], ADMIN_PASSWORD)
        group = _create_group(client, "批量新员工")
        response = client.patch(
            "/api/admin/users/bulk",
            json={
                "user_ids": [user["id"] for user in applicants],
                "status": "approved",
                "permission_group_id": group["id"],
            },
        )
        assert response.status_code == 200, response.text
        assert response.json()["updated"] == 2
        assert all(item["status"] == "approved" for item in response.json()["items"])

    saved = {row["id"]: row for row in list_users()}
    for applicant in applicants:
        row = saved[applicant["id"]]
        assert row["modules"] == ["orders", "inventory"]
        assert row["categories"] == ["A"]
        assert row["company_id"] == applicant["company_id"]


def test_delegated_approver_cannot_apply_permission_group():
    from app.database import update_user_credentials

    delegated = _make_user("approve_group_delegated", ADMIN_PASSWORD, role="user", status="approved")
    update_user_credentials(delegated["id"], admin_modules=["users"])
    applicant = _make_user("approve_group_delegated_applicant", USER_PASSWORD)
    with TestClient(app) as client:
        _login(client, "approve_group_delegated", ADMIN_PASSWORD)
        group = client.post(
            "/api/admin/permission-groups",
            json={"name": "防越权", "description": "", "permissions": {"modules": ["orders"]}},
        )
        # 权限组 API 自身为纯管理员接口，委派的 users 页面权限不能管理权限组。
        assert group.status_code == 403
        # 即使拿到 group id，普通后台子管理员也不得在审核接口套用。
        response = client.post(
            f"/api/admin/users/{applicant['id']}/approve",
            json={"permission_group_id": 999999},
        )
        assert response.status_code == 403
    row = next(item for item in list_users() if item["id"] == applicant["id"])
    assert row["status"] == "pending"


def test_bulk_approval_filters_group_categories_for_each_company():
    from app.database import create_company

    admin = _make_user("bulk_company_group_admin", ADMIN_PASSWORD, role="admin", status="approved")
    company_a = create_company("group-company-a", "公司A")
    company_b = create_company("group-company-b", "公司B")
    from app.services.categories import create_category

    create_category({"code": "A", "name": "A品类"}, company_id=company_a["id"])
    create_category({"code": "A", "name": "A品类"}, company_id=company_b["id"])
    applicant_a = create_user("group_applicant_a", hash_password(USER_PASSWORD), status="pending", categories=["*"] , company_id=company_a["id"])
    applicant_b = create_user("group_applicant_b", hash_password(USER_PASSWORD), status="pending", categories=["*"] , company_id=company_b["id"])

    with TestClient(app) as client:
        _login(client, admin["username"], ADMIN_PASSWORD)
        group = _create_group(client, "跨公司品类测试")
        # 替换组快照为公司 A/B 不同品类 code，实际公司 A/B 各自只有默认 A 品类。
        update = client.put(
            f"/api/admin/permission-groups/{group['id']}",
            json={"name": "跨公司品类测试", "description": "", "permissions": {
                "modules": ["orders"], "store_modules": [], "categories": ["A", "B"], "admin_modules": [],
            }},
        )
        assert update.status_code == 200, update.text
        applied = client.patch("/api/admin/users/bulk", json={
            "user_ids": [applicant_a["id"], applicant_b["id"]],
            "status": "approved",
            "permission_group_id": group["id"],
        })
        assert applied.status_code == 200, applied.text

    rows = {row["id"]: row for row in list_users()}
    assert rows[applicant_a["id"]]["categories"] == ["A"]
    assert rows[applicant_b["id"]]["categories"] == ["A"]
    assert rows[applicant_a["id"]]["company_id"] == company_a["id"]
    assert rows[applicant_b["id"]]["company_id"] == company_b["id"]


def test_permission_group_only_applies_to_pending_user_and_missing_group_does_not_approve():
    admin = _make_user("approve_group_guard_admin", ADMIN_PASSWORD, role="admin", status="approved")
    already_approved = _make_user("approve_group_already", USER_PASSWORD, status="approved")
    pending = _make_user("approve_group_missing", USER_PASSWORD)
    with TestClient(app) as client:
        _login(client, admin["username"], ADMIN_PASSWORD)
        group = _create_group(client, "审核限制")
        already = client.post(
            f"/api/admin/users/{already_approved['id']}/approve",
            json={"permission_group_id": group["id"]},
        )
        missing = client.post(
            f"/api/admin/users/{pending['id']}/approve",
            json={"permission_group_id": 999999},
        )
        assert already.status_code == 400
        assert missing.status_code == 400

    rows = {row["id"]: row for row in list_users()}
    assert rows[already_approved["id"]]["status"] == "approved"
    assert rows[pending["id"]]["status"] == "pending"
    assert rows[pending["id"]]["modules"] == []
