"""Opt-in owner-managed Android aliases in the existing owner OAuth database.

No device keys, passwords, codes or job results are stored here. Static aliases
remain controlled by their original configuration. A pause only denies new
gateway requests; it is not key revocation or a local process stop.
"""
import re

ALIAS = re.compile(r"[a-z][a-z0-9-]{0,39}")
RESERVED = frozenset(("windows", "am02", "owner"))
MAX_ADDITIONAL = 32

def valid_alias(alias):
    return isinstance(alias, str) and ALIAS.fullmatch(alias) is not None

class ManagedAccess:
    def __init__(self, store):
        self.store = store
        with store.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS owner_device_access_v1 (
                alias TEXT PRIMARY KEY, approved INTEGER NOT NULL CHECK(approved IN (0,1)),
                enabled INTEGER NOT NULL CHECK(enabled IN (0,1)))""")

    def _rows(self, db):
        rows = {}
        for alias, approved, enabled in db.execute(
                "SELECT alias,approved,enabled FROM owner_device_access_v1"):
            if not valid_alias(alias) or approved not in (0,1) or enabled not in (0,1):
                raise ValueError("Invalid managed access record")
            rows[alias] = (bool(approved), bool(enabled))
        return rows

    def known(self, configured):
        with self.store.connection() as db:
            rows = self._rows(db)
        return list(dict.fromkeys([*configured, *sorted(a for a,r in rows.items() if r[0])]))

    def effective(self, configured):
        with self.store.connection() as db:
            rows = self._rows(db)
        known = list(dict.fromkeys([*configured, *sorted(a for a,r in rows.items() if r[0])]))
        return [a for a in known if rows.get(a,(False,True))[1]]

    def check_new(self, configured, alias):
        if not valid_alias(alias) or alias in RESERVED or alias in self.known(configured):
            raise PermissionError("Choose a new Android alias")
        with self.store.connection() as db:
            if sum(r[0] for r in self._rows(db).values()) >= MAX_ADDITIONAL:
                raise PermissionError("Managed alias capacity reached")

    def approve_new(self, configured, alias):
        # Called only after a successful original pair_issue operation and
        # before the one-time code is revealed to the owner.
        if not valid_alias(alias) or alias in RESERVED or alias in configured:
            raise PermissionError("Choose a new Android alias")
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = self._rows(db)
            if alias in rows and rows[alias][0]:
                raise PermissionError("Alias already approved")
            if sum(r[0] for r in rows.values()) >= MAX_ADDITIONAL:
                raise PermissionError("Managed alias capacity reached")
            db.execute("INSERT OR REPLACE INTO owner_device_access_v1 VALUES (?,1,1)",(alias,))
            db.commit()

    def set_enabled(self, configured, alias, enabled):
        if not valid_alias(alias) or type(enabled) is not bool:
            raise ValueError("Invalid access decision")
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = self._rows(db)
            approved = rows.get(alias,(False,True))[0]
            if alias not in configured and not approved:
                raise PermissionError("Unknown alias")
            # A static alias is never converted into a dynamic approval.
            db.execute("INSERT OR REPLACE INTO owner_device_access_v1 VALUES (?,?,?)",
                       (alias,int(approved),int(enabled)))
            db.commit()
