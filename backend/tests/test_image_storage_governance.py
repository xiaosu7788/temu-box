from __future__ import annotations

from app.services import image_storage


class FakeS3Client:
    def __init__(self):
        self.versioning_status = "Suspended"
        self.lifecycle_rules = [
            {"ID": "site-rule", "Status": "Enabled", "Filter": {"Prefix": "uploads/"}, "Expiration": {"Days": 90}},
            {
                "ID": "temubox-image-results-noncurrent",
                "Status": "Enabled",
                "Filter": {"Prefix": "old/results/"},
                "NoncurrentVersionExpiration": {"NoncurrentDays": 30},
            },
        ]
        self.last_versioning = None

    def get_bucket_versioning(self, **_kwargs):
        return {"Status": self.versioning_status}

    def get_bucket_lifecycle_configuration(self, **_kwargs):
        return {"Rules": list(self.lifecycle_rules)}

    def put_bucket_versioning(self, **kwargs):
        self.last_versioning = kwargs["VersioningConfiguration"]["Status"]
        self.versioning_status = self.last_versioning

    def put_bucket_lifecycle_configuration(self, **kwargs):
        self.lifecycle_rules = list(kwargs["LifecycleConfiguration"]["Rules"])

    def delete_bucket_lifecycle(self, **_kwargs):
        self.lifecycle_rules = []


def test_admin_configuration_reads_primary_and_backup_governance(monkeypatch):
    primary = FakeS3Client()
    backup = FakeS3Client()
    monkeypatch.setattr(image_storage, "IMAGE_STORAGE_MODE", "s3")
    monkeypatch.setattr(image_storage, "IMAGE_S3_ENDPOINT", "https://primary.example.test")
    monkeypatch.setattr(image_storage, "IMAGE_S3_BUCKET", "primary-bucket")
    monkeypatch.setattr(image_storage, "IMAGE_S3_ACCESS_KEY", "access")
    monkeypatch.setattr(image_storage, "IMAGE_S3_SECRET_KEY", "secret")
    monkeypatch.setattr(image_storage, "IMAGE_S3_BACKUP_ENDPOINT", "https://backup.example.test")
    monkeypatch.setattr(image_storage, "IMAGE_S3_BACKUP_BUCKET", "backup-bucket")
    monkeypatch.setattr(image_storage, "IMAGE_S3_BACKUP_ACCESS_KEY", "access")
    monkeypatch.setattr(image_storage, "IMAGE_S3_BACKUP_SECRET_KEY", "secret")
    monkeypatch.setattr(image_storage, "_client", lambda: primary)
    monkeypatch.setattr(image_storage, "_backup_client", lambda: backup)

    configuration = image_storage.admin_configuration()

    assert configuration["primary"]["governance"]["versioning"] == "suspended"
    assert configuration["backup"]["governance"]["noncurrent_version_expiration_days"] == 30
    assert "secret" not in str(configuration)


def test_image_lifecycle_changes_preserve_unrelated_bucket_rules(monkeypatch):
    client = FakeS3Client()
    monkeypatch.setattr(image_storage, "_storage_target", lambda _target: (client, "test-bucket", "temubox/results/"))

    configured = image_storage.set_bucket_lifecycle("primary", 45)

    assert configured["noncurrent_version_expiration_days"] == 45
    assert len(client.lifecycle_rules) == 2
    assert client.lifecycle_rules[0]["ID"] == "site-rule"
    assert client.lifecycle_rules[1]["Filter"] == {"Prefix": "temubox/results/"}
    assert client.lifecycle_rules[1]["NoncurrentVersionExpiration"] == {"NoncurrentDays": 45}

    disabled = image_storage.set_bucket_lifecycle("primary", None)

    assert disabled["noncurrent_version_expiration_days"] is None
    assert len(client.lifecycle_rules) == 1
    assert client.lifecycle_rules[0]["ID"] == "site-rule"


def test_image_storage_versioning_can_be_enabled_or_suspended(monkeypatch):
    client = FakeS3Client()
    monkeypatch.setattr(image_storage, "_storage_target", lambda _target: (client, "test-bucket", "temubox/results/"))

    enabled = image_storage.set_bucket_versioning("backup", True)
    assert enabled["versioning"] == "enabled"
    assert client.last_versioning == "Enabled"

    suspended = image_storage.set_bucket_versioning("backup", False)
    assert suspended["versioning"] == "suspended"
    assert client.last_versioning == "Suspended"
