"""Read-only native agent registry backend. No ADB, Windows, or remote shell."""
from pathlib import Path
import sqlite3,time,json
class NativeRegistry:
    def __init__(self,path,snapshot=False):
        self.path=Path(path)
        self.snapshot=snapshot
    def _read(self):
        if not self.path.is_file(): raise RuntimeError("Native registry unavailable")
        if self.snapshot:
            with self.path.open("rb") as f: raw=f.read(65537)
            if len(raw)>65536: raise RuntimeError("Native snapshot too large")
            doc=json.loads(raw)
            if not 0<=int(time.time())-doc["generated_at"]<=180: raise RuntimeError("Native status snapshot stale")
            return {r["alias"]:r for r in doc["devices"]}
        conn=sqlite3.connect(self.path.resolve().as_uri()+"?mode=ro",uri=True,timeout=3)
        try:
            conn.row_factory=sqlite3.Row
            return {r["alias"]:dict(r) for r in conn.execute("SELECT alias,revoked,last_seen FROM devices")}
        finally:conn.close()
    def status(self,alias):
        row=self._read().get(alias)
        if row is None:return {"device":alias,"transport":"native","connection":"not_enrolled","last_seen":None}
        if row["revoked"]:return {"device":alias,"transport":"native","connection":"revoked","last_seen":None}
        seen=row["last_seen"]
        age=max(0,int(time.time())-seen) if seen is not None else None
        client=getattr(self,"command_client",None)
        live=client.connection(alias) if client is not None else {"state":"not_configured","listening":False}
        return {"device":alias,"transport":"native","connection":"recent_heartbeat" if age is not None and age<=2100 else "heartbeat_stale",
                "last_seen":seen,"heartbeat_age_seconds":age,"heartbeat_interval_seconds":1800,
                "live_command_channel":live["listening"],"command_channel_state":live["state"]}
    def devices(self,aliases):
        return {a:self.status(a)["connection"] for a in aliases}
