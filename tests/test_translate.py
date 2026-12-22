import pytest

from skyhigh.translate import RequestInvalid, translate

BASE = {
    "request_id": "REQ-004211",
    "requester_upn": "a.khan@skyhigh.local",
    "app_name": "payments",
    "size": "medium",
    "os": "rhel9",
    "high_availability": "yes",
    "performance_tier": "gold",
    "environment": "prod",
    "security_zone": "pci",
    "cost_centre": "CC1042",
    "data_disk_gb": 200,
}


def test_ha_yes_gives_two_vms_and_anti_affinity():
    v = translate(BASE)
    assert v["vm_names"] == ["payments-prod-01", "payments-prod-02"]
    assert v["anti_affinity"] is True
    assert v["ha_restart_priority"] == "high"


def test_size_tier_and_zone_map_to_technical_values():
    v = translate(BASE)
    assert (v["vcpu"], v["memory_mb"]) == (4, 16384)
    assert v["storage_policy"] == "vsan-esa-raid1-ftt1"
    assert v["nsx_segment"] == "seg-pci-cde"
    assert v["nsx_tags"]["zone"] == "pci"
    assert v["nsx_tags"]["state"] == "provisioning"
    assert v["required_ad_group"] == "SG-Zone-PCI-Writers"
    assert v["ansible"]["hardening_profile"] == "cis_level2_pci"


def test_ha_no_gives_one_vm():
    v = translate({**BASE, "high_availability": "no"})
    assert v["vm_names"] == ["payments-prod-01"]
    assert v["anti_affinity"] is False


def test_same_input_same_output():
    assert translate(BASE) == translate(dict(BASE))


@pytest.mark.parametrize("change, message", [
    ({"backup": "no"}, "backup cannot be turned off in prod"),
    ({"environment": "dev"}, "PCI zone has no dev"),
    ({"size": "huge"}, "is not one of"),
    ({"app_name": "Bad Name"}, "does not match"),
])
def test_rejects_bad_requests(change, message):
    with pytest.raises(RequestInvalid, match=message):
        translate({**BASE, **change})
