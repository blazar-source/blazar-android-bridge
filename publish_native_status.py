"""Publish only non-secret device status, atomically, under the agent UID."""
import json,os,sqlite3,tempfile,time
from contextlib import closing
from pathlib import Path
def publish(db,output):
    db=Path(db); output=Path(output)
    with closing(sqlite3.connect(db.resolve().as_uri()+"?mode=ro",uri=True,timeout=3)) as c:
        rows=c.execute("SELECT alias,revoked,last_seen FROM devices").fetchall()
    data={"generated_at":int(time.time()),"devices":[{"alias":a,"revoked":r,"last_seen":s} for a,r,s in rows]}
    fd,tmp=tempfile.mkstemp(dir=output.parent,prefix=".status-")
    try:
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            json.dump(data,f,separators=(",",":")); f.flush(); os.fsync(f.fileno())
            if os.name!="nt":os.fchmod(f.fileno(),0o640)
        os.replace(tmp,output)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
if __name__=="__main__":
    import sys
    publish(sys.argv[1],sys.argv[2])
