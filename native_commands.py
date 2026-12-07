"""P7d1 command state machine; local test prototype, not wired to production."""
from __future__ import annotations
import hashlib,json,time,re,threading
from control_contract import args_for,result_for,MAX_RAW,DeviceBusy
from cryptography.hazmat.primitives import serialization
from agent_pairing import Store,opaque,credential,proof,message,unb64

SCHEMA="""
CREATE TABLE IF NOT EXISTS command_nonces(device TEXT PRIMARY KEY,nonce TEXT NOT NULL,expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS native_commands(
 id TEXT PRIMARY KEY,device TEXT NOT NULL,operation TEXT NOT NULL,
 state TEXT NOT NULL,created INTEGER NOT NULL,expires INTEGER NOT NULL,result TEXT
);
CREATE INDEX IF NOT EXISTS native_commands_device ON native_commands(device,state);
CREATE TABLE IF NOT EXISTS native_result_acks(
 id TEXT PRIMARY KEY,digest TEXT NOT NULL,expires INTEGER NOT NULL
);
"""
OP="live_diagnostics"
# Short-lived acknowledgement metadata only: no additional result payloads.
RESULT_ACK_TTL=120
def result_payload(encoded):
    raw=unb64(encoded,4096)
    obj=json.loads(raw.decode("utf-8"))
    if not isinstance(obj,dict) or set(obj)!={"battery_percent","android_release","model","uptime_seconds"}:
        raise ValueError("Invalid diagnostics shape")
    b,u=obj["battery_percent"],obj["uptime_seconds"]
    if type(b) is not int or not -1<=b<=100 or type(u) is not int or not 0<=u<=2**40:
        raise ValueError("Invalid diagnostics number")
    for k in ("android_release","model"):
        v=obj[k]
        if not isinstance(v,str) or not 1<=len(v)<=128 or any(ord(x)<32 for x in v):
            raise ValueError("Invalid diagnostics text")
    return raw,obj

class CommandStore:
    def __init__(self,registry:Store,clock=time.time):
        self.registry=registry
        self.clock=clock
        self._args={}
        self._results={}
        self._lock=threading.RLock()
        with registry.db() as c:c.executescript(SCHEMA)
    def now(self):return int(self.clock())
    def _expire(self,c,now):
        c.execute("UPDATE native_commands SET state='expired' WHERE state='queued' AND expires<=?",(now,))
        c.execute("UPDATE native_commands SET state='unknown' WHERE state='delivered' AND expires<=?",(now,))
        c.execute("DELETE FROM command_nonces WHERE expires<=?",(now,))
        c.execute("DELETE FROM native_result_acks WHERE expires<=?",(now,))
        for key,(_,expiry) in list(self._args.items()):
            if expiry<=now:self._args.pop(key,None)
        for key,(_,expiry) in list(self._results.items()):
            if expiry<=now:self._results.pop(key,None)
        c.execute("DELETE FROM native_commands WHERE state IN ('completed','expired','unknown') AND created<?",(now-86400,))
    def _device(self,c,id):
        row=c.execute("SELECT pub,alias FROM devices WHERE id=? AND revoked=0",(id,)).fetchone()
        if row is None:raise PermissionError("Device unavailable")
        return row
    def enqueue(self,alias,operation=OP,args=None,job_id=None):
        """Internal owner-authorized MCP boundary only; never exposed to agent HTTP."""
        args=args_for(operation,{} if args is None else args)
        if not isinstance(alias,str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,39}",alias):raise ValueError("Invalid alias")
        if job_id is not None:credential(job_id)
        now=self.now()
        with self._lock,self.registry.tx() as c:
            self._expire(c,now)
            row=c.execute("SELECT id FROM devices WHERE alias=? AND revoked=0",(alias,)).fetchone()
            if row is None:raise PermissionError("Device unavailable")
            dev=row["id"]
            if job_id is not None and c.execute("SELECT 1 FROM native_commands WHERE id=?",(job_id,)).fetchone():raise ValueError("Duplicate receipt")
            if c.execute("SELECT 1 FROM native_commands WHERE device=? AND state IN ('queued','delivered')",(dev,)).fetchone():raise DeviceBusy("Device busy")
            if c.execute("SELECT count(*) FROM native_commands").fetchone()[0]>=4096:raise RuntimeError("Queue capacity")
            if operation!=OP and len(self._args)>=24:raise RuntimeError("Payload capacity")
            id=opaque() if job_id is None else job_id
            c.execute("INSERT INTO native_commands VALUES(?,?,?,?,?,?,NULL)",(id,dev,operation,"queued",now,now+45))
            if operation!=OP:self._args[id]=(args,now+45)
            return id
    def challenge(self,device):
        credential(device);now=self.now()
        with self._lock,self.registry.tx() as c:
            self._device(c,device);self._expire(c,now)
            row=c.execute("SELECT nonce FROM command_nonces WHERE device=?",(device,)).fetchone()
            if row:return {"nonce":row["nonce"]}
            nonce=opaque()
            c.execute("INSERT INTO command_nonces VALUES(?,?,?)",(device,nonce,now+60))
            return {"nonce":nonce}
    def authenticate_claim(self,device,nonce,sig):
        credential(device);credential(nonce);now=self.now()
        with self._lock,self.registry.tx() as c:
            row=self._device(c,device)
            proof(serialization.load_der_public_key(row["pub"]),sig,message("command-claim",device,nonce))
            if c.execute("DELETE FROM command_nonces WHERE device=? AND nonce=? AND expires>?",(device,nonce,now)).rowcount!=1:
                raise PermissionError("Challenge used or expired")
    def take_authenticated(self,device):
        """Internal only, after proof verified for this request."""
        now=self.now()
        # Idle long polls use only a read transaction; no periodic DB writes.
        with self.registry.db() as c:
            self._device(c,device)
            pending=c.execute("SELECT 1 FROM native_commands WHERE device=? AND state='queued' AND expires>?",(device,now)).fetchone()
            if pending is None:return None
        with self._lock,self.registry.tx() as c:
            self._device(c,device)
            self._expire(c,self.now())
            job=c.execute("SELECT id,operation,expires FROM native_commands WHERE device=? AND state='queued' ORDER BY created LIMIT 1",(device,)).fetchone()
            if job is None:return None
            out=dict(job)
            if job["operation"]!=OP:
                item=self._args.pop(job["id"],None)
                if item is None:
                    c.execute("UPDATE native_commands SET state='unknown' WHERE id=?",(job["id"],))
                    return None
                out["args"]=item[0]
            c.execute("UPDATE native_commands SET state='delivered' WHERE id=?",(job["id"],))
            return out
    def claim(self,device,nonce,sig):
        self.authenticate_claim(device,nonce,sig)
        return self.take_authenticated(device)
    def complete(self,device,job,encoded,sig):
        credential(device);credential(job)
        now=self.now()
        with self._lock,self.registry.tx() as c:
            self._expire(c,now)
            row=self._device(c,device)
            j=c.execute("SELECT operation,state FROM native_commands WHERE id=? AND device=? AND (state='completed' OR (state='delivered' AND expires>?))",(job,device,now)).fetchone()
            if j is None:raise PermissionError("Command unavailable")
            op=j["operation"]
            raw=unb64(encoded,4096 if op==OP else 1000000)
            if len(raw)>MAX_RAW:raise ValueError("Result size")
            result_digest=hashlib.sha256(raw).hexdigest()
            proof(serialization.load_der_public_key(row["pub"]),sig,message("command-result",device,job,result_digest))
            if j["state"]=="completed":
                # Only acknowledge the exact result already committed for this
                # authenticated device/job. Never execute, mutate or revive it.
                ack=c.execute("SELECT digest FROM native_result_acks WHERE id=? AND expires>?",(job,now)).fetchone()
                if ack is None or ack["digest"]!=result_digest:
                    raise PermissionError("Command unavailable")
                return {"ok":True}
            if op==OP:_,obj=result_payload(encoded)
            else:obj=result_for(op,json.loads(raw.decode("utf8")))
            changed=c.execute("UPDATE native_commands SET state='completed',result=? WHERE id=? AND device=? AND state='delivered' AND expires>?",
                              (json.dumps(obj,ensure_ascii=False) if op==OP else None,job,device,now)).rowcount
            if changed!=1:raise PermissionError("Command unavailable")
            # Atomically commit the original completion and its digest together.
            c.execute("INSERT INTO native_result_acks VALUES(?,?,?)",(job,result_digest,now+RESULT_ACK_TTL))
            if op!=OP:
                # Keep bounded read-only receipts briefly, so a lost status response can be retried without replaying the command.
                while len(self._results)>=24:self._results.pop(next(iter(self._results)))
                self._results[job]=(obj,now+60)
            return {"ok":True}
    def connection(self,alias,active_waits):
        if not isinstance(alias,str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,39}",alias):
            raise ValueError("Invalid alias")
        with self.registry.db() as c:
            row=c.execute("SELECT id,revoked FROM devices WHERE alias=?",(alias,)).fetchone()
        if row is None:return {"state":"not_enrolled","listening":False}
        if row["revoked"]:return {"state":"revoked","listening":False}
        listening=row["id"] in active_waits
        return {"state":"listening" if listening else "no_active_wait","listening":listening}
    def status(self,alias,job):
        """Internal MCP boundary; alias must be authorized by caller."""
        credential(job)
        with self._lock,self.registry.tx() as c:
            self._expire(c,self.now())
            row=c.execute("SELECT n.state,n.result,n.operation FROM native_commands n JOIN devices d ON n.device=d.id WHERE n.id=? AND d.alias=? AND d.revoked=0",(job,alias)).fetchone()
            if row is None:raise PermissionError("Command unavailable")
            if row["operation"]!=OP and row["state"]=="completed":
                item=self._results.get(job)
                return {"state":"completed","result":item[0]} if item else {"state":"result_unavailable","result":None}
            return {"state":row["state"],"result":json.loads(row["result"]) if row["result"] is not None else None}
