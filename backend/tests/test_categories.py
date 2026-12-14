"""公司级业务档案的配置归一化与默认值。"""

import pytest

from app.services.business_profiles import (
    business_profile_defaults,
    normalize_business_profile,
    resolve_tiers,
)


def test_set_based_profile_has_standard_business_tiers():
    profile, set_types = normalize_business_profile("set_based")
    order_types, set_keys = resolve_tiers(profile, set_types)

    assert profile == "set_based"
    assert order_types == ["单品", "4件套", "5件套", "6件套", "8件套", "10件套", "12件套"]
    assert set_keys == [4, 5, 6, 8, 10, 12]
    defaults = business_profile_defaults(profile, set_types)
    assert set(defaults["order"]["headcost"]) == set(order_types)
    assert set(defaults["activity"]["set_prices"]) == {"4", "5", "6", "8", "10", "12"}


def test_no_set_profile_has_single_item_only():
    profile, set_types = normalize_business_profile("no_set")
    order_types, set_keys = resolve_tiers(profile, set_types)

    assert order_types == ["单品"]
    assert set_keys == []
    assert business_profile_defaults(profile, set_types)["activity"]["set_prices"] == {}


def test_custom_profile_normalizes_and_sorts_set_types():
    profile, set_types = normalize_business_profile("custom_set", [8, 4, 8])

    assert profile == "custom_set"
    assert set_types == [4, 8]
    assert resolve_tiers(profile, set_types) == (["单品", "4件套", "8件套"], [4, 8])


@pytest.mark.parametrize("values", [[], [1], [31], ["not-a-number"]])
def test_custom_profile_rejects_invalid_set_types(values):
    with pytest.raises(ValueError):
        normalize_business_profile("custom_set", values)
