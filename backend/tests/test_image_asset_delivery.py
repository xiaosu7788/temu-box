from __future__ import annotations

import io

from PIL import Image
from starlette.requests import Request

from app.database import create_user
from app.main import image_asset_file, image_asset_thumbnail
from app.services import image_studio
from app.services.auth import hash_password


CACHE_CONTROL = "private, max-age=31536000, immutable"


def _request(headers: list[tuple[str, str]] | None = None) -> Request:
    return Request({
        "type": "http",
        "method": "GET",
        "path": "/api/images/example/thumbnail",
        "headers": [(name.lower().encode(), value.encode()) for name, value in (headers or [])],
    })


def test_generated_asset_thumbnail_cache_and_delivery_headers(monkeypatch):
    user = create_user("image_asset_delivery_user", hash_password("ImageAssetDelivery12345"), status="approved")
    channel = image_studio.save_channel({
        "name": "图片交付缓存测试渠道",
        "provider": "fake",
        "model": "delivery-model",
        "priority": 1,
    })
    monkeypatch.setattr(image_studio, "_spawn", lambda _job_id: None)
    job_id = None
    try:
        job = image_studio.create_job(user["id"], {
            "prompt": "缩略图缓存测试",
            "model": "delivery-model",
            "size": "4:3",
            "count": 1,
        })
        job_id = job["id"]
        image_studio._run_job(job_id)
        completed = image_studio.get_job(job_id, user["id"])
        asset = completed["assets"][0]

        assert asset["thumbnail_url"] == f"/api/images/{asset['id']}/thumbnail?v=1"
        original_read = image_studio.image_storage.read_bytes
        read_count = 0

        def tracked_read(key):
            nonlocal read_count
            read_count += 1
            return original_read(key)

        monkeypatch.setattr(image_studio.image_storage, "read_bytes", tracked_read)
        first = image_studio.get_asset_thumbnail(asset["id"], user["id"])
        second = image_studio.get_asset_thumbnail(asset["id"], user["id"])

        assert first == second
        assert read_count == 1
        with Image.open(io.BytesIO(first)) as thumbnail:
            assert thumbnail.format == "WEBP"
            assert thumbnail.width <= image_studio.IMAGE_THUMBNAIL_MAX_SIZE
            assert thumbnail.height <= image_studio.IMAGE_THUMBNAIL_MAX_SIZE

        original_response = image_asset_file(asset["id"], user)
        assert original_response.headers["cache-control"] == CACHE_CONTROL
        assert original_response.headers["vary"] == "Cookie"

        thumbnail_response = image_asset_thumbnail(asset["id"], _request(), user)
        assert thumbnail_response.media_type == "image/webp"
        assert thumbnail_response.headers["cache-control"] == CACHE_CONTROL
        assert thumbnail_response.headers["vary"] == "Cookie"
        etag = thumbnail_response.headers["etag"]

        not_modified = image_asset_thumbnail(asset["id"], _request([("If-None-Match", etag)]), user)
        assert not_modified.status_code == 304
        assert not_modified.headers["cache-control"] == CACHE_CONTROL
    finally:
        if job_id:
            image_studio.delete_job(job_id, user["id"])
        image_studio.delete_channel(channel["id"])
