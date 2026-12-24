import base64
import json
import urllib.parse

from sqlalchemy import delete

from app.database import AppSetting, SYSTEM_COMPANY_ID, db_session
from app.services import credential_cipher, feishu_inventory, feishu_settings, permissions


KEY = base64.b64encode(b"k" * 32).decode()


def _clear_settings():
    with db_session() as session:
        session.execute(
            delete(AppSetting).where(
                AppSetting.company_id == SYSTEM_COMPANY_ID,
                AppSetting.key.in_(
                    [
                        feishu_settings.SETTING_KEY,
                        feishu_settings.COLUMN_ORDER_KEY,
                        feishu_settings.COLUMN_WIDTHS_KEY,
                    ]
                ),
            )
        )


def test_feishu_settings_encrypts_secrets_and_masks_admin_view(monkeypatch):
    _clear_settings()
    monkeypatch.setattr(credential_cipher, "CREDENTIAL_KEY", KEY)
    monkeypatch.setattr(feishu_settings, "FEISHU_APP_ID", "")
    monkeypatch.setattr(feishu_settings, "FEISHU_APP_SECRET", "")
    monkeypatch.setattr(feishu_settings, "FEISHU_USER_ACCESS_TOKEN", "")
    monkeypatch.setattr(feishu_settings, "FEISHU_REFRESH_TOKEN", "")
    try:
        view = feishu_settings.save_admin(
            {
                "app_id": "cli_test",
                "app_secret": "secret-value",
                "user_access_token": "user-token-value",
                "refresh_token": "refresh-token-value",
            }
        )
        assert view["app_id"] == "cli_test"
        assert view["app_secret_configured"] is True
        assert view["user_access_token_configured"] is True
        assert view["refresh_token_configured"] is True
        serialized = json.dumps(view, ensure_ascii=False)
        assert "secret-value" not in serialized
        assert "user-token-value" not in serialized
        assert "refresh-token-value" not in serialized

        stored = feishu_settings._load_stored()
        assert stored["app_secret"] != "secret-value"
        assert stored["user_access_token"] != "user-token-value"
        assert stored["refresh_token"] != "refresh-token-value"

        effective = feishu_settings.get_effective_credentials()
        assert effective["app_secret"] == "secret-value"
        assert effective["user_access_token"] == "user-token-value"
        assert effective["refresh_token"] == "refresh-token-value"

        kept = feishu_settings.save_admin(
            {
                "app_id": "cli_test",
                "app_secret": "",
                "user_access_token": "",
                "refresh_token": "",
            }
        )
        assert kept["app_secret_configured"] is True
        assert feishu_settings.get_effective_credentials()["app_secret"] == "secret-value"
    finally:
        _clear_settings()


def test_feishu_inventory_refreshes_with_backend_credentials(monkeypatch, tmp_path):
    _clear_settings()
    monkeypatch.setattr(credential_cipher, "CREDENTIAL_KEY", KEY)
    monkeypatch.setattr(feishu_settings, "FEISHU_APP_ID", "env-app")
    monkeypatch.setattr(feishu_settings, "FEISHU_APP_SECRET", "env-secret")
    monkeypatch.setattr(feishu_settings, "FEISHU_USER_ACCESS_TOKEN", "")
    monkeypatch.setattr(feishu_settings, "FEISHU_REFRESH_TOKEN", "")
    monkeypatch.setattr(feishu_inventory, "FEISHU_TOKEN_FILE", tmp_path / "missing-token.json")
    monkeypatch.setattr(feishu_inventory, "FEISHU_USER_TOKEN_EXPIRES_AT", 0)
    captured = {}

    def fake_form(_url, form, timeout=30):
        captured.update(form)
        return {
            "access_token": "new-access-token",
            "expires_in": 7200,
            "refresh_token": "new-refresh-token",
            "refresh_token_expires_in": 604800,
        }

    monkeypatch.setattr(feishu_inventory, "_request_form_json", fake_form)
    try:
        feishu_settings.save_admin(
            {
                "app_id": "cli_backend",
                "app_secret": "backend-secret",
                "user_access_token": "",
                "refresh_token": "backend-refresh",
            }
        )

        token = feishu_inventory.get_user_access_token()

        assert token == "new-access-token"
        assert captured["client_id"] == "cli_backend"
        assert captured["client_secret"] == "backend-secret"
        assert captured["refresh_token"] == "backend-refresh"
        effective = feishu_settings.get_effective_credentials()
        assert effective["user_access_token"] == "new-access-token"
        assert effective["refresh_token"] == "new-refresh-token"
    finally:
        _clear_settings()


def test_feishu_admin_view_reports_oauth_token_file(monkeypatch, tmp_path):
    _clear_settings()
    token_path = tmp_path / "feishu_oauth_token.json"
    token_path.write_text(
        json.dumps({"access_token": "file-access", "refresh_token": "file-refresh"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(feishu_settings, "FEISHU_APP_ID", "")
    monkeypatch.setattr(feishu_settings, "FEISHU_APP_SECRET", "")
    monkeypatch.setattr(feishu_settings, "FEISHU_USER_ACCESS_TOKEN", "")
    monkeypatch.setattr(feishu_settings, "FEISHU_REFRESH_TOKEN", "")
    monkeypatch.setattr(feishu_settings, "FEISHU_TOKEN_FILE", token_path)

    view = feishu_settings.get_admin_view()

    assert view["user_access_token_configured"] is True
    assert view["user_access_token_source"] == "token_file"
    assert view["refresh_token_configured"] is True
    assert view["refresh_token_source"] == "token_file"
    assert "file-access" not in json.dumps(view, ensure_ascii=False)


def test_feishu_settings_route_requires_system_admin_module():
    assert permissions.resolve_admin_module("/api/admin/feishu-settings") == "system"
    assert permissions.resolve_admin_module("/api/admin/feishu-oauth/start") == "system"
    assert permissions.resolve_admin_module("/api/admin/feishu-columns") == "system"
    assert permissions.resolve_admin_module("/api/admin/feishu-column-widths") == "system"


def test_feishu_column_order_can_be_saved_and_applied():
    _clear_settings()
    try:
        saved = feishu_settings.save_column_order(
            ["子SKU产品名", "子SKU编码", "自定义列"]
        )
        assert saved == ["子SKU产品名", "子SKU编码", "自定义列"]
        assert feishu_settings.get_column_order() == saved
        assert feishu_inventory.order_columns(
            ["其他列", "子SKU编码", "子SKU产品名"]
        ) == ["子SKU产品名", "子SKU编码", "其他列"]
    finally:
        _clear_settings()


def test_feishu_column_widths_can_be_saved():
    _clear_settings()
    try:
        saved = feishu_settings.save_column_widths(
            {"子SKU编码": 220, "供应商": 160}
        )
        assert saved == {"子SKU编码": 220, "供应商": 160}
        assert feishu_settings.get_column_widths() == saved
    finally:
        _clear_settings()


def test_feishu_oauth_url_and_callback_save_tokens(monkeypatch):
    _clear_settings()
    monkeypatch.setattr(credential_cipher, "CREDENTIAL_KEY", KEY)
    monkeypatch.setattr(feishu_settings, "FEISHU_OAUTH_REDIRECT_URI", "http://127.0.0.1:8089/callback")
    captured = {}

    def fake_token_request(_url, form, timeout=30):
        captured.update(form)
        return {
            "access_token": "oauth-access",
            "refresh_token": "oauth-refresh",
            "expires_in": 7200,
        }

    monkeypatch.setattr(feishu_settings, "_oauth_post_form", fake_token_request)
    try:
        feishu_settings.save_admin(
            {"app_id": "cli_oauth", "app_secret": "oauth-secret"}
        )
        url = feishu_settings.oauth_authorization_url()
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)

        assert query["client_id"] == ["cli_oauth"]
        assert query["redirect_uri"] == ["http://127.0.0.1:8089/callback"]
        state = query["state"][0]
        view = feishu_settings.complete_oauth("callback-code", state)

        assert view["user_access_token_configured"] is True
        assert view["refresh_token_configured"] is True
        assert "oauth-access" not in json.dumps(view)
        assert captured["grant_type"] == "authorization_code"
        assert captured["code"] == "callback-code"
        effective = feishu_settings.get_effective_credentials()
        assert effective["user_access_token"] == "oauth-access"
        assert effective["refresh_token"] == "oauth-refresh"
    finally:
        _clear_settings()
