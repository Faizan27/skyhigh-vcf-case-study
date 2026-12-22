from skyhigh.gate import check_zone_write

PCI = "CN=SG-Zone-PCI-Writers,OU=Groups,DC=skyhigh,DC=local"


class FakeAD:
    def __init__(self, users, groups, members, disabled=()):
        self.users, self.groups, self.members, self.disabled = users, groups, members, set(disabled)

    def find_user_dn(self, upn):
        return self.users.get(upn)

    def group_dn(self, name):
        return self.groups.get(name)

    def is_enabled(self, dn):
        return dn not in self.disabled

    def is_member_in_chain(self, user_dn, group_dn):
        return (user_dn, group_dn) in self.members


USER = "CN=Aisha Khan,OU=Staff,DC=skyhigh,DC=local"
AD = FakeAD({"a.khan@skyhigh.local": USER}, {"SG-Zone-PCI-Writers": PCI}, {(USER, PCI)})


def test_member_is_allowed():
    d = check_zone_write(AD, "a.khan@skyhigh.local", "pci", "SG-Zone-PCI-Writers")
    assert d.allowed
    assert d.checks == ["user_exists", "user_enabled", "group_exists", "member_in_chain"]


def test_non_member_is_denied():
    ad = FakeAD({"b.lee@skyhigh.local": "CN=B Lee"}, {"SG-Zone-PCI-Writers": PCI}, set())
    d = check_zone_write(ad, "b.lee@skyhigh.local", "pci", "SG-Zone-PCI-Writers")
    assert not d.allowed and "not a member" in d.reason


def test_disabled_account_is_denied():
    ad = FakeAD({"a.khan@skyhigh.local": USER}, {"SG-Zone-PCI-Writers": PCI}, {(USER, PCI)},
                disabled=[USER])
    assert not check_zone_write(ad, "a.khan@skyhigh.local", "pci", "SG-Zone-PCI-Writers").allowed


def test_missing_group_fails_closed():
    ad = FakeAD({"a.khan@skyhigh.local": USER}, {}, set())
    d = check_zone_write(ad, "a.khan@skyhigh.local", "pci", "SG-Zone-PCI-Writers")
    assert not d.allowed and "fail closed" in d.reason
