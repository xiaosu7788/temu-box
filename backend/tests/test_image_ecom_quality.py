import io
import json
import uuid

from PIL import Image, ImageDraw

from app.database import (
    AppSetting,
    ImageAsset,
    ImageEcomProject,
    ImageEcomSlot,
    ImageJob,
    SessionLocal,
    SYSTEM_COMPANY_ID,
    create_user,
)
from app.services import image_ecom, image_ecom_quality, image_storage, image_studio
from app.services.auth import hash_password


def _png(background: tuple[int, int, int], size: tuple[int, int] = (1024, 1024)) -> bytes:
    image = Image.new("RGB", size, background)
    draw = ImageDraw.Draw(image)
    width, height = size
    draw.rounded_rectangle(
        (width * 3 // 10, height * 3 // 10, width * 7 // 10, height * 7 // 10),
        radius=40,
        fill=(120, 120, 120),
        outline=(60, 60, 60),
        width=6,
    )
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def _create_quality_job(content: bytes, size: str = "1:1", with_reference: bool = False) -> tuple[str, str]:
    owner = create_user(
        f"quality_{uuid.uuid4().hex[:8]}",
        hash_password("QualityOwner12345"),
        status="approved",
    )
    reference_ids: list[str] = []
    if with_reference:
        uploaded = image_studio.upload_reference(
            owner["id"],
            _png((240, 240, 240)),
            "reference.png",
            "image/png",
        )
        reference_ids.append(uploaded["id"])
    project_id = uuid.uuid4().hex
    slot_id = uuid.uuid4().hex
    job_id = uuid.uuid4().hex
    asset_id = uuid.uuid4().hex
    moment = image_studio.now()
    storage_key = image_storage.put_bytes(
        image_storage.object_key("results", "png"),
        content,
        "image/png",
    )
    width, height = Image.open(io.BytesIO(content)).size
    with SessionLocal.begin() as session:
        session.add(ImageEcomProject(
            id=project_id,
            owner_id=owner["id"],
            title="质检测试",
            platform="Temu",
            category="测试",
            product_name="白色测试商品",
            product_json=json.dumps({
                "name": "白色测试商品",
                "copy_language": "zh",
                "text_render_mode": "ai",
            }, ensure_ascii=False),
            style_lock_json="{}",
            style_lock_hash="qa",
            package_key="custom",
            params_json=json.dumps({
                "conversion_driver": "visual",
                "copy_language": "zh",
                "text_render_mode": "ai",
                "references": reference_ids,
            }, ensure_ascii=False),
            status="completed",
            created_at=moment,
            updated_at=moment,
        ))
        session.add(ImageEcomSlot(
            id=slot_id,
            project_id=project_id,
            owner_id=owner["id"],
            slot_key="hero-01",
            section="hero",
            order_index=0,
            title="白底主图",
            template_id="hero-image",
            template_name="白底主图",
            template_version="1",
            variant="",
            size=size,
            candidate_count=1,
            use_reference=bool(reference_ids),
            compiled_prompt="Premium packshot on a seamless pure white #FFFFFF studio sweep.",
            negative_prompt="",
            render_json="{}",
            job_id=job_id,
            selected_asset_id=asset_id,
            created_at=moment,
            updated_at=moment,
        ))
        session.add(ImageJob(
            id=job_id,
            owner_id=owner["id"],
            prompt="质检",
            params_json=json.dumps({
                "ecom_project_id": project_id,
                "ecom_slot_id": slot_id,
                "ecom_template_id": "hero-image",
                "references": reference_ids,
            }, ensure_ascii=False),
            provider="fake",
            model="qa-model",
            requested_images=1,
            status="succeeded",
            started_at=moment,
            finished_at=moment,
            created_at=moment,
            updated_at=moment,
        ))
        session.add(ImageAsset(
            id=asset_id,
            owner_id=owner["id"],
            job_id=job_id,
            storage_key=storage_key,
            mime="image/png",
            bytes=len(content),
            width=width,
            height=height,
            sort_order=0,
            created_at=moment,
        ))
    return job_id, storage_key


def _cleanup_quality_job(job_id: str, storage_key: str) -> None:
    with SessionLocal.begin() as session:
        job = session.get(ImageJob, job_id)
        if not job:
            return
        params = image_studio._json(job.params_json, {})
        owner_id = job.owner_id
        references = list(params.get("references") or [])
        project_id = params.get("ecom_project_id")
        slot_id = params.get("ecom_slot_id")
        for asset in session.query(ImageAsset).filter(ImageAsset.job_id == job_id).all():
            session.delete(asset)
        session.delete(job)
        slot = session.get(ImageEcomSlot, slot_id)
        if slot:
            session.delete(slot)
        project = session.get(ImageEcomProject, project_id)
        if project:
            session.delete(project)
    for reference in references:
        image_studio.delete_upload(reference, owner_id)
    try:
        image_storage.delete(storage_key)
    except OSError:
        pass


def _without_vision_model():
    with SessionLocal.begin() as session:
        row = session.get(AppSetting, (SYSTEM_COMPANY_ID, image_ecom.ECOM_SETTINGS_KEY))
        previous = row.value if row else None
        if row is None:
            session.add(AppSetting(
                company_id=SYSTEM_COMPANY_ID,
                key=image_ecom.ECOM_SETTINGS_KEY,
                value=json.dumps({"qa_enabled": False}, ensure_ascii=False),
            ))
        else:
            row.value = json.dumps({"qa_enabled": False}, ensure_ascii=False)
    return previous


def _restore_settings(previous):
    with SessionLocal.begin() as session:
        row = session.get(AppSetting, (SYSTEM_COMPANY_ID, image_ecom.ECOM_SETTINGS_KEY))
        if previous is None:
            if row:
                session.delete(row)
        elif row:
            row.value = previous
        else:
            session.add(AppSetting(
                company_id=SYSTEM_COMPANY_ID,
                key=image_ecom.ECOM_SETTINGS_KEY,
                value=previous,
            ))


def test_quality_check_passes_clean_white_packshot_and_persists_report():
    previous = _without_vision_model()
    job_id, storage_key = _create_quality_job(_png((255, 255, 255)))
    try:
        report = image_ecom_quality.run_job_now(job_id)
        assert report is not None
        assert report["status"] == "passed"
        assert report["mode"] == "local"
        assert report["score"] >= 80
        with SessionLocal() as session:
            owner_id = session.get(ImageJob, job_id).owner_id
        project = image_ecom.list_projects(owner_id)
        assert project
        detail = image_ecom.get_project(project[0]["id"], project[0]["owner_id"])
        assert detail["slots"][0]["quality"]["status"] == "passed"
    finally:
        _cleanup_quality_job(job_id, storage_key)
        _restore_settings(previous)


def test_quality_check_flags_dark_white_packshot_and_wrong_ratio():
    previous = _without_vision_model()
    job_id, storage_key = _create_quality_job(_png((35, 35, 35), (1024, 768)))
    try:
        report = image_ecom_quality.run_job_now(job_id)
        assert report is not None
        assert report["status"] == "failed"
        codes = {issue["code"] for issue in report["issues"]}
        assert "ASPECT_RATIO_MISMATCH" in codes
        assert "WHITE_BACKGROUND_NOT_CLEAN" in codes
    finally:
        _cleanup_quality_job(job_id, storage_key)
        _restore_settings(previous)


def test_quality_check_combines_optional_vision_model_findings(monkeypatch):
    channel = image_studio.save_channel({
        "name": "视觉质检测试",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://vision.example.test/v1",
        "auth_mode": "none",
        "model": "qa-vision",
        "priority": 5,
    })
    with SessionLocal.begin() as session:
        row = session.get(AppSetting, (SYSTEM_COMPANY_ID, image_ecom.ECOM_SETTINGS_KEY))
        previous = row.value if row else None
        config = {
            "analysis_channel_id": channel["id"],
            "analysis_model": "qa-vision",
            "qa_enabled": True,
        }
        if row is None:
            session.add(AppSetting(
                company_id=SYSTEM_COMPANY_ID,
                key=image_ecom.ECOM_SETTINGS_KEY,
                value=json.dumps(config, ensure_ascii=False),
            ))
        else:
            row.value = json.dumps(config, ensure_ascii=False)

    def fake_chat(_channel, _settings, _messages):
        return json.dumps({
            "passed": False,
            "score": 45,
            "summary": "商品外观与参考身份不一致",
            "issues": [{
                "code": "PRODUCT_IDENTITY_MISMATCH",
                "severity": "error",
                "message": "车架结构发生变化",
            }],
        }, ensure_ascii=False)

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_chat)
    job_id, storage_key = _create_quality_job(_png((255, 255, 255)))
    try:
        report = image_ecom_quality.run_job_now(job_id)
        assert report is not None
        assert report["mode"] == "local+vision"
        assert report["status"] == "failed"
        assert report["score"] == 45
        assert any(issue["code"] == "PRODUCT_IDENTITY_MISMATCH" for issue in report["issues"])
    finally:
        _cleanup_quality_job(job_id, storage_key)
        image_studio.delete_channel(channel["id"])
        _restore_settings(previous)


def test_independent_identity_check_runs_alongside_template_quality(monkeypatch):
    channel = image_studio.save_channel({
        "name": "独立身份检测",
        "provider": "openai-compatible",
        "protocol": "openai",
        "base_url": "https://identity.example.test/v1",
        "auth_mode": "none",
        "model": "identity-vision",
        "priority": 5,
    })
    previous = _without_vision_model()
    with SessionLocal.begin() as session:
        row = session.get(AppSetting, (SYSTEM_COMPANY_ID, image_ecom.ECOM_SETTINGS_KEY))
        row.value = json.dumps({
            "analysis_channel_id": channel["id"],
            "analysis_model": "identity-vision",
            "qa_enabled": True,
        }, ensure_ascii=False)

    calls = {"identity": 0, "general": 0}

    def fake_chat(_channel, _settings, messages):
        text = json.dumps(messages, ensure_ascii=False)
        if "独立的商品身份核验器" in text:
            calls["identity"] += 1
            return json.dumps({
                "verdict": "different",
                "confidence": 92,
                "summary": "成图商品的车架结构与参考商品不同",
                "differences": ["车架连接方式改变"],
            }, ensure_ascii=False)
        calls["general"] += 1
        return json.dumps({
            "passed": True,
            "score": 96,
            "summary": "模板与文字符合要求",
            "issues": [],
        }, ensure_ascii=False)

    monkeypatch.setattr(image_ecom, "_assistant_chat", fake_chat)
    job_id, storage_key = _create_quality_job(_png((255, 255, 255)), with_reference=True)
    try:
        report = image_ecom_quality.run_job_now(job_id)
        assert report is not None
        assert calls == {"identity": 1, "general": 1}
        assert report["mode"] == "local+vision+identity"
        assert report["status"] == "failed"
        assert report["identity_status"] == "failed"
        assert report["assets"][0]["identity"]["verdict"] == "different"
        assert any(issue["code"] == "PRODUCT_IDENTITY_MISMATCH" for issue in report["issues"])
    finally:
        _cleanup_quality_job(job_id, storage_key)
        image_studio.delete_channel(channel["id"])
        _restore_settings(previous)


def test_quality_flags_similar_composition_across_project_slots():
    previous = _without_vision_model()
    shared_content = _png((240, 240, 240))
    first_job_id, first_storage_key = _create_quality_job(shared_content)
    second_job_id = ""
    second_storage_key = ""
    try:
        with SessionLocal() as session:
            first_job = session.get(ImageJob, first_job_id)
            first_slot = session.query(ImageEcomSlot).filter(
                ImageEcomSlot.job_id == first_job_id,
            ).one()
            owner_id = first_job.owner_id
            project_id = first_slot.project_id
        moment = image_studio.now()
        second_job_id = uuid.uuid4().hex
        second_slot_id = uuid.uuid4().hex
        second_asset_id = uuid.uuid4().hex
        second_storage_key = image_storage.put_bytes(
            image_storage.object_key("results", "png"),
            shared_content,
            "image/png",
        )
        with SessionLocal.begin() as session:
            session.add(ImageEcomSlot(
                id=second_slot_id,
                project_id=project_id,
                owner_id=owner_id,
                slot_key="hero-02",
                section="hero",
                order_index=1,
                title="细节卖点",
                template_id="detail-macro",
                template_name="细节卖点",
                template_version="1",
                variant="",
                size="1:1",
                candidate_count=1,
                use_reference=False,
                compiled_prompt="Macro detail view.",
                negative_prompt="",
                render_json="{}",
                job_id=second_job_id,
                selected_asset_id=second_asset_id,
                created_at=moment,
                updated_at=moment,
            ))
            session.add(ImageJob(
                id=second_job_id,
                owner_id=owner_id,
                prompt="第二个槽位",
                params_json=json.dumps({
                    "ecom_project_id": project_id,
                    "ecom_slot_id": second_slot_id,
                    "ecom_template_id": "detail-macro",
                    "references": [],
                }, ensure_ascii=False),
                provider="fake",
                model="qa-model",
                requested_images=1,
                status="succeeded",
                started_at=moment,
                finished_at=moment,
                created_at=moment,
                updated_at=moment,
            ))
            session.add(ImageAsset(
                id=second_asset_id,
                owner_id=owner_id,
                job_id=second_job_id,
                storage_key=second_storage_key,
                mime="image/png",
                bytes=len(shared_content),
                width=1024,
                height=1024,
                sort_order=0,
                created_at=moment,
            ))
        report = image_ecom_quality.run_job_now(second_job_id)
        assert report is not None
        assert report["status"] == "warning"
        assert any(issue["code"] == "SET_COMPOSITION_SIMILAR" for issue in report["issues"])
        assert image_ecom_quality._visual_hash_distance(shared_content, shared_content) == 0
    finally:
        if second_storage_key:
            with SessionLocal.begin() as session:
                second_job = session.get(ImageJob, second_job_id) if second_job_id else None
                if second_job:
                    for asset in session.query(ImageAsset).filter(ImageAsset.job_id == second_job.id).all():
                        session.delete(asset)
                    slot = session.query(ImageEcomSlot).filter(ImageEcomSlot.job_id == second_job.id).first()
                    if slot:
                        session.delete(slot)
                    session.delete(second_job)
            try:
                image_storage.delete(second_storage_key)
            except OSError:
                pass
        _cleanup_quality_job(first_job_id, first_storage_key)
        _restore_settings(previous)


def test_visual_quality_metrics_are_sanitized_and_compared_with_composition_targets():
    report = image_ecom_quality._sanitize_vision_report({
        "passed": True,
        "score": 92,
        "summary": "整体清晰",
        "metrics": {
            "subject_ratio_pct": 58,
            "whitespace_pct": 22,
            "ignored": 123,
        },
        "issues": [],
    })
    assert report is not None
    assert report["metrics"] == {"subject_ratio_pct": 58, "whitespace_pct": 22}
    image_ecom_quality._apply_composition_metrics(
        report,
        {"subject_ratio_pct": 38, "whitespace_pct": 45},
    )
    codes = {item["code"] for item in report["issues"]}
    assert codes == {"COMPOSITION_SUBJECT_RATIO", "COMPOSITION_WHITESPACE_LOW"}
    assert report["score"] <= 78


def test_pixel_visual_metrics_measure_whitespace_and_occupied_reserved_zone():
    platform_rule = {
        "reserved_canvas": [1000, 1000],
        "reserved_zones": [{
            "id": "price-zone",
            "name": "平台价格叠加区",
            "x": 0,
            "y": 0,
            "width": 250,
            "height": 160,
        }],
    }
    clean = Image.new("RGB", (1000, 1000), (255, 255, 255))
    clean_draw = ImageDraw.Draw(clean)
    clean_draw.rectangle((350, 300, 650, 700), fill=(30, 30, 30))
    clean_metrics, clean_issues = image_ecom_quality._pixel_visual_metrics(
        clean,
        platform_rule,
    )
    assert clean_metrics["pixel_background_uniform_pct"] >= 95
    assert 55 <= clean_metrics["pixel_whitespace_pct"] <= 95
    assert clean_metrics["reserved_zone_occupied_count"] == 0
    assert clean_issues == []

    occupied = clean.copy()
    occupied_draw = ImageDraw.Draw(occupied)
    occupied_draw.rectangle((20, 20, 220, 130), fill=(20, 20, 20))
    occupied_metrics, occupied_issues = image_ecom_quality._pixel_visual_metrics(
        occupied,
        platform_rule,
    )
    assert occupied_metrics["reserved_zone_occupied_count"] == 1
    assert any(
        item["code"] == "RESERVED_ZONE_OCCUPIED"
        for item in occupied_issues
    )


def test_local_report_flags_pixel_whitespace_below_slot_target():
    content = io.BytesIO()
    Image.new("RGB", (1000, 1000), (255, 255, 255)).save(content, format="PNG")
    image = Image.new("RGB", (1000, 1000), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 40, 960, 960), fill=(25, 25, 25))
    content = io.BytesIO()
    image.save(content, format="PNG")
    report = image_ecom_quality._local_asset_report(
        content.getvalue(),
        expected_size="1:1",
        slot_key="hero-custom",
        compiled_prompt="",
        visual_plan={"whitespace_pct": 48},
    )
    assert any(
        item["code"] == "COMPOSITION_WHITESPACE_LOW"
        for item in report["issues"]
    )
    assert report["metrics"]["pixel_whitespace_pct"] < 20


def test_pixel_visual_metrics_handle_smooth_gradient_and_report_center_offset():
    image = Image.new("RGB", (1000, 1000), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    for x in range(1000):
        shade = round(255 - x * 0.035)
        draw.line((x, 0, x, 999), fill=(shade, shade, shade))
    draw.rectangle((560, 320, 860, 760), fill=(28, 28, 28))

    metrics, issues = image_ecom_quality._pixel_visual_metrics(image, {})
    assert metrics["pixel_background_uniform_pct"] >= 90
    assert metrics["pixel_subject_touches_edge"] == 0
    assert metrics["pixel_subject_center_offset_x_pct"] >= 18
    assert 12 <= metrics["pixel_subject_ratio_pct"] <= 16
    assert issues == []


def test_local_report_flags_subject_touching_frame_and_large_ratio_deviation():
    image = Image.new("RGB", (1000, 1000), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 280, 390, 720), fill=(25, 25, 25))
    content = io.BytesIO()
    image.save(content, format="PNG")

    report = image_ecom_quality._local_asset_report(
        content.getvalue(),
        expected_size="1:1",
        slot_key="hero-custom",
        compiled_prompt="",
        visual_plan={
            "framing": "full",
            "subject_ratio_pct": 42,
            "whitespace_pct": 38,
        },
    )
    codes = {item["code"] for item in report["issues"]}
    assert "SUBJECT_CLIPPED" in codes
    assert "COMPOSITION_SUBJECT_RATIO" in codes


def test_complex_scene_skips_pixel_subject_area_warnings():
    image = Image.new("RGB", (1000, 1000), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    palette = [
        (22, 60, 120),
        (230, 120, 35),
        (45, 150, 80),
        (180, 40, 90),
        (245, 220, 40),
    ]
    size = 100
    for row in range(10):
        for column in range(10):
            draw.rectangle(
                (column * size, row * size, (column + 1) * size, (row + 1) * size),
                fill=palette[(row * 3 + column) % len(palette)],
            )
    content = io.BytesIO()
    image.save(content, format="PNG")

    report = image_ecom_quality._local_asset_report(
        content.getvalue(),
        expected_size="1:1",
        slot_key="hero-custom",
        compiled_prompt="",
        visual_plan={"subject_ratio_pct": 42, "whitespace_pct": 48, "framing": "full"},
    )
    codes = {item["code"] for item in report["issues"]}
    assert report["metrics"]["pixel_background_uniform_pct"] < 62
    assert "pixel_subject_ratio_pct" not in report["metrics"]
    assert "COMPOSITION_SUBJECT_RATIO" not in codes
    assert "SUBJECT_CLIPPED" not in codes


def test_vision_report_preserves_transcribed_text_for_copy_verification():
    report = image_ecom_quality._sanitize_vision_report({
        "passed": True,
        "score": 93,
        "summary": "文字清晰",
        "observed_text": ["三段折叠", "三段折叠", " 一键收车 ", ""],
        "metrics": {"subject_ratio_pct": 40, "whitespace_pct": 45},
        "issues": [],
    })
    assert report is not None
    assert report["observed_text"] == ["三段折叠", "一键收车"]


def test_observed_text_verification_flags_missing_copy_and_unexpected_text():
    slot = {
        "copy": {
            "headline": "三段折叠",
            "selling_points": ["一键收车", "轻量车架"],
        },
    }
    report = {"issues": []}
    image_ecom_quality._apply_observed_text(
        report,
        slot,
        copy_language="zh",
    )
    assert report["issues"] == []

    report = {
        "issues": [],
        "observed_text": ["三段折叠", "一键收车"],
    }
    image_ecom_quality._apply_observed_text(
        report,
        slot,
        copy_language="zh",
    )
    issue = next(item for item in report["issues"] if item["code"] == "TEXT_COPY_MISMATCH")
    assert "轻量车架" in issue["message"]

    unexpected = {
        "issues": [],
        "observed_text": ["Shop Now"],
    }
    image_ecom_quality._apply_observed_text(
        unexpected,
        {"copy": {}},
        copy_language="en",
    )
    assert any(item["code"] == "TEXT_COPY_MISMATCH" for item in unexpected["issues"])


def test_observed_text_copy_density_reports_overload_without_blocking():
    report = {
        "issues": [],
        "observed_text": ["超长标题"],
    }
    image_ecom_quality._apply_observed_text(
        report,
        {
            "copy": {
                "headline": "这是一个明显超过十五个字并且难以快速阅读的中文主标题",
                "selling_points": ["卖点一", "卖点二", "卖点三", "卖点四"],
            },
        },
        copy_language="zh",
    )
    overload = next(item for item in report["issues"] if item["code"] == "TEXT_OVERLOAD")
    assert overload["severity"] == "warning"
    assert "主标题" in overload["message"]
    assert "卖点 4 条" in overload["message"]


def test_standalone_report_can_defer_unknown_text_expectations():
    report = {
        "issues": [],
        "observed_text": ["FREE SHIPPING"],
    }
    image_ecom_quality._apply_observed_text(
        report,
        {"copy": {}},
        copy_language="en",
        assert_no_extra_text=False,
    )
    assert not any(item["code"] == "TEXT_COPY_MISMATCH" for item in report["issues"])


def test_standalone_quality_reuses_local_asset_checks():
    job_id, storage_key = _create_quality_job(_png((255, 255, 255)))
    with SessionLocal() as session:
        job = session.get(ImageJob, job_id)
        assert job is not None
        owner_id = job.owner_id
    try:
        report = image_ecom_quality.evaluate_standalone_job(
            job_id,
            slot={
                "slot_key": "standalone",
                "title": "独立图片",
                "section": "hero",
                "template_id": "hero-image",
                "template_name": "白底主图",
                "size": "1:1",
                "compiled_prompt": "Pure white packshot with a centered product.",
                "visual_plan": {},
            },
            project={
                "product": {"name": "白色测试商品"},
                "style_lock": {},
                "copy_language": "zh",
                "text_render_mode": "ai",
                "platform_rule": {},
                "visible_text_known": False,
            },
        )
        assert report is not None
        assert report["assets"]
        assert report["assets"][0]["asset_id"]
        assert report["status"] in {"passed", "warning"}
    finally:
        image_ecom_quality._RUNNING.discard(job_id)
        _cleanup_quality_job(job_id, storage_key)
