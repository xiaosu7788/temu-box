"""有迁移前数据时的公司级档案折叠回归。"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest
import sqlalchemy as sa

BACKEND_DIR = __import__("pathlib").Path(__file__).resolve().parents[1]


@pytest.fixture()
def alembic_env(tmp_path):
    env = dict(os.environ)
    env["DATABASE_URL"] = "sqlite:///" + (tmp_path / "populated-migration.db").as_posix()
    env["TEMUBOX_DATA_DIR"] = str(tmp_path)
    env["TEMUBOX_AUTO_CREATE_TABLES"] = "0"
    return env


def _run_upgrade(env, revision="head"):
    return subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", revision],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def _seed_pre_profile_data(database_url: str, *, conflicting_half: bool = False, conflicting_weight: bool = False):
    engine = sa.create_engine(database_url)
    with engine.begin() as connection:
        # 升级锚点对应淼龙；新增的壹珅公司不预置库存 profile。
        connection.execute(sa.text("UPDATE companies SET name='淼龙' WHERE code='default'"))
        connection.execute(sa.text("UPDATE companies SET is_default=0 WHERE code='default'"))
        # 升级锚点的默认 A 档案、一个非默认 B 分支，以及第二家公司无类别数据。
        company_columns = {column["name"] for column in sa.inspect(connection).get_columns("companies")}
        if "is_default" in company_columns:
            connection.execute(sa.text(
                "INSERT INTO companies (code,name,status,note,is_default) "
                "VALUES ('yskj','壹珅','active','',1)"
            ))
        else:
            connection.execute(sa.text("INSERT INTO companies (code,name,status,note) VALUES ('yskj','壹珅','active','')"))
        yskj_id = connection.execute(sa.text("SELECT id FROM companies WHERE code='yskj'")).scalar_one()
        connection.execute(sa.text(
            "INSERT INTO categories (code,name,template_type,set_types,enabled,is_default,sort_order,inventory_category,company_id) "
            "VALUES ('YSKJ','壹珅待定档案','no_set','[]',1,1,0,'B',:company_id)"
        ), {"company_id": yskj_id})
        yskj_category_id = connection.execute(sa.text(
            "SELECT id FROM categories WHERE company_id=:company_id AND code='YSKJ'"
        ), {"company_id": yskj_id}).scalar_one()
        connection.execute(sa.text(
            "INSERT INTO regions (company_id,code,name,currency,enabled,is_default,sort_order,created_at,updated_at) "
            "VALUES (:company_id,'YS','壹珅区域','CNY',1,1,10,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
        ), {"company_id": yskj_id})
        yskj_region_id = connection.execute(sa.text(
            "SELECT id FROM regions WHERE company_id=:company_id AND code='YS'"
        ), {"company_id": yskj_id}).scalar_one()
        connection.execute(sa.text(
            "INSERT INTO categories (code,name,template_type,set_types,enabled,is_default,sort_order,inventory_category,company_id) "
            "VALUES ('B','淼龙旧B分支','no_set','[]',1,0,20,'B',1)"
        ))
        connection.execute(sa.text(
            "INSERT INTO categories (code,name,template_type,set_types,enabled,is_default,sort_order,inventory_category,company_id) "
            "VALUES ('C','淼龙非默认档案','no_set','[]',1,0,30,'A',1)"
        ))
        region_id = connection.execute(sa.text("SELECT id FROM regions WHERE code='US' AND company_id=1")).scalar_one()
        category_ids = dict(connection.execute(sa.text("SELECT code,id FROM categories WHERE company_id=1")).all())
        category_a = category_ids["A"]
        category_b = category_ids["B"]
        connection.execute(sa.text(
            "UPDATE region_configs SET config_json=:config,version=3 WHERE region_id=:region AND category_id=:category AND module='order'"
        ), {"region": region_id, "category": category_a, "config": '{"operation_fee":11}'})
        connection.execute(sa.text(
            "INSERT INTO region_configs (region_id,category_id,module,strategy,config_json,version,updated_by,company_id) "
            "VALUES (:region,:category,'order','standard_order_v1',:config,8,NULL,1)"
        ), {"region": region_id, "category": category_b, "config": '{"operation_fee":99}'})
        connection.execute(sa.text(
            "INSERT INTO region_configs (region_id,category_id,module,strategy,config_json,version,updated_by,company_id) "
            "VALUES (:region,:category,'order','standard_order_v1',:config,9,NULL,:company_id)"
        ), {"region": yskj_region_id, "category": yskj_category_id, "config": '{"operation_fee":77}', "company_id": yskj_id})

        half_profile_b_value = "4件套" if conflicting_half else "单品"
        connection.execute(sa.text(
            "INSERT INTO half_headcost_skus (category_id,sku,inventory_category,set_type,updated_at) "
            "VALUES (:a,'SHARED-HALF','A','单品',CURRENT_TIMESTAMP),"
            "(:a,'SHARED-HALF','B',:b_value,CURRENT_TIMESTAMP),"
            "(:b,'SHARED-HALF','A','12件套',CURRENT_TIMESTAMP),"
            "(:c,'NONDEFAULT-HALF','A','12件套',CURRENT_TIMESTAMP)"
        ), {"a": category_a, "b": category_b, "c": category_ids["C"], "b_value": half_profile_b_value})
        weight_profile_b_value = 250 if conflicting_weight else 100
        connection.execute(sa.text(
            "INSERT INTO weight_headcost_skus (category_id,sku,inventory_category,weight_g,updated_at) "
            "VALUES (:a,'SHARED-WEIGHT','A',100,CURRENT_TIMESTAMP),"
            "(:a,'SHARED-WEIGHT','B',:b_value,CURRENT_TIMESTAMP),"
            "(:b,'SHARED-WEIGHT','A',900,CURRENT_TIMESTAMP),"
            "(:c,'NONDEFAULT-WEIGHT','A',900,CURRENT_TIMESTAMP)"
        ), {"a": category_a, "b": category_b, "c": category_ids["C"], "b_value": weight_profile_b_value})
        connection.execute(sa.text(
            "INSERT INTO half_headcost_skus (category_id,sku,inventory_category,set_type,updated_at) "
            "VALUES (:category,'YSKJ-HALF','B','6件套',CURRENT_TIMESTAMP)"
        ), {"category": yskj_category_id})
        connection.execute(sa.text(
            "INSERT INTO weight_headcost_skus (category_id,sku,inventory_category,weight_g,updated_at) "
            "VALUES (:category,'YSKJ-WEIGHT','B',321,CURRENT_TIMESTAMP)"
        ), {"category": yskj_category_id})
        connection.execute(sa.text(
            "INSERT INTO inventory_items (company_id,sku,category,price,set_type,source_sheet,manual_combo) "
            "VALUES (1,'PROFILE-SKU','A',10,'单品','旧A表',0),(1,'PROFILE-SKU','B',20,'4件套','旧B表',0)"
        ))
        connection.execute(sa.text(
            "INSERT INTO inventory_versions (source_path,file_size,mtime_ns,parser_version,sku_count,is_current,created_at,category,company_id) "
            "VALUES ('old-A.xlsx',10,10,3,1,0,CURRENT_TIMESTAMP,'A',1),('old-B.xlsx',20,20,3,1,1,CURRENT_TIMESTAMP,'B',1)"
        ))
        connection.execute(sa.text(
            "INSERT INTO app_settings (company_id,key,value,updated_at) VALUES "
            "(1,'activity_skc_rules:A','{\"single_rules\":[{\"mode\":\"last_segment\",\"delimiter\":\"-\"}]}',CURRENT_TIMESTAMP),"
            "(1,'activity_skc_rules:B','{\"single_rules\":[{\"mode\":\"after_marker\",\"marker\":\"B\"}]}',CURRENT_TIMESTAMP),"
            "(:company_id,'activity_skc_rules:YSKJ','{\"single_rules\":[{\"mode\":\"after_marker\",\"marker\":\"Y\"}]}',CURRENT_TIMESTAMP)"
        ), {"company_id": yskj_id})
        connection.execute(sa.text(
            "INSERT INTO permission_groups (name,description,permissions_json) "
            "VALUES ('legacy-category-snapshot','','{\"modules\":[\"orders\"],\"categories\":[\"A\"]}')"
        ))
        connection.execute(sa.text(
            "INSERT INTO activity_jobs (id,status,filename,stats,progress,message,logs,created_at,region_code,region_name,config_version,config_snapshot,category_code,category_name,company_id) "
            "VALUES ('legacy-activity','completed','activity.xlsx','{}',100,'done','[]',CURRENT_TIMESTAMP,'US','美国区',3,'{\"category\":{\"template_type\":\"set_based\",\"set_types\":[4,6]}}','A','淼龙默认',1)"
        ))
    engine.dispose()


def test_upgrade_collapses_selected_company_defaults_and_keeps_other_company_blank(alembic_env):
    baseline = _run_upgrade(alembic_env, "20261209_01")
    assert baseline.returncode == 0, f"迁移前版本升级失败：\n{baseline.stdout}\n{baseline.stderr}"
    _seed_pre_profile_data(alembic_env["DATABASE_URL"])
    upgraded = _run_upgrade(alembic_env)
    assert upgraded.returncode == 0, f"升级失败：\n{upgraded.stdout}\n{upgraded.stderr}"

    engine = sa.create_engine(alembic_env["DATABASE_URL"])
    with engine.connect() as connection:
        yskj_id = connection.execute(sa.text("SELECT id FROM companies WHERE code='yskj'")).scalar_one()
        companies = {row[0]: (row[1], row[2]) for row in connection.execute(sa.text("SELECT code,name,inventory_profile FROM companies")).all()}
        assert companies["default"] == ("淼龙", "A")
        assert companies["yskj"] == ("壹珅", "B")
        profiles = dict(connection.execute(sa.text("SELECT code,business_profile FROM companies")).all())
        assert profiles["default"] == "set_based"
        assert profiles["yskj"] == ""

        configs = {row[2]: row for row in connection.execute(sa.text("SELECT company_id,region_id,module,version,config_json FROM region_configs")).all()}
        assert configs["order"][:4] == (1, 1, "order", 3)
        assert json.loads(configs["order"].config_json)["operation_fee"] == 11
        assert configs["activity"][0:4] == (1, 1, "activity", 1)
        assert connection.execute(sa.text("SELECT COUNT(*) FROM region_configs WHERE company_id=:company_id"), {"company_id": yskj_id}).scalar_one() == 0

        assert connection.execute(sa.text("SELECT company_id,sku,set_type FROM half_headcost_skus ORDER BY sku")).all() == [
            (1, "SHARED-HALF", "单品")
        ]
        assert connection.execute(sa.text("SELECT company_id,sku,weight_g FROM weight_headcost_skus ORDER BY sku")).all() == [
            (1, "SHARED-WEIGHT", 100.0)
        ]
        assert connection.execute(sa.text("SELECT sku FROM legacy_half_headcost_skus_20261210 WHERE sku='YSKJ-HALF'")).scalar_one() == "YSKJ-HALF"
        assert connection.execute(sa.text("SELECT sku FROM legacy_weight_headcost_skus_20261210 WHERE sku='YSKJ-WEIGHT'")).scalar_one() == "YSKJ-WEIGHT"
        assert connection.execute(sa.text("SELECT sku FROM half_headcost_skus WHERE sku LIKE 'NONDEFAULT-%'")).all() == []
        assert connection.execute(sa.text("SELECT sku FROM weight_headcost_skus WHERE sku LIKE 'NONDEFAULT-%'")).all() == []
        assert connection.execute(sa.text("SELECT company_id,sku,price FROM inventory_items")).all() == [(1, "PROFILE-SKU", 10.0)]
        current_versions = connection.execute(sa.text("SELECT source_path,is_current FROM inventory_versions WHERE is_current=1")).all()
        assert len(current_versions) == 1
        assert current_versions[0][0].endswith("old-A.xlsx")
        assert "category" not in {column["name"] for column in sa.inspect(connection).get_columns("inventory_versions")}
        assert sa.inspect(connection).has_table("legacy_inventory_versions_20261210")

        rules = connection.execute(sa.text("SELECT value FROM app_settings WHERE company_id=1 AND key='activity_skc_rules'")).scalar_one()
        assert json.loads(rules)["single_rules"][0]["delimiter"] == "-"
        assert connection.execute(sa.text("SELECT COUNT(*) FROM app_settings WHERE company_id=:company_id AND key='activity_skc_rules'"), {"company_id": yskj_id}).scalar_one() == 0
        assert connection.execute(sa.text("SELECT COUNT(*) FROM legacy_activity_skc_rules_20261214 WHERE company_id=:company_id"), {"company_id": yskj_id}).scalar_one() == 1
        group = json.loads(connection.execute(sa.text("SELECT permissions_json FROM permission_groups WHERE name='legacy-category-snapshot'")).scalar_one())
        assert "categories" not in group
        assert "category_id" not in {column["name"] for column in sa.inspect(connection).get_columns("region_configs")}
        assert "categories" not in {column["name"] for column in sa.inspect(connection).get_columns("users")}
        job = json.loads(connection.execute(sa.text("SELECT config_snapshot FROM activity_jobs WHERE id='legacy-activity'")).scalar_one())
        assert "category" not in job and job["business_profile"]["profile"] == "set_based"
        assert sa.inspect(connection).has_table("legacy_business_categories_20261210")
    engine.dispose()


@pytest.mark.parametrize(
    ("conflict_args", "expected_sku"),
    [({"conflicting_half": True}, "SHARED-HALF"), ({"conflicting_weight": True}, "SHARED-WEIGHT")],
)
def test_upgrade_aborts_on_selected_profile_headcost_conflict(alembic_env, conflict_args, expected_sku):
    baseline = _run_upgrade(alembic_env, "20261209_01")
    assert baseline.returncode == 0, f"迁移前版本升级失败：\n{baseline.stdout}\n{baseline.stderr}"
    _seed_pre_profile_data(alembic_env["DATABASE_URL"], **conflict_args)
    upgraded = _run_upgrade(alembic_env)
    assert upgraded.returncode != 0
    assert "冲突" in upgraded.stderr
    assert expected_sku in upgraded.stderr
