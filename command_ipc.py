"""Local owner-side IPC for typed diagnostics. Public agent routes never enqueue."""
import json,socket,time,struct,secrets,re
from pathlib import Path
from control_contract import DeviceBusy

class RequestRejected(RuntimeError):
    def __init__(self,code):
        super().__init__("Command request rejected")
        self.code=code

def dispatch(store,doc,active_waits=None):
    if not isinstance(doc,dict):raise ValueError("Bad request")
    if doc.get("op")=="submit" and set(doc)=={"op","alias"}:
        return {"job":store.enqueue(doc["alias"])}
    if doc.get("op")=="submit" and set(doc)=={"op","alias","operation","args"}:
        return {"job":store.enqueue(doc["alias"],doc["operation"],doc["args"])}
    if doc.get("op")=="submit" and set(doc)=={"op","alias","operation","args","job"}:
        return {"job":store.enqueue(doc["alias"],doc["operation"],doc["args"],job_id=doc["job"])}
    if doc.get("op")=="status" and set(doc)=={"op","alias","job"}:
        return store.status(doc["alias"],doc["job"])
    # This operation is reachable only over the peer-authenticated local IPC,
    # never from a public agent route or a registered MCP tool.
    if doc.get("op")=="pair_issue" and set(doc)=={"op","alias"}:
        alias=doc["alias"]
        if not isinstance(alias,str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,39}",alias):raise ValueError("Invalid alias")
        return {"code":store.registry.issue(alias)}
    if doc.get("op")=="connection" and set(doc)=={"op","alias"}:
        if active_waits is None:return {"state":"unavailable","listening":None}
        return store.connection(doc["alias"],active_waits)
    raise ValueError("Unsupported IPC request")

def serve_connection(conn,store,owner_uid=None):
    with conn:
        conn.settimeout(3)
        if owner_uid is not None:
            if not hasattr(socket,"SO_PEERCRED"):return
            _,uid,_=struct.unpack("3i",conn.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            if uid!=owner_uid:return
        try:
            with conn.makefile("rb") as f:raw=f.readline(65537)
            if len(raw)>65536 or not raw.endswith(b"\n"):raise ValueError("Bad frame")
            result={"ok":True,"data":dispatch(store,json.loads(raw))}
        except PermissionError:result={"ok":False,"error":"not_authorized"}
        except DeviceBusy:result={"ok":False,"error":"busy"}
        except RuntimeError:result={"ok":False,"error":"unavailable"}
        except (ValueError,TypeError,KeyError,UnicodeError):result={"ok":False,"error":"invalid_request"}
        except OSError:return
        try:conn.sendall(json.dumps(result,separators=(",",":"),ensure_ascii=False).encode()+b"\n")
        except OSError:pass

class CommandClient:
    def __init__(self,path,connector=None):
        self.path=Path(path);self.connector=connector
    def _rpc(self,doc):
        if self.connector is not None:conn=self.connector()
        else:
            conn=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            conn.settimeout(3)
            try:conn.connect(str(self.path))
            except BaseException:conn.close();raise
        with conn:
            conn.settimeout(3)
            conn.sendall(json.dumps(doc,separators=(",",":"),ensure_ascii=False).encode()+b"\n")
            with conn.makefile("rb") as f:raw=f.readline(1048577)
        if len(raw)>1048576 or not raw.endswith(b"\n"):raise RuntimeError("IPC unavailable")
        response=json.loads(raw)
        if response.get("ok") is not True:raise RequestRejected(response.get("error"))
        return response["data"]
    def issue_pairing(self,alias):
        if not isinstance(alias,str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,39}",alias):raise ValueError("Invalid alias")
        try:
            response=self._rpc({"op":"pair_issue","alias":alias})
        except RequestRejected as e:
            if e.code=="not_authorized":raise PermissionError("Enrollment unavailable") from None
            raise
        if set(response)!={"code"} or not isinstance(response["code"],str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",response["code"]):
            raise RuntimeError("Invalid enrollment response")
        return response["code"]
    def connection(self,alias):
        try:return self._rpc({"op":"connection","alias":alias})
        except (OSError,ValueError,RuntimeError,KeyError):return {"state":"unavailable","listening":None}
    def command_status(self,alias,job):
        try:return self._rpc({"op":"status","alias":alias,"job":job})
        except (OSError,ValueError,RuntimeError,KeyError):return {"state":"unknown","result":None,"job_id":job}
    def diagnostics(self,alias):return self.request(alias,"live_diagnostics",{})
    def request(self,alias,operation,args):
        # Allocate the receipt before submission. Never replay a lost submission.
        job=secrets.token_urlsafe(32)
        try:
            confirmed=self._rpc({"op":"submit","alias":alias,"operation":operation,"args":args,"job":job})["job"]
            if confirmed!=job:raise RuntimeError("Receipt mismatch")
        except RequestRejected as e:
            if e.code in ("busy","not_authorized","invalid_request"):
                return {"state":"rejected","result":None,"reason":e.code}
            return {"state":"submission_unconfirmed","result":None,"job_id":job}
        except (OSError,ValueError,RuntimeError,KeyError):return {"state":"submission_unconfirmed","result":None,"job_id":job}
        until=time.monotonic()+25
        failures=0
        while time.monotonic()<until:
            status=self.command_status(alias,job)
            if status["state"]=="unknown":
                failures+=1
                if failures>=3:return {"state":"unknown","result":None,"job_id":job}
                time.sleep(.25);continue
            failures=0
            if status["state"] not in ("queued","delivered"):
                if status["state"]!="completed" or operation=="termux_durable":status["job_id"]=job
                return status
            time.sleep(.25)
        return {"state":"pending","result":None,"job_id":job,"detail":"Deadline not confirmed; inspect the receipt, never resubmit automatically."}
