"""P7b isolated device pairing and proof-of-possession protocol.

Not exposed by the production gateway. No remote commands, OAuth credentials,
or device data collection. Owner creates pairing codes locally on the server.
"""
from __future__ import annotations
import argparse,base64,hashlib,json,os,re,secrets,sqlite3,time
from pathlib import Path
from contextlib import contextmanager
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.exceptions import InvalidSignature

from public_config import require_origin
ORIGIN=require_origin()
SCHEMA="""
CREATE TABLE IF NOT EXISTS pairs(digest TEXT PRIMARY KEY,alias TEXT NOT NULL,expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS devices(id TEXT PRIMARY KEY,alias TEXT NOT NULL UNIQUE,pub BLOB NOT NULL,revoked INTEGER NOT NULL DEFAULT 0,last_seen INTEGER);
CREATE TABLE IF NOT EXISTS receipts(digest TEXT PRIMARY KEY,device TEXT NOT NULL,expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS challenges(device TEXT PRIMARY KEY,nonce TEXT NOT NULL,expires INTEGER NOT NULL);
"""
def opaque():return secrets.token_urlsafe(32)
def digest(s):return hashlib.sha256(s.encode("ascii")).hexdigest()
def credential(s):
    if not isinstance(s,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",s):raise ValueError("Invalid credential")
    return s
def unb64(s,limit):
    if not isinstance(s,str) or not 1<=len(s)<=limit or not re.fullmatch(r"[A-Za-z0-9_-]+",s):raise ValueError("Invalid encoding")
    raw=base64.b64decode(s+"="*(-len(s)%4),altchars=b"-_",validate=True)
    if base64.urlsafe_b64encode(raw).decode().rstrip("=")!=s:raise ValueError("Noncanonical encoding")
    return raw
def key_for(encoded):
    raw=unb64(encoded,256)
    k=serialization.load_der_public_key(raw)
    if not isinstance(k,ec.EllipticCurvePublicKey) or not isinstance(k.curve,ec.SECP256R1):raise ValueError("P-256 required")
    if k.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)!=raw:raise ValueError("Noncanonical key")
    return k,raw
def message(kind,*parts):
    return ("\n".join(("BLAZAR-AGENT-V1",ORIGIN,kind,*parts))+"\n").encode("ascii")
def proof(k,sig,msg):
    try:k.verify(unb64(sig,160),msg,ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:raise PermissionError("Invalid proof") from None

class Store:
    def __init__(self,path):
        self.path=Path(path)
        if self.path.is_symlink():raise ValueError("Symlink forbidden")
        if not self.path.exists():
            fd=os.open(self.path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
        if not self.path.is_file() or (os.name!="nt" and self.path.stat().st_mode&0o077):raise ValueError("Private DB required")
        with self.db() as c:c.executescript(SCHEMA)
    @contextmanager
    def db(self):
        c=sqlite3.connect(self.path,timeout=5,isolation_level=None)
        c.row_factory=sqlite3.Row
        try:yield c
        finally:c.close()
    @contextmanager
    def tx(self):
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            try:yield c;c.commit()
            except BaseException:c.rollback();raise
    def issue(self,alias):
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,39}",alias):raise ValueError("Invalid alias")
        code=opaque()
        with self.tx() as c:
            now=int(time.time())
            c.execute("DELETE FROM pairs WHERE expires<=?",(now,))
            c.execute("DELETE FROM receipts WHERE expires<=?",(now,))
            if c.execute("SELECT 1 FROM devices WHERE alias=?",(alias,)).fetchone():raise PermissionError("Alias exists; explicit replacement required")
            c.execute("DELETE FROM pairs WHERE alias=?",(alias,))
            if c.execute("SELECT count(*) FROM pairs").fetchone()[0]>=32:raise PermissionError("Pair capacity")
            c.execute("INSERT INTO pairs VALUES(?,?,?)",(digest(code),alias,now+300))
        return code
    def pair(self,code,pub,sig):
        d=digest(credential(code));k,raw=key_for(pub)
        proof(k,sig,message("pair",d,hashlib.sha256(raw).hexdigest()))
        with self.tx() as c:
            row=c.execute("SELECT alias FROM pairs WHERE digest=? AND expires>?",(d,int(time.time()))).fetchone()
            if row is None:raise PermissionError("Pairing unavailable")
            if c.execute("SELECT 1 FROM devices WHERE pub=?",(raw,)).fetchone():raise PermissionError("Key already registered")
            id=opaque()
            c.execute("INSERT INTO devices(id,alias,pub) VALUES(?,?,?)",(id,row["alias"],raw))
            c.execute("DELETE FROM pairs WHERE digest=?",(d,))
            c.execute("DELETE FROM receipts WHERE expires<=?",(int(time.time()),))
            c.execute("INSERT INTO receipts VALUES(?,?,?)",(d,id,int(time.time())+300))
        return {"device_id":id,"alias":row["alias"]}
    def recover(self,code,pub,sig):
        d=digest(credential(code));k,raw=key_for(pub)
        proof(k,sig,message("recover",d,hashlib.sha256(raw).hexdigest()))
        with self.db() as c:
            row=c.execute("SELECT devices.id,devices.alias FROM receipts JOIN devices ON devices.id=receipts.device WHERE receipts.digest=? AND receipts.expires>? AND devices.pub=? AND devices.revoked=0",(d,int(time.time()),raw)).fetchone()
        if row is None:raise PermissionError("Recovery unavailable")
        return {"device_id":row["id"],"alias":row["alias"]}
    def challenge(self,id):
        credential(id)
        with self.tx() as c:
            if not c.execute("SELECT 1 FROM devices WHERE id=? AND revoked=0",(id,)).fetchone():raise PermissionError("Device unavailable")
            now=int(time.time())
            old=c.execute("SELECT nonce FROM challenges WHERE device=? AND expires>?",(id,now)).fetchone()
            if old:return {"nonce":old["nonce"]}
            nonce=opaque()
            c.execute("INSERT OR REPLACE INTO challenges VALUES(?,?,?)",(id,nonce,now+60))
        return {"nonce":nonce}
    def heartbeat(self,id,nonce,sig):
        credential(id);credential(nonce)
        with self.db() as c:
            row=c.execute("SELECT pub FROM devices WHERE id=? AND revoked=0",(id,)).fetchone()
        if not row:raise PermissionError("Device unavailable")
        k=serialization.load_der_public_key(row["pub"])
        proof(k,sig,message("heartbeat",id,nonce))
        with self.tx() as c:
            now=int(time.time())
            row=c.execute("SELECT 1 FROM devices WHERE id=? AND revoked=0",(id,)).fetchone()
            if not row:raise PermissionError("Device unavailable")
            changed=c.execute("DELETE FROM challenges WHERE device=? AND nonce=? AND expires>?",(id,nonce,now)).rowcount
            if changed!=1:raise PermissionError("Challenge used or expired")
            c.execute("UPDATE devices SET last_seen=? WHERE id=?",(now,id))
        return {"ok":True,"server_time":now}
    def revoke(self,alias):
        with self.tx() as c:
            changed=c.execute("UPDATE devices SET revoked=1 WHERE alias=?",(alias,)).rowcount
            c.execute("DELETE FROM challenges WHERE device IN (SELECT id FROM devices WHERE alias=?)",(alias,))
            c.execute("DELETE FROM receipts WHERE device IN (SELECT id FROM devices WHERE alias=?)",(alias,))
        return bool(changed)
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--db",type=Path,required=True)
    p.add_argument("action",choices=["issue","revoke"])
    p.add_argument("alias")
    a=p.parse_args();s=Store(a.db)
    if a.action=="issue":print(s.issue(a.alias))
    else:print("REVOKED" if s.revoke(a.alias) else "NOT_FOUND")
if __name__=="__main__":main()
