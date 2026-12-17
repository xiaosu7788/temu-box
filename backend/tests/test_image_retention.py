from datetime import timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from app.database import ImageAsset, SessionLocal, create_user
from app.services import cleanup, image_studio, system
from app.services.auth import hash_password


def _completed_job(user_id: int, model: str, prompt: str) -> str:
    job = image_studio.create_job(user_id, {"prompt": prompt, "model": model, "count": 1})
    image_studio._run_job(job["id"])
    return job["id"]


def test_expired_image_cleanup_preserves_history_materials_and_billing(monkeypatch):
    user = create_user("image_retention_cleanup_user", hash_password("ImageRetention12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "图片保留清理测试渠道",
        "provider": "fake",
        "model": "retention-model",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    job_ids: list[str] = []
    material_ids: list[str] = []
    try:
        old_job_id = _completed_job(user["id"], "retention-model", "即将到期的图片")
        recent_job_id = _completed_job(user["id"], "retention-model", "仍在保留期的图片")
        job_ids.extend([old_job_id, recent_job_id])
        old_asset = image_studio.get_job(old_job_id, user["id"])["assets"][0]
        recent_asset = image_studio.get_job(recent_job_id, user["id"])["assets"][0]
        old_item = image_studio.get_asset(old_asset["id"], user["id"])
        image_studio.get_asset_thumbnail(old_asset["id"], user["id"])
        image_studio.save_assets_as_materials(user["id"], [old_asset["id"]])
        material_ids = [item["id"] for item in image_studio.list_materials(user["id"])["items"]]
        expired_at = image_studio.now() - timedelta(days=31)
        with SessionLocal.begin() as session:
            row = session.get(ImageAsset, old_asset["id"])
            row.created_at = expired_at
        period = expired_at.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m")
        before_billing = image_studio.image_billing(period)["image_count"]

        result = image_studio.cleanup_expired_image_assets(30)

        assert result["deleted_assets"] == 1
        assert result["freed_bytes"] == old_asset["bytes"]
        assert image_studio.get_asset(old_asset["id"], user["id"]) is None
        assert not Path(old_item["path"]).exists()
        assert image_studio.get_asset(recent_asset["id"], user["id"]) is not None
        old_detail = image_studio.get_job(old_job_id, user["id"])
        assert old_detail["prompt"] == "即将到期的图片"
        assert old_detail["assets"] == []
        assert old_detail["assets_cleaned"] is True
        assert image_studio.get_job(recent_job_id, user["id"])["assets"]
        assert any(item["source_asset_id"] == old_asset["id"] for item in image_studio.list_materials(user["id"])["items"])
        assert image_studio.image_billing(period)["image_count"] == before_billing
    finally:
        if material_ids:
            image_studio.delete_materials(user["id"], material_ids)
        for job_id in job_ids:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])


def test_cleanup_scheduler_runs_image_retention_when_general_cleanup_is_disabled(monkeypatch):
    user = create_user("image_retention_scheduler_user", hash_password("ImageRetentionScheduler12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "图片保留调度测试渠道",
        "provider": "fake",
        "model": "retention-schedule-model",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    original_image_settings = image_studio.image_studio_settings()
    original_system_settings = system.get()
    job_id = None
    try:
        job_id = _completed_job(user["id"], "retention-schedule-model", "调度器自动清理")
        asset_id = image_studio.get_job(job_id, user["id"])["assets"][0]["id"]
        with SessionLocal.begin() as session:
            row = session.get(ImageAsset, asset_id)
            row.created_at = image_studio.now() - timedelta(days=2)

        system.update({"cleanup_enabled": False})
        image_studio.save_image_studio_settings({
            **image_studio.DEFAULT_IMAGE_STUDIO_SETTINGS,
            "image_retention_enabled": True,
            "image_retention_days": 1,
        })
        result = cleanup.run_once()

        assert result["skipped"] is True
        assert result["image_assets"]["deleted_assets"] == 1
        assert image_studio.get_asset(asset_id, user["id"]) is None
    finally:
        image_studio.save_image_studio_settings(original_image_settings)
        system.update({"cleanup_enabled": original_system_settings["cleanup_enabled"]})
        if job_id:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])
