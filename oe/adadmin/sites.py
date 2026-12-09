# SPDX-License-Identifier: MIT
"""Active Directory Sites and Services: sites, subnets, site links and the domain controllers in
each site. Sites and subnets are created with Samba's own helpers (the ones samba-tool uses)."""
from __future__ import annotations

import ipaddress

import ldb

from . import AdminError
from ..control_center.localization import _
from .directory import all_values, check_name, check_value, first

NTDSDSA_OPT_IS_GC = 1


def check_subnet(value):
    try:
        return str(ipaddress.ip_network((value or "").strip(), strict=True))
    except ValueError as error:
        raise AdminError(_("A network in CIDR form is expected (for example 192.0.2.0/24)")) from error


def rdn(dn):
    return dn.split(",", 1)[0].split("=", 1)[-1]


class Sites:
    def __init__(self, directory):
        self.directory = directory
        self.db = directory.db
        self.config = str(self.db.get_config_basedn())
        self.base = f"CN=Sites,{self.config}"

    def _search(self, *args, **kwargs):
        return self.directory._search(*args, **kwargs)

    def _guard(self, operation, *args):
        try:
            return operation(*args)
        except AdminError:
            raise
        except ldb.LdbError as error:
            from .directory import _ldb_message
            raise AdminError(_ldb_message(error)) from error
        except Exception as error:  # samba.sites / samba.subnets raise their own exceptions with readable text
            raise AdminError(str(error)) from error

    # Sites
    def sites(self):
        found = self._search(self.base, "one", "(objectClass=site)", ["name", "description", "location"])
        servers = self.servers()
        rows = []
        for message in found:
            name = first(message, "name")
            rows.append({"dn": str(message.dn), "name": name, "description": first(message, "description"),
                         "location": first(message, "location"),
                         "servers": [s for s in servers if s["site"].lower() == name.lower()]})
        return sorted(rows, key=lambda r: r["name"].lower())

    def create_site(self, name):
        from samba import sites
        self._guard(sites.create_site, self.db, ldb.Dn(self.db, self.config), check_name(name))

    def delete_site(self, name):
        from samba import sites
        self._guard(sites.delete_site, self.db, ldb.Dn(self.db, self.config), check_name(name))

    def describe(self, dn, description, location=""):
        found = self._search(dn, "base", "(objectClass=*)", ["description", "location"])
        message = ldb.Message(ldb.Dn(self.db, dn))
        for attribute, value in (("description", description), ("location", location)):
            value = check_value(value)
            if value:
                message[attribute] = ldb.MessageElement(value, ldb.FLAG_MOD_REPLACE, attribute)
            elif found and first(found[0], attribute):
                message[attribute] = ldb.MessageElement([], ldb.FLAG_MOD_DELETE, attribute)
        if len(message):
            self.directory._modify(message)

    # Domain controllers
    def servers(self):
        found = self._search(self.base, "sub", "(objectClass=server)", ["name", "dNSHostName", "serverReference"])
        options = {}
        for message in self._search(self.base, "sub", "(objectClass=nTDSDSA)", ["options"]):
            options[str(message.dn).split(",", 1)[1].lower()] = int(first(message, "options", "0") or 0)
        rows = []
        for message in found:
            dn = str(message.dn)
            site = dn.split(",")[2].split("=", 1)[1]
            rows.append({"dn": dn, "name": first(message, "name"), "host": first(message, "dNSHostName"),
                         "site": site, "global_catalog": bool(options.get(dn.lower(), 0) & NTDSDSA_OPT_IS_GC),
                         "is_dc": dn.lower() in options})
        return sorted(rows, key=lambda r: r["name"].lower())

    def move_server(self, server_dn, site):
        old = ldb.Dn(self.db, server_dn)
        new = ldb.Dn(self.db, f"CN=Servers,CN=placeholder,{self.base}")
        new.set_component(1, "CN", check_name(site))
        new.add_child(ldb.Dn(self.db, "CN=placeholder"))
        new.set_component(0, "CN", old.get_rdn_value())
        self._guard(self.db.rename, old, new)

    # Subnets
    def subnets(self):
        found = self._search(f"CN=Subnets,{self.base}", "one", "(objectClass=subnet)",
                             ["name", "siteObject", "description", "location"])
        rows = [{"dn": str(m.dn), "name": first(m, "name"), "site": rdn(first(m, "siteObject")) if first(m, "siteObject") else "",
                 "description": first(m, "description"), "location": first(m, "location")} for m in found]

        def key(row):
            try:
                network = ipaddress.ip_network(row["name"])
                return (network.version, int(network.network_address), network.prefixlen)
            except ValueError:
                return (9, 0, 0)
        return sorted(rows, key=key)

    def create_subnet(self, subnet, site):
        from samba import subnets
        self._guard(subnets.create_subnet, self.db, ldb.Dn(self.db, self.config), check_subnet(subnet), check_name(site))

    def delete_subnet(self, subnet):
        from samba import subnets
        self._guard(subnets.delete_subnet, self.db, ldb.Dn(self.db, self.config), check_subnet(subnet))

    def set_subnet_site(self, subnet, site):
        from samba import subnets
        self._guard(subnets.set_subnet_site, self.db, ldb.Dn(self.db, self.config), check_subnet(subnet), check_name(site))

    # Site links (IP transport)
    @property
    def links_base(self):
        return f"CN=IP,CN=Inter-Site Transports,{self.base}"

    def site_links(self):
        found = self._search(self.links_base, "one", "(objectClass=siteLink)",
                             ["name", "cost", "replInterval", "siteList", "description", "options"])
        return sorted(({"dn": str(m.dn), "name": first(m, "name"), "cost": int(first(m, "cost", "100") or 100),
                        "interval": int(first(m, "replInterval", "180") or 180),
                        "sites": sorted(rdn(s) for s in all_values(m, "siteList")),
                        "description": first(m, "description")} for m in found), key=lambda r: r["name"].lower())

    def _site_dns(self, names):
        dns = []
        for name in names:
            found = self._search(self.base, "one", f"(&(objectClass=site)(name={ldb.binary_encode(check_name(name))}))", ["name"])
            if not found:
                raise AdminError(_("Unknown site %s") % name)
            dns.append(str(found[0].dn))
        if len(dns) < 2:
            raise AdminError(_("A site link joins at least two sites"))
        return dns

    @staticmethod
    def _numbers(cost, interval):
        try:
            cost, interval = int(cost), int(interval)
        except (TypeError, ValueError) as error:
            raise AdminError(_("Cost and interval are whole numbers")) from error
        if not 1 <= cost <= 32767 or not 15 <= interval <= 10080:
            raise AdminError(_("Cost goes from 1 to 32767, the interval from 15 to 10080 minutes"))
        return str(cost), str(interval)

    def create_site_link(self, name, sites, cost=100, interval=180):
        dn = ldb.Dn(self.db, self.links_base)
        dn.add_child(ldb.Dn(self.db, "CN=placeholder"))
        dn.set_component(0, "CN", check_name(name))
        cost, interval = self._numbers(cost, interval)
        self._guard(self.db.add, {"dn": str(dn), "objectClass": "siteLink", "siteList": self._site_dns(sites),
                                  "cost": cost, "replInterval": interval})

    def update_site_link(self, dn, sites, cost, interval):
        cost, interval = self._numbers(cost, interval)
        message = ldb.Message(ldb.Dn(self.db, dn))
        message["siteList"] = ldb.MessageElement(self._site_dns(sites), ldb.FLAG_MOD_REPLACE, "siteList")
        message["cost"] = ldb.MessageElement(cost, ldb.FLAG_MOD_REPLACE, "cost")
        message["replInterval"] = ldb.MessageElement(interval, ldb.FLAG_MOD_REPLACE, "replInterval")
        self.directory._modify(message)

    def delete_site_link(self, dn):
        self._guard(self.db.delete, ldb.Dn(self.db, dn))
