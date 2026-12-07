"""BLAZAR typed Termux workload runner. Runs as the Termux user, not root.
Source is bundled with the Agent; requests are data, never Python or shell source.
"""
import base64, contextlib, fcntl, hashlib, json, os, re, signal, stat, subprocess, sys, time
from pathlib import Path

ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}\Z")
JOB = re.compile(r"[a-f0-9]{32}\Z")
DIGEST = re.compile(r"[a-f0-9]{64}\Z")
ACTIVE = {"starting", "running", "cancelling", "finishing", "uncertain"}
FINAL = {"completed", "failed", "cancelled", "abandoned"}
HOME = Path.home().resolve()
MAX_LOG = 8192

class Rejected(Exception):
    pass

def require(test, message):
    if not test:
        raise Rejected(message)

def valid_id(value, pattern):
    require(isinstance(value, str) and pattern.fullmatch(value), "invalid_id")
    return value

def clean_args(value):
    require(isinstance(value, list) and len(value) <= 64, "invalid_argv")
    require(all(isinstance(x, str) and "\0" not in x and len(x.encode()) <= 8192 for x in value), "invalid_argv")
    require(len(json.dumps(value).encode()) <= 24000, "argv_size")
    return value

def local_path(value):
    require(isinstance(value, str) and value and "\0" not in value and len(value) <= 2048, "invalid_path")
    p = Path(value).expanduser()
    if not p.is_absolute():
        p = HOME / p
    return p.resolve(strict=True)

def sha256(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        before = os.fstat(f.fileno())
        require(stat.S_ISREG(before.st_mode), "not_file")
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
        after = os.fstat(f.fileno())
    require((before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns)==(after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns), "file_changed")
    return h.hexdigest()

def verified(profile):
    p = local_path(profile["executable"])
    require(str(p) == profile["executable"], "path_changed")
    require(p.is_file() and sha256(p) == profile["sha256"], "digest_mismatch")
    cwd = local_path(profile["cwd"])
    require(cwd.is_dir() and str(cwd) == profile["cwd"], "cwd_changed")
    if profile["mode"] == "direct":
        require(os.access(p, os.X_OK), "not_executable")
        return [str(p)]
    # Interpreter is fixed, never supplied as remote source; registered script is hashed.
    require(profile["mode"] == "python", "invalid_mode")
    return [sys.executable, str(p)]

def read_json(p):
    try:
        with p.open(encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None

def atomic(p, value):
    tmp = p.with_name(p.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, separators=(",",":"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,p)
    fd = os.open(p.parent, os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)

def proc_identity(pid):
    try:
        v = (Path("/proc")/str(pid)/"stat").read_text()
        fields = v[v.rfind(")")+2:].split()
        if fields[0] == "Z":
            return None
        try:boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        except OSError:boot_id=None
        return {"pid":pid,"start_ticks":fields[19],"boot_id":boot_id}
    except (OSError,ValueError,IndexError):
        return None

def alive(identity):
    return identity is not None and proc_identity(identity["pid"]) == identity

class Manager:
    def __init__(self, namespace):
        valid_id(namespace, re.compile(r"[A-Za-z0-9_-]{43}\Z"))
        self.root=HOME/".blazar-workloads-v1"/namespace
        for d in (self.root,self.root/"profiles",self.root/"jobs"):
            d.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.namespace=namespace

    @contextlib.contextmanager
    def lock(self):
        with (self.root/"lock").open("a+b") as f:
            fcntl.flock(f,fcntl.LOCK_EX)
            yield

    def profile_path(self, ident):
        return self.root/"profiles"/(valid_id(ident,ID)+".json")

    def job_dir(self, ident):
        return self.root/"jobs"/valid_id(ident,JOB)

    def profile(self, ident):
        p=read_json(self.profile_path(ident))
        require(p is not None,"profile_not_found")
        return p

    def job(self, ident):
        return read_json(self.job_dir(ident)/"receipt.json")

    def save_job(self, r):
        atomic(self.job_dir(r["job_id"])/"receipt.json",r)

    def observe(self,r):
        if r is None: return None
        out=dict(r)
        if r["state"] in {"starting","running","cancelling","finishing"}:
            if not alive(r.get("worker")) and not alive(r.get("process")):
                # A crash is not a known exit. Never turn it into success or replay.
                out["state"]="uncertain"
                out["reason"]="worker_or_process_not_observed"
            elif not alive(r.get("worker")) and r.get("process"):
                out["state"]="uncertain"
                out["reason"]="worker_not_observed"
        return out

    def snapshot(self,r):
        if r is None:return None
        r=self.observe(r)
        p=r["profile"]
        return {k:r.get(k) for k in ("job_id","profile_id","state","created_at","started_at","finished_at","worker","process","exit_code","reason","cancel_requested")} | {
            "profile_sha256":hashlib.sha256(json.dumps(p,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest(),
            "executable_sha256":p["sha256"],
            "stdout_path":str(self.job_dir(r["job_id"])/"stdout.log"),
            "stderr_path":str(self.job_dir(r["job_id"])/"stderr.log"),
            "artifacts":r.get("artifacts",[])
        }

    def list_items(self,q):
        # Page by name, never silently truncate the registry.
        category=q["category"]
        require(category in ("profiles","jobs"),"invalid_category")
        root=self.root/category
        names=sorted(p.stem if category=="profiles" else p.name for p in (root.glob("*.json") if category=="profiles" else root.iterdir()) if (p.is_file() if category=="profiles" else p.is_dir()) and (ID.fullmatch(p.stem) if category=="profiles" else JOB.fullmatch(p.name)))
        names=[n for n in names if n>q["after"]]
        page=names[:q["limit"]]
        items=[];consumed=[]
        for n in page:
            value=read_json(self.profile_path(n)) if category=="profiles" else self.snapshot(self.job(n))
            if value is not None:
                # The profile action returns the complete manifest.
                item={k:value[k] for k in ("profile_id","executable","sha256","mode","single_instance")} if category=="profiles" else {k:value[k] for k in ("job_id","profile_id","state","created_at","exit_code")}
                if len(json.dumps(items+[item],ensure_ascii=False).encode())>22000:break
                items.append(item)
            consumed.append(n)
        return {"state":"listed","category":category,"items":items,"next_after":consumed[-1] if consumed and len(names)>len(consumed) else ""}

    def register(self,q):
        ident=valid_id(q["profile_id"],ID)
        require(type(q["replace"]) is bool and type(q["allow_extra_args"]) is bool and type(q["single_instance"]) is bool,"invalid_flags")
        require(isinstance(q["sha256"],str) and DIGEST.fullmatch(q["sha256"]),"invalid_digest")
        require(q["mode"] in ("direct","python"),"invalid_mode")
        require(type(q["timeout_seconds"]) is int and q["timeout_seconds"]>=0,"invalid_timeout")
        p={"profile_id":ident,"executable":str(local_path(q["executable"])),
           "sha256":q["sha256"],"cwd":str(local_path(q["cwd"])),"mode":q["mode"],
           "argv":clean_args(q["argv"]),"allow_extra_args":q["allow_extra_args"],
           "single_instance":q["single_instance"],"timeout_seconds":q["timeout_seconds"],"artifact_paths":q["artifact_paths"]}
        require(isinstance(p["artifact_paths"],list) and len(p["artifact_paths"])<=32 and all(isinstance(x,str) and x and "\0" not in x and len(x)<=2048 for x in p["artifact_paths"]),"invalid_artifacts")
        verified(p)
        with self.lock():
            old=read_json(self.profile_path(ident))
            if old==p: return {"state":"registered","profile":old}
            require(old is None or q["replace"],"profile_conflict")
            atomic(self.profile_path(ident),p)
        return {"state":"registered","profile":p}

    def start(self,q,expected_profile=None):
        jid=valid_id(q["job_id"],JOB)
        pid=valid_id(q["profile_id"],ID)
        extra=clean_args(q["extra_args"])
        with self.lock():
            old=self.job(jid)
            if old is not None:
                require(old["profile_id"]==pid and old["extra_args"]==extra,"job_id_conflict")
                if expected_profile is not None:require(profile_digest(old["profile"])==expected_profile,"service_profile_changed")
                return {"state":"job","job":self.snapshot(old)}
            p=self.profile(pid)
            if expected_profile is not None:require(profile_digest(p)==expected_profile,"service_profile_changed")
            require(not extra or p["allow_extra_args"],"extra_args_not_registered")
            verified(p)
            if p["single_instance"]:
                for f in (self.root/"jobs").glob("*/receipt.json"):
                    other=read_json(f)
                    if other and other["profile_id"]==pid and self.observe(other)["state"] in ACTIVE:
                        raise Rejected("instance_active_or_uncertain")
            d=self.job_dir(jid)
            d.mkdir(mode=0o700,exist_ok=True)
            r={"job_id":jid,"profile_id":pid,"profile":p,"extra_args":extra,
               "state":"starting","created_at":time.time(),"started_at":None,"finished_at":None,
               "worker":None,"process":None,"exit_code":None,"reason":"","cancel_requested":False}
            self.save_job(r)
            source=globals().get("_SOURCE") or Path(__file__).read_text(encoding="utf-8")
            # No shell, no remote code. A distinct session survives short RPC exit.
            try:
                worker=subprocess.Popen([sys.executable,"-c",source,self.namespace,json.dumps({"action":"_worker","job_id":jid})],
                      stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                      start_new_session=True,close_fds=True)
            except OSError:
                r.update(state="failed",finished_at=time.time(),reason="worker_spawn_failed")
                self.save_job(r)
                return {"state":"job","job":self.snapshot(r)}
            r["worker"]=proc_identity(worker.pid)
            self.save_job(r)
            return {"state":"job","job":self.snapshot(r)}

    def status(self,q):
        with self.lock():
            r=self.observe(self.job(q["job_id"]))
            return {"state":"job","job":self.snapshot(r)} if r else {"state":"not_found"}

    def logs(self,q):
        with self.lock():
            r=self.observe(self.job(q["job_id"]))
            if r is None:return {"state":"not_found"}
            d=self.job_dir(q["job_id"])
        streams={}
        for name in ("stdout","stderr"):
            p=d/(name+".log")
            offset=q[name+"_offset"]
            try:
                with p.open("rb") as f:
                    f.seek(0,2);size=f.tell()
                    f.seek(min(offset,size))
                    data=f.read(MAX_LOG)
            except FileNotFoundError:
                size=0;data=b""
            streams[name]={"data":base64.b64encode(data).decode(),"offset":min(offset,size)+len(data),"size":size}
        receipt=self.snapshot(r);receipt["artifacts"]=[]
        return {"state":"logs","job":receipt,**streams}

    def cancel(self,q):
        with self.lock():
            r=self.job(q["job_id"])
            if r is None:return {"state":"not_found"}
            if r["state"] not in FINAL:
                # The worker owns the Popen object. No remote PID or arbitrary kill.
                r["cancel_requested"]=True
                self.save_job(r)
            return {"state":"job","job":self.snapshot(r)}

    def acknowledge(self,q):
        # Explicit owner resolution only. Never erase the evidence or redispatch.
        with self.lock():
            r=self.job(q["job_id"])
            if r is None:return {"state":"not_found"}
            if r["state"]=="abandoned":return {"state":"job","job":self.snapshot(r)}
            require(self.observe(r)["state"]=="uncertain","not_uncertain")
            require(not alive(r.get("worker")) and not alive(r.get("process")),"process_still_observed")
            r.update(state="abandoned",reason="owner_acknowledged_uncertainty",finished_at=time.time())
            self.save_job(r)
            return {"state":"job","job":self.snapshot(r)}

    def artifact_metadata(self,p):
        found=[]
        for item in p.get("artifact_paths",[]):
            target=Path(item).expanduser()
            if not target.is_absolute():target=Path(p["cwd"])/target
            try:
                target=target.resolve(strict=True)
                if target.is_file():found.append({"path":str(target),"size":target.stat().st_size,"sha256":sha256(target)})
                else:found.append({"path":str(target),"error":"not_file"})
            except (OSError,Rejected):
                found.append({"path":str(target),"error":"not_verified"})
        return found

    def worker(self,jid):
        d=self.job_dir(jid)
        child=None
        try:
            with self.lock():
                r=self.job(jid)
                if r is None or r["state"]!="starting":return
                r["worker"]=proc_identity(os.getpid())
                if r["cancel_requested"]:
                    r.update(state="cancelled",finished_at=time.time(),reason="cancel_before_launch")
                    self.save_job(r);return
                self.save_job(r)
            p=r["profile"]
            argv=verified(p)+p["argv"]+r["extra_args"]
            with (d/"stdout.log").open("ab",buffering=0) as out,(d/"stderr.log").open("ab",buffering=0) as err:
                with self.lock():
                    r=self.job(jid)
                    if r["cancel_requested"]:
                        r.update(state="cancelled",finished_at=time.time(),reason="cancel_before_launch")
                        self.save_job(r);return
                    child=subprocess.Popen(argv,cwd=p["cwd"],stdin=subprocess.DEVNULL,stdout=out,stderr=err,
                                           start_new_session=True,close_fds=True)
                    r.update(state="running",process=proc_identity(child.pid),started_at=time.time())
                    self.save_job(r)
                deadline=time.monotonic()+p["timeout_seconds"] if p["timeout_seconds"] else None
                cause=None
                while child.poll() is None:
                    with self.lock():
                        r=self.job(jid)
                        if r["cancel_requested"]:cause="cancel_requested"
                        elif deadline is not None and time.monotonic()>=deadline:cause="timeout"
                        if cause:
                            r.update(state="cancelling",reason=cause)
                            self.save_job(r)
                    if cause:
                        # Only signal the child session created by this worker while
                        # its leader is still the known, unreaped child.
                        try:os.killpg(child.pid,signal.SIGTERM)
                        except ProcessLookupError:pass
                        try:child.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            try:os.killpg(child.pid,signal.SIGKILL)
                            except ProcessLookupError:pass
                            child.wait()
                        break
                    time.sleep(.2)
                code=child.wait()
                with self.lock():
                    r=self.job(jid);r.update(state="finishing",exit_code=code);self.save_job(r)
                artifacts=self.artifact_metadata(p)
                with self.lock():
                    r=self.job(jid)
                    r.update(state="cancelled" if cause=="cancel_requested" else ("failed" if cause or code else "completed"),
                             exit_code=code,finished_at=time.time(),reason=cause or ("" if code==0 else "nonzero_exit"),artifacts=artifacts)
                    self.save_job(r)
        except Exception as e:
            # After possible launch, absence of an exit observation means uncertain.
            with self.lock():
                r=self.job(jid)
                if r and r["state"] not in FINAL:
                    r.update(state="uncertain" if child is not None else "failed",
                             reason=(str(e) if isinstance(e,Rejected) else type(e).__name__),
                             finished_at=None if child is not None else time.time())
                    self.save_job(r)

    def execute(self,q):
        a=q["action"]
        if a=="_service_tick":return Services(self).tick()
        if a.startswith("service_"):return Services(self).control(q)
        if a=="list":return self.list_items(q)
        if a=="register":return self.register(q)
        if a=="profile":return {"state":"registered","profile":self.profile(q["profile_id"])}
        if a=="revoke":
            with self.lock():
                p=self.profile_path(q["profile_id"])
                exists=p.exists()
                if exists:p.unlink()
                return {"state":"revoked","profile_id":q["profile_id"],"existed":exists}
        if a=="start":return self.start(q)
        if a in ("status","result"):return self.status(q)
        if a=="logs":return self.logs(q)
        if a=="cancel":return self.cancel(q)
        if a=="acknowledge":return self.acknowledge(q)
        if a=="_worker":self.worker(q["job_id"]);return None
        raise Rejected("invalid_action")

"""Local supervisor layered on the existing durable workload manager.

Only the Agent's owner-authorized typed API configures services. A local tick
reconciles persisted intent; it never replays an uncertain workload.
"""
import secrets
import urllib.parse
import urllib.request
import urllib.error

SERVICE_STATES={"stopped","starting","running","stopping","maintenance","backoff","held","exited","revoked","reconciling"}
SERVICE_POLICIES={"never","on_failure","always"}

def profile_digest(p):
    return hashlib.sha256(json.dumps(p,sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()

def boot_identity():
    try:return Path("/proc/sys/kernel/random/boot_id").read_text().strip() or None
    except OSError:return None

def service_health_url(url):
    require(isinstance(url,str) and len(url)<=2048 and not any(ord(c)<32 or ord(c)==127 for c in url),"invalid_health_url")
    if not url:return
    try:
        u=urllib.parse.urlsplit(url)
        port=u.port
    except ValueError:raise Rejected("invalid_health_url")
    require(u.scheme=="http" and u.hostname in ("127.0.0.1","::1") and u.username is None and u.password is None and not u.fragment and port is not None and 1<=port<=65535,"health_url_must_be_loopback_http")

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):return None

def check_health(url):
    if not url:return {"state":"unconfigured","checked_at":None,"http_status":None}
    now=time.time()
    try:
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
        with opener.open(urllib.request.Request(url,method="GET"),timeout=1.5) as resp:
            code=resp.status
        return {"state":"healthy" if 200<=code<300 else "unhealthy","checked_at":now,"http_status":code}
    except urllib.error.HTTPError as e:
        return {"state":"unhealthy","checked_at":now,"http_status":e.code}
    except (OSError,ValueError):
        return {"state":"unhealthy","checked_at":now,"http_status":None}

class Services:
    def __init__(self,m):
        self.m=m
        self.root=m.root/"services"
        self.root.mkdir(mode=0o700,exist_ok=True)

    @contextlib.contextmanager
    def lock(self):
        with (self.root/"lock").open("a+b") as f:
            fcntl.flock(f,fcntl.LOCK_EX)
            yield

    def path(self,ident):
        return self.root/(valid_id(ident,ID)+".json")

    def load(self,ident):
        s=read_json(self.path(ident))
        require(s is not None,"service_not_found")
        return s

    def save(self,s):
        atomic(self.path(s["service_id"]),s)

    def job(self,s):
        return self.m.observe(self.m.job(s["job_id"])) if s["job_id"] else None

    def snapshot(self,s):
        r=self.job(s)
        j=self.m.snapshot(r) if r else None
        if j:j["artifacts"]=[]
        current=s["phase"]
        if r and r["state"]=="uncertain":
            state="held"
        elif s["desired"]=="revoked":
            state="stopping" if r and r["state"] in ACTIVE else "revoked"
        elif s["desired"]!="running":
            state="stopping" if r and r["state"] in ACTIVE else s["desired"]
        elif current=="held":state="held"
        elif r and r["state"] in ("starting","running","cancelling","finishing"):
            state=("running" if alive(r.get("process")) else "reconciling") if r["state"]=="running" else ("stopping" if r["state"]=="cancelling" else "starting")
        elif s["next_start_at"] is not None:
            state="backoff" if s["next_start_at"]>time.time() else "starting"
        elif r and r["state"] in FINAL:state="exited"
        else:state=current
        return {"service_id":s["service_id"],"profile_id":s["profile_id"],"profile_sha256":s["profile_sha256"],
                "desired":s["desired"],"state":state,"generation":s["generation"],
                "restart_count":s["restart_count"],"restart_policy":s["restart_policy"],
                "restart_delay_seconds":s["restart_delay_seconds"],"restart_on_boot":s["restart_on_boot"],
                "health_url":s["health_url"],"health":s["health"] if state=="running" else self.reset_health(s),"next_start_at":s["next_start_at"],
                "reason":s["reason"],"job":j,"updated_at":s["updated_at"]}

    def update(self,s,**changes):
        s.update(changes,updated_at=time.time())
        self.save(s)

    def register(self,q):
        ident=valid_id(q["service_id"],ID); pid=valid_id(q["profile_id"],ID)
        require(q["restart_policy"] in SERVICE_POLICIES,"invalid_restart_policy")
        require(type(q["restart_delay_seconds"]) is int and 1<=q["restart_delay_seconds"]<=86400,"invalid_restart_delay")
        require(type(q["restart_on_boot"]) is bool and type(q["replace"]) is bool,"invalid_flags")
        service_health_url(q["health_url"])
        with self.m.lock():
            p=self.m.profile(pid)
            require(p["single_instance"],"service_requires_single_instance_profile")
            verified(p)
            digest=profile_digest(p)
        config={"service_id":ident,"profile_id":pid,"profile_sha256":digest,
                "restart_policy":q["restart_policy"],"restart_delay_seconds":q["restart_delay_seconds"],
                "restart_on_boot":q["restart_on_boot"],"health_url":q["health_url"]}
        old=read_json(self.path(ident))
        if old is not None:
            if all(old[k]==v for k,v in config.items()) and old["desired"]!="revoked":return old
            require(q["replace"],"service_conflict")
            r=self.job(old)
            require(old["desired"]!="running" and not (r and r["state"] in ACTIVE),"service_stop_and_resolve_first")
        # A supervised profile has exactly one owning service in this namespace.
        for f in self.root.glob("*.json"):
            if not ID.fullmatch(f.stem) or f.stem==ident:continue
            other=read_json(f)
            if isinstance(other,dict) and other.get("profile_id")==pid and other.get("desired")!="revoked":
                raise Rejected("profile_already_supervised")
        s=dict(config,desired="stopped",phase="stopped",job_id=None,
               generation=old["generation"] if old else 0,restart_count=old["restart_count"] if old else 0,
               restart_requests=old["restart_requests"] if old else [],force_restart=False,
               launch_pending=False,next_start_at=None,reason="",health={"state":"unconfigured" if not q["health_url"] else "pending","checked_at":None,"http_status":None},
               updated_at=time.time(),boot_id=boot_identity(),last_evaluated_job=None)
        self.save(s)
        return s

    def reset_health(self,s):
        return {"state":"pending" if s["health_url"] else "unconfigured","checked_at":None,"http_status":None}

    def schedule(self,s,delay,reason,**changes):
        # The next generation is allocated before dispatch. The existing job manager
        # writes its own durable marker before spawning the worker.
        self.update(s,phase="backoff" if delay else "starting",next_start_at=time.time()+delay,
                    reason=reason,force_restart=False,launch_pending=False,health=self.reset_health(s),**changes)

    def launch(self,s):
        if not s["launch_pending"]:
            self.update(s,job_id=secrets.token_hex(16),generation=s["generation"]+1,
                        restart_count=s["restart_count"]+(1 if s["generation"] else 0),
                        phase="starting",launch_pending=True,next_start_at=None,
                        reason="",boot_id=boot_identity(),health=self.reset_health(s))
        try:
            self.m.start({"job_id":s["job_id"],"profile_id":s["profile_id"],"extra_args":[]},
                         expected_profile=s["profile_sha256"])
        except Rejected as e:
            # Rejected before dispatch. Explicit owner restart or start after stop
            # is required rather than repeatedly fighting a changed configuration.
            self.update(s,phase="held",launch_pending=False,reason=str(e),next_start_at=None)
            return
        self.update(s,launch_pending=False,phase="starting")

    def retire_previous_boot(self,s,r,current):
        # This is explicitly authorized fresh service startup, not retrying a job.
        # Require positive evidence that saved process identities belong to a prior boot.
        if not current or not s["boot_id"] or current==s["boot_id"]:return False
        with self.m.lock():
            raw=self.m.job(s["job_id"])
            if raw is None:return False
            if raw["state"] in FINAL:return True
            identities=[raw.get(k) for k in ("worker","process") if raw.get(k) is not None]
            if not identities or not all(i.get("boot_id")==s["boot_id"] for i in identities):return False
            raw.update(state="abandoned",reason="service_prior_boot_retired_effects_unknown",finished_at=time.time())
            self.m.save_job(raw)
        return True

    def reconcile(self,s):
        r=self.job(s)
        current=boot_identity()
        if s["desired"]!="running":
            if r and r["state"] in ACTIVE-{"uncertain"} and not r["cancel_requested"]:
                self.m.cancel({"job_id":s["job_id"]})
            return
        # A reboot is different from loss of the agent or a slow health check.
        if current and s["boot_id"] and current!=s["boot_id"]:
            if not s["restart_on_boot"]:
                self.update(s,desired="stopped",phase="stopped",reason="boot_start_not_enabled",next_start_at=None,force_restart=False,launch_pending=False)
                return
            if s["job_id"] is not None and r is None:
                self.update(s,phase="held",reason="prior_boot_dispatch_uncertain",next_start_at=None,launch_pending=False)
                return
            if r and r["state"] not in FINAL and not self.retire_previous_boot(s,r,current):
                self.update(s,phase="held",reason="prior_boot_identity_unconfirmed",next_start_at=None)
                return
            self.schedule(s,0,"authorized_boot_start",boot_id=current,last_evaluated_job=s["job_id"])
            return
        if s["phase"]=="held":return
        if s["launch_pending"]:
            if r:
                self.update(s,launch_pending=False)
            else:
                # The durable generation marker exists but no job receipt: no
                # spawn is possible before the job manager writes that receipt.
                self.launch(s)
                return
        r=self.job(s)
        if r and r["state"]=="uncertain":
            self.update(s,phase="held",reason="job_outcome_uncertain",next_start_at=None)
            return
        if r and r["state"] in ACTIVE:
            if s["force_restart"] and not r["cancel_requested"]:
                self.m.cancel({"job_id":s["job_id"]})
            elif r["state"]=="running" and alive(r.get("process")) and not s["force_restart"]:
                h=check_health(s["health_url"])
                if s["phase"]!="running" or s["reason"] or h!=s["health"]:
                    self.update(s,phase="running",health=h,reason="")
            return
        if s["next_start_at"] is not None:
            if time.time()>=s["next_start_at"]:self.launch(s)
            return
        if r is None:
            self.update(s,phase="held",reason="job_receipt_missing",next_start_at=None)
            return
        if s["last_evaluated_job"]==s["job_id"]:return
        evaluated=s["job_id"]
        if r["state"]=="abandoned":
            self.update(s,phase="held",reason="job_outcome_uncertain",force_restart=False,last_evaluated_job=evaluated)
            return
        if s["force_restart"]:
            self.schedule(s,0,"owner_restart",last_evaluated_job=evaluated)
        elif r["state"]=="failed" and r["exit_code"] is None:
            self.update(s,phase="held",reason="launch_not_confirmed",last_evaluated_job=evaluated)
        elif (r["state"]=="failed" and s["restart_policy"] in ("on_failure","always")) or (r["state"]=="completed" and s["restart_policy"]=="always"):
            self.schedule(s,s["restart_delay_seconds"],"confirmed_exit",last_evaluated_job=evaluated)
        else:
            self.update(s,phase="exited",reason="exit_no_restart",health=self.reset_health(s),last_evaluated_job=evaluated)

    def control(self,q):
        action=q["action"][8:]
        with self.lock():
            if action=="register":
                return {"state":"service","service":self.snapshot(self.register(q))}
            if action=="list":
                names=sorted(f.stem for f in self.root.glob("*.json") if ID.fullmatch(f.stem) and f.stem>q["after"])
                items=[]
                for name in names[:q["limit"]]:
                    s=self.load(name);v=self.snapshot(s)
                    items.append({k:v[k] for k in ("service_id","profile_id","desired","state","generation","restart_count","reason")})
                return {"state":"services","items":items,"next_after":names[len(items)-1] if items and len(names)>len(items) else ""}
            if action=="_tick":raise Rejected("invalid_service_action")
            s=self.load(q["service_id"])
            if action=="status":return {"state":"service","service":self.snapshot(s)}
            require(s["desired"]!="revoked" or action=="revoke","service_revoked")
            r=self.job(s)
            if action in ("stop","maintenance","revoke"):
                desired={"stop":"stopped","maintenance":"maintenance","revoke":"revoked"}[action]
                self.update(s,desired=desired,phase=desired,next_start_at=None,force_restart=False,launch_pending=False,reason="owner_"+action,health=self.reset_health(s))
                if r and r["state"] in ACTIVE-{"uncertain"}:self.m.cancel({"job_id":s["job_id"]})
            elif action in ("start","resume"):
                if s["desired"]!="running":
                    require(not (r and r["state"] in ACTIVE),"previous_job_active_or_uncertain")
                    require(not (r and r["state"]=="abandoned"),"explicit_restart_required")
                    self.schedule(s,0,"owner_"+action,desired="running",boot_id=boot_identity(),last_evaluated_job=s["job_id"])
                    self.reconcile(s)
            elif action=="restart":
                ident=valid_id(q["operation_id"],JOB)
                if ident in s["restart_requests"]:return {"state":"service","service":self.snapshot(s)}
                require(not (r and r["state"]=="uncertain"),"previous_job_uncertain")
                require(not s["force_restart"] and not s["launch_pending"],"restart_already_pending")
                changes=dict(restart_requests=s["restart_requests"]+[ident],desired="running",boot_id=boot_identity(),last_evaluated_job=None)
                if r and r["state"] in ACTIVE:
                    self.update(s,**changes,force_restart=True,phase="starting",next_start_at=None,reason="owner_restart")
                    self.m.cancel({"job_id":s["job_id"]})
                else:
                    self.schedule(s,0,"owner_restart",**changes)
                    self.reconcile(s)
            else:raise Rejected("invalid_service_action")
            return {"state":"service","service":self.snapshot(s)}

    def tick(self):
        # Local foreground Agent invokes this only while owner control is enabled.
        # A fair cursor keeps a slow health probe from starving other services.
        with self.lock():
            paths=sorted(f for f in self.root.glob("*.json") if ID.fullmatch(f.stem))
            active=[]
            for f in paths:
                s=read_json(f)
                if s and s["desired"]=="running":active.append(f.stem)
                elif s:
                    r=self.job(s)
                    if r and r["state"] in ACTIVE-{"uncertain"}:active.append(f.stem)
            cursor=read_json(self.root/".cursor.json")
            if isinstance(cursor,dict):cursor=cursor.get("after","")
            else:cursor=""
            ordered=[x for x in active if x>cursor]+[x for x in active if x<=cursor]
            deadline=time.monotonic()+7
            processed=0;last=cursor
            for ident in ordered:
                if processed and time.monotonic()>=deadline:break
                s=self.load(ident)
                try:self.reconcile(s)
                except (Rejected,OSError,ValueError,KeyError) as e:
                    # No retry of a possibly dispatched generation; receipt remains authoritative.
                    self.update(s,phase="held",reason=str(e)[:200] if isinstance(e,Rejected) else type(e).__name__)
                processed+=1;last=ident
            if last!=cursor:atomic(self.root/".cursor.json",{"after":last})
            watching=0
            for ident in active:
                s=self.load(ident)
                r=self.job(s)
                if s["desired"]=="running" and s["phase"] not in ("held","exited"):watching+=1
                elif r and r["state"] in ACTIVE-{"uncertain"}:watching+=1
            return {"state":"tick","active":watching,"processed":processed}


def main():
    os.umask(0o077)
    m=Manager(sys.argv[1])
    q=json.loads(sys.argv[2])
    try: result=m.execute(q)
    except Rejected as e:result={"state":"rejected","reason":str(e)}
    except (OSError,ValueError,KeyError,TypeError) as e:result={"state":"rejected","reason":type(e).__name__}
    if result is not None:print(json.dumps(result,ensure_ascii=False,separators=(",",":")))

if __name__=="__main__":main()
