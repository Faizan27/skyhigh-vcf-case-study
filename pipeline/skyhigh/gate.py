"""Validation gate: may this person write to this security zone?

Runs before Terraform plans anything. The answer comes from Active Directory,
never from the request itself, and the decision is logged either way.

AD query used (LDAP, nested groups included):

  base:   the requester's own DN, found by userPrincipalName
  filter: (memberOf:1.2.840.113556.1.4.1941:=CN=SG-Zone-PCI-Writers,OU=Groups,DC=skyhigh,DC=local)

1.2.840.113556.1.4.1941 is LDAP_MATCHING_RULE_IN_CHAIN, which makes AD walk
nested group membership server-side, so "member of a group that is a member
of SG-Zone-PCI-Writers" also counts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

IN_CHAIN = "1.2.840.113556.1.4.1941"


class Directory(Protocol):
    def find_user_dn(self, upn: str) -> str | None: ...
    def group_dn(self, name: str) -> str | None: ...
    def is_member_in_chain(self, user_dn: str, group_dn: str) -> bool: ...
    def is_enabled(self, user_dn: str) -> bool: ...


@dataclass
class GateDecision:
    allowed: bool
    reason: str
    requester_upn: str
    security_zone: str
    required_group: str
    checks: list[str] = field(default_factory=list)


def check_zone_write(directory: Directory, upn: str, zone: str, required_group: str) -> GateDecision:
    """Deny by default; allow only when every check passes."""
    d = GateDecision(False, "", upn, zone, required_group)

    user_dn = directory.find_user_dn(upn)
    d.checks.append("user_exists")
    if not user_dn:
        d.reason = "requester not found in AD"
        return d

    d.checks.append("user_enabled")
    if not directory.is_enabled(user_dn):
        d.reason = "requester account is disabled"
        return d

    group_dn = directory.group_dn(required_group)
    d.checks.append("group_exists")
    if not group_dn:
        d.reason = f"zone group {required_group} not found (fail closed)"
        return d

    d.checks.append("member_in_chain")
    if not directory.is_member_in_chain(user_dn, group_dn):
        d.reason = f"requester is not a member of {required_group}"
        return d

    d.allowed, d.reason = True, "requester holds write access to the zone"
    return d


class LdapDirectory:
    """Real AD lookups with ldap3. The service account is read-only.

    Credentials come from the pipeline's secret store (for example Vault via
    OIDC), never from the repository.
    """

    def __init__(self, url: str, bind_dn: str, password: str, base_dn: str):
        import ldap3  # imported here so unit tests don't need it

        server = ldap3.Server(url, use_ssl=True, get_info=ldap3.NONE)
        self._conn = ldap3.Connection(server, bind_dn, password, auto_bind=True, read_only=True)
        self._base = base_dn

    def _one(self, filt: str, attrs: list[str] | None = None):
        self._conn.search(self._base, filt, attributes=attrs or [], size_limit=2)
        return self._conn.entries[0] if len(self._conn.entries) == 1 else None

    def find_user_dn(self, upn: str) -> str | None:
        from ldap3.utils.conv import escape_filter_chars

        e = self._one(f"(&(objectClass=user)(userPrincipalName={escape_filter_chars(upn)}))")
        return e.entry_dn if e else None

    def group_dn(self, name: str) -> str | None:
        from ldap3.utils.conv import escape_filter_chars

        e = self._one(f"(&(objectClass=group)(sAMAccountName={escape_filter_chars(name)}))")
        return e.entry_dn if e else None

    def is_enabled(self, user_dn: str) -> bool:
        # userAccountControl bit 2 (0x2) = ACCOUNTDISABLE
        self._conn.search(user_dn, "(objectClass=user)", search_scope="BASE",
                          attributes=["userAccountControl"])
        uac = int(self._conn.entries[0].userAccountControl.value)
        return not (uac & 0x2)

    def is_member_in_chain(self, user_dn: str, group_dn: str) -> bool:
        from ldap3.utils.conv import escape_filter_chars

        self._conn.search(user_dn, f"(memberOf:{IN_CHAIN}:={escape_filter_chars(group_dn)})",
                          search_scope="BASE")
        return len(self._conn.entries) == 1
