"""P7d2-d7 typed operation contract, shared by queue and MCP."""
import base64,json,re,math

class DeviceBusy(RuntimeError):
    """A command was rejected before enqueue because the device has an active job."""

OPS={
 "screenshot":{}, "ui_tree":{}, "apps":{}, "launch":{"package"},
 "tap":{"x","y"}, "swipe":{"x1","y1","x2","y2","duration_ms"},
 "gesture":{"strokes","duration_ms"}, "type":{"text"}, "key":{"key"},
 "files_list":{"path"}, "file_read":{"path","offset","length"},
 "file_write":{"path","offset","data"}, "terminal":{"argv"},
 "file_manage":{"action","path","destination","recursive","overwrite"},
 "device_info":{}, "admin":{"action","package"}, "termux":{"argv","cwd","timeout_seconds"},
 "install_apk":{"path","sha256"}, "install_status":{"receipt"},
 "uninstall_app":{"package"}, "uninstall_status":{"receipt"},
 "service":{"action","service_id","profile_id","restart_policy","restart_delay_seconds","restart_on_boot","health_url","replace","operation_id","after","limit"},
 "workload":{"action","profile_id","job_id","executable","sha256","cwd","mode","argv","extra_args","allow_extra_args","single_instance","timeout_seconds","replace","artifact_paths","stdout_offset","stderr_offset","category","after","limit"},
 "termux_durable":{"argv","cwd","timeout_seconds"}, "termux_receipt":{"receipt"},
 "termux_file_transfer":{"action","transfer_id","direction","agent_path","termux_path","sha256","agent_parts","executable","overwrite"}
}
MAX_CHUNK=24576
MAX_BODY=1048576
MAX_RAW=750000
def b64decode(v,maxbytes):
    if not isinstance(v,str) or len(v)>((maxbytes+2)//3)*4:raise ValueError("Size")
    b=base64.b64decode(v,validate=True)
    if len(b)>maxbytes:raise ValueError("Size")
    return b
def integer(v,lo,hi):
    if type(v) is not int or not lo<=v<=hi:raise ValueError("Integer range")
def coord(v):
    if type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=1:raise ValueError("Normalized coordinate")
def path(v):
    if not isinstance(v,str) or len(v)>512 or "\\" in v or "\x00" in v or v.startswith("/") or any(p in (".","..","") for p in v.split("/")) and v!="":raise ValueError("Relative workspace path required")
def transfer_path(v,empty=False):
    path(v)
    if (not empty and not v) or any(ord(c)<32 or ord(c)==127 for c in v):raise ValueError("Transfer path")
def termux_relative(v):
    if not isinstance(v,str):raise ValueError("Termux path")
    for prefix in ("~/","/data/data/com.termux/files/home/","/data/user/0/com.termux/files/home/"):
        if v.startswith(prefix):
            v=v[len(prefix):];break
    transfer_path(v)
    return v
def transfer_args(args):
    if not isinstance(args["transfer_id"],str) or not re.fullmatch(r"[a-f0-9]{32}",args["transfer_id"]):raise ValueError("Transfer ID")
    if args["action"] not in ("start","status","resume","pause"):raise ValueError("Transfer action")
    if not isinstance(args["agent_parts"],list) or any(type(args[k]) is not bool for k in ("executable","overwrite")):raise ValueError("Transfer flags")
    if any(not isinstance(args[k],str) for k in ("direction","agent_path","termux_path","sha256")):raise ValueError("Transfer arguments")
    if args["action"]!="start":
        if any(args[k] for k in ("direction","agent_path","termux_path","sha256","agent_parts","executable","overwrite")):raise ValueError("Unexpected transfer parameters")
        return
    if args["direction"] not in ("to_termux","from_termux"):raise ValueError("Transfer direction")
    if args["sha256"] and not re.fullmatch(r"[a-f0-9]{64}",args["sha256"]):raise ValueError("SHA-256")
    termux_relative(args["termux_path"])
    parts=args["agent_parts"]
    if len(parts)>256 or (parts and (args["direction"]!="to_termux" or args["agent_path"])):raise ValueError("Choose source file or ordered parts")
    for p in parts or [args["agent_path"]]:
        transfer_path(p)
        if p in ("storage","shared") or p.startswith("shared/"):raise ValueError("Local file required")
    if len(set(parts))!=len(parts):raise ValueError("Duplicate parts")
    if args["direction"]=="from_termux" and args["executable"]:raise ValueError("Executable applies to Termux destination")
WORKLOAD_ID=re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}")
WORKLOAD_JOB=re.compile(r"[a-f0-9]{32}")
WORKLOAD_DIGEST=re.compile(r"[a-f0-9]{64}")
WORKLOAD_STATES={"starting","running","cancelling","finishing","uncertain","completed","failed","cancelled","abandoned"}
def workload_id(v,pattern):
    if not isinstance(v,str) or not pattern.fullmatch(v):raise ValueError("Workload identifier")
def workload_text(v,maxlen=2048,empty=False):
    if not isinstance(v,str) or (not empty and not v) or "\\x00" in v or len(v)>maxlen:raise ValueError("Workload text")
def workload_argv(v):
    if not isinstance(v,list) or len(v)>64:raise ValueError("Workload argv")
    for x in v:workload_text(x,8192,True)
def workload_profile(p):
    if not isinstance(p,dict) or set(p)!={"profile_id","executable","sha256","cwd","mode","argv","allow_extra_args","single_instance","timeout_seconds","artifact_paths"}:raise ValueError("Profile")
    workload_id(p["profile_id"],WORKLOAD_ID)
    workload_id(p["sha256"],WORKLOAD_DIGEST)
    for k in ("executable","cwd"):workload_text(p[k])
    if p["mode"] not in ("direct","python"):raise ValueError("Profile mode")
    workload_argv(p["argv"])
    if any(type(p[k]) is not bool for k in ("allow_extra_args","single_instance")):raise ValueError("Profile flag")
    integer(p["timeout_seconds"],0,2**31-1)
    if not isinstance(p["artifact_paths"],list) or len(p["artifact_paths"])>32:raise ValueError("Artifact paths")
    for x in p["artifact_paths"]:workload_text(x)
    if len(json.dumps(p["artifact_paths"],ensure_ascii=False).encode())>6000:raise ValueError("Artifact path payload")
def workload_args(a):
    action=a["action"]
    allowed={
        "register":{"profile_id","executable","sha256","cwd","mode","argv","allow_extra_args","single_instance","timeout_seconds","replace","artifact_paths"},
        "profile":{"profile_id"},"revoke":{"profile_id"},"list":{"category","after","limit"},
        "start":{"profile_id","job_id","extra_args"},"status":{"job_id"},"result":{"job_id"},"logs":{"job_id","stdout_offset","stderr_offset"},"cancel":{"job_id"},"acknowledge":{"job_id"}
    }
    if action not in allowed:raise ValueError("Workload action")
    defaults={"profile_id":"","job_id":"","executable":"","sha256":"","cwd":"","mode":"","argv":[],"extra_args":[],"allow_extra_args":False,"single_instance":False,"timeout_seconds":0,"replace":False,"artifact_paths":[],"stdout_offset":0,"stderr_offset":0,"category":"","after":"","limit":10}
    for k,v in defaults.items():
        if k not in allowed[action] and (type(a[k]) is not type(v) or a[k]!=v):raise ValueError("Unexpected workload field")
    if "profile_id" in allowed[action]:workload_id(a["profile_id"],WORKLOAD_ID)
    if "job_id" in allowed[action]:workload_id(a["job_id"],WORKLOAD_JOB)
    if action=="register":
        workload_profile({k:a[k] for k in allowed[action]-{"replace"}})
        if type(a["replace"]) is not bool:raise ValueError("Replace flag")
    if action=="start":workload_argv(a["extra_args"])
    if action=="logs":
        for k in ("stdout_offset","stderr_offset"):integer(a[k],0,2**53-1)
    if action=="list":
        if a["category"] not in ("profiles","jobs"):raise ValueError("Category")
        if a["after"]:workload_id(a["after"],WORKLOAD_ID if a["category"]=="profiles" else WORKLOAD_JOB)
        elif a["after"]!="":raise ValueError("Cursor")
        integer(a["limit"],1,50)
    if len(json.dumps(a,ensure_ascii=False).encode())>20000:raise ValueError("Workload request payload")
def workload_timestamp(x):
    if type(x) not in (int,float) or not math.isfinite(x) or x<0:raise ValueError("Timestamp")
def workload_process(x):
    if x is None:return
    if not isinstance(x,dict) or set(x)!={"pid","start_ticks","boot_id"}:raise ValueError("Process identity")
    integer(x["pid"],1,2**31-1)
    if not isinstance(x["start_ticks"],str) or not x["start_ticks"].isdigit():raise ValueError("Process ticks")
    if x["boot_id"] is not None:workload_text(x["boot_id"],64)
def workload_job(j):
    keys={"job_id","profile_id","state","created_at","started_at","finished_at","worker","process","exit_code","reason","cancel_requested","profile_sha256","executable_sha256","stdout_path","stderr_path","artifacts"}
    if not isinstance(j,dict) or set(j)!=keys:raise ValueError("Job receipt")
    workload_id(j["job_id"],WORKLOAD_JOB);workload_id(j["profile_id"],WORKLOAD_ID)
    for k in ("profile_sha256","executable_sha256"):workload_id(j[k],WORKLOAD_DIGEST)
    if j["state"] not in WORKLOAD_STATES:raise ValueError("Job state")
    workload_timestamp(j["created_at"])
    for k in ("started_at","finished_at"):
        if j[k] is not None:workload_timestamp(j[k])
    for k in ("worker","process"):workload_process(j[k])
    if j["exit_code"] is not None:integer(j["exit_code"],-255,255)
    if j["state"]=="completed" and (j["exit_code"]!=0 or j["finished_at"] is None):raise ValueError("Unconfirmed success")
    if j["state"] in ("failed","cancelled","abandoned") and j["finished_at"] is None:raise ValueError("Unconfirmed terminal state")
    workload_text(j["reason"],256,True)
    if type(j["cancel_requested"]) is not bool:raise ValueError("Cancel flag")
    for k in ("stdout_path","stderr_path"):workload_text(j[k],4096)
    if not isinstance(j["artifacts"],list) or len(j["artifacts"])>32:raise ValueError("Artifacts")
    for item in j["artifacts"]:
        if not isinstance(item,dict) or set(item) not in ({"path","size","sha256"},{"path","error"}):raise ValueError("Artifact metadata")
        workload_text(item["path"],4096)
        if "sha256" in item:workload_id(item["sha256"],WORKLOAD_DIGEST);integer(item["size"],0,2**53-1)
        elif item["error"] not in ("not_file","not_verified"):raise ValueError("Artifact error")
def workload_result(obj):
    s=obj.get("state")
    if s=="registered":
        if set(obj)!={"state","profile"}:raise ValueError("Registered result")
        workload_profile(obj["profile"])
    elif s=="revoked":
        if set(obj)!={"state","profile_id","existed"} or type(obj["existed"]) is not bool:raise ValueError("Revocation")
        workload_id(obj["profile_id"],WORKLOAD_ID)
    elif s=="rejected":
        if set(obj)!={"state","reason"}:raise ValueError("Rejected result")
        workload_text(obj["reason"],256)
    elif s=="not_found":
        if set(obj)!={"state"}:raise ValueError("Missing result")
    elif s in ("job","logs"):
        if set(obj)!=({"state","job","stdout","stderr"} if s=="logs" else {"state","job"}):raise ValueError("Job result")
        workload_job(obj["job"])
        if s=="logs":
            for k in ("stdout","stderr"):
                v=obj[k]
                if not isinstance(v,dict) or set(v)!={"data","offset","size"}:raise ValueError("Log shape")
                raw=b64decode(v["data"],8192);integer(v["size"],0,2**53-1);integer(v["offset"],0,v["size"])
                if len(raw)>v["offset"]:raise ValueError("Log offset")
    elif s=="listed":
        if set(obj)!={"state","category","items","next_after"} or obj["category"] not in ("profiles","jobs") or not isinstance(obj["items"],list) or len(obj["items"])>50:raise ValueError("List result")
        p=obj["category"]=="profiles"
        if obj["next_after"]:workload_id(obj["next_after"],WORKLOAD_ID if p else WORKLOAD_JOB)
        elif obj["next_after"]!="":raise ValueError("Cursor")
        for item in obj["items"]:
            if not isinstance(item,dict) or set(item)!=({"profile_id","executable","sha256","mode","single_instance"} if p else {"job_id","profile_id","state","created_at","exit_code"}):raise ValueError("List entry")
            workload_id(item["profile_id"],WORKLOAD_ID)
            if p:
                workload_text(item["executable"]);workload_id(item["sha256"],WORKLOAD_DIGEST)
                if item["mode"] not in ("direct","python") or type(item["single_instance"]) is not bool:raise ValueError("Profile summary")
            else:
                workload_id(item["job_id"],WORKLOAD_JOB);workload_timestamp(item["created_at"])
                if item["state"] not in WORKLOAD_STATES:raise ValueError("Job summary")
                if item["exit_code"] is not None:integer(item["exit_code"],-255,255)
    else:raise ValueError("Workload result state")
SERVICE_STATES={"stopped","starting","running","stopping","maintenance","backoff","held","exited","revoked","reconciling"}
SERVICE_POLICIES={"never","on_failure","always"}
SERVICE_DESIRED={"stopped","running","maintenance","revoked"}
def service_health_url(v):
    from urllib.parse import urlsplit
    workload_text(v,2048,True)
    if not v:return
    if any(ord(c)<32 or ord(c)==127 for c in v):raise ValueError("Health URL")
    u=urlsplit(v)
    if u.scheme!="http" or u.hostname not in ("127.0.0.1","::1") or u.username is not None or u.password is not None or u.fragment or u.port is None or not 1<=u.port<=65535:raise ValueError("Loopback HTTP health URL required")
def service_args(a):
    action=a["action"]
    allowed={"register":{"service_id","profile_id","restart_policy","restart_delay_seconds","restart_on_boot","health_url","replace"},
             "status":{"service_id"},"start":{"service_id"},"stop":{"service_id"},"maintenance":{"service_id"},
             "resume":{"service_id"},"restart":{"service_id","operation_id"},"revoke":{"service_id"},"list":{"after","limit"}}
    if action not in allowed:raise ValueError("Service action")
    defaults=dict(service_id="",profile_id="",restart_policy="on_failure",restart_delay_seconds=10,restart_on_boot=False,health_url="",replace=False,operation_id="",after="",limit=10)
    for k,v in defaults.items():
        if k not in allowed[action] and (type(a[k]) is not type(v) or a[k]!=v):raise ValueError("Unexpected service field")
    if action!="list":workload_id(a["service_id"],WORKLOAD_ID)
    if action=="register":
        workload_id(a["profile_id"],WORKLOAD_ID)
        if a["restart_policy"] not in SERVICE_POLICIES:raise ValueError("Restart policy")
        integer(a["restart_delay_seconds"],1,86400)
        if type(a["restart_on_boot"]) is not bool or type(a["replace"]) is not bool:raise ValueError("Service flag")
        service_health_url(a["health_url"])
    if action=="restart":workload_id(a["operation_id"],WORKLOAD_JOB)
    if action=="list":
        if a["after"]:workload_id(a["after"],WORKLOAD_ID)
        elif a["after"]!="":raise ValueError("Cursor")
        integer(a["limit"],1,50)
def service_summary(v):
    workload_id(v["service_id"],WORKLOAD_ID);workload_id(v["profile_id"],WORKLOAD_ID)
    if v["desired"] not in SERVICE_DESIRED or v["state"] not in SERVICE_STATES:raise ValueError("Service state")
    integer(v["generation"],0,2**53-1);integer(v["restart_count"],0,max(0,v["generation"]-1))
    workload_text(v["reason"],256,True)
def service_result(obj):
    s=obj.get("state")
    if s=="rejected":
        if set(obj)!={"state","reason"}:raise ValueError("Service rejection")
        workload_text(obj["reason"],256)
    elif s=="services":
        if set(obj)!={"state","items","next_after"} or not isinstance(obj["items"],list) or len(obj["items"])>50:raise ValueError("Service list")
        if obj["next_after"]:workload_id(obj["next_after"],WORKLOAD_ID)
        elif obj["next_after"]!="":raise ValueError("Service cursor")
        for v in obj["items"]:
            if not isinstance(v,dict) or set(v)!={"service_id","profile_id","desired","state","generation","restart_count","reason"}:raise ValueError("Service summary")
            service_summary(v)
    elif s=="service":
        if set(obj)!={"state","service"}:raise ValueError("Service response")
        v=obj["service"]
        if not isinstance(v,dict) or set(v)!={"service_id","profile_id","profile_sha256","desired","state","generation","restart_count","restart_policy","restart_delay_seconds","restart_on_boot","health_url","health","next_start_at","reason","job","updated_at"}:raise ValueError("Service receipt")
        service_summary(v);workload_id(v["profile_sha256"],WORKLOAD_DIGEST)
        if v["restart_policy"] not in SERVICE_POLICIES or type(v["restart_on_boot"]) is not bool:raise ValueError("Service policy")
        integer(v["restart_delay_seconds"],1,86400);service_health_url(v["health_url"])
        h=v["health"]
        if not isinstance(h,dict) or set(h)!={"state","checked_at","http_status"} or h["state"] not in ("unconfigured","pending","healthy","unhealthy"):raise ValueError("Service health")
        if h["checked_at"] is not None:workload_timestamp(h["checked_at"])
        if h["http_status"] is not None:integer(h["http_status"],100,599)
        if h["state"]=="healthy" and (h["checked_at"] is None or h["http_status"] is None or not 200<=h["http_status"]<300):raise ValueError("Unconfirmed health")
        if h["state"] in ("healthy","unhealthy") and h["checked_at"] is None:raise ValueError("Missing health observation")
        if v["next_start_at"] is not None:workload_timestamp(v["next_start_at"])
        workload_timestamp(v["updated_at"])
        if v["job"] is not None:
            workload_job(v["job"])
            if v["job"]["profile_id"]!=v["profile_id"] or v["job"]["profile_sha256"]!=v["profile_sha256"]:raise ValueError("Service job profile mismatch")
        if v["state"]=="running" and (v["job"] is None or v["job"]["state"]!="running"):raise ValueError("Unconfirmed running")
    else:raise ValueError("Service response state")
def args_for(op,args):
    if not isinstance(args,dict):raise ValueError("Arguments")
    if op=="live_diagnostics":
        if args:raise ValueError("Arguments")
        return args
    if op not in OPS or set(args)!=set(OPS[op]):raise ValueError("Operation or fields")
    if op=="tap":
        for k in ("x","y"):coord(args[k])
    if op=="swipe":
        for k in ("x1","y1","x2","y2"):coord(args[k])
    if op in ("swipe","gesture"):integer(args["duration_ms"],50,4000)
    if op=="gesture":
        strokes=args["strokes"]
        if not isinstance(strokes,list) or not 1<=len(strokes)<=5:raise ValueError("Strokes")
        for stroke in strokes:
            if not isinstance(stroke,list) or not 1<=len(stroke)<=32:raise ValueError("Points")
            for point in stroke:
                if not isinstance(point,list) or len(point)!=2:raise ValueError("Point")
                coord(point[0]);coord(point[1])
    if op=="key" and args["key"] not in ("back","home","recents","notifications"):raise ValueError("Key")
    if op=="type" and (not isinstance(args["text"],str) or len(args["text"].encode("utf8"))>8192):raise ValueError("Text")
    if op=="admin":
        action,pkg=args["action"],args["package"]
        if not isinstance(action,str) or not isinstance(pkg,str):raise ValueError("Admin arguments")
        if action in ("app_info","app_profile","app_resources","app_stop","app_enable","app_disable"):
            if len(pkg)>200 or not re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+",pkg):raise ValueError("Package")
            if action in ("app_stop","app_enable","app_disable") and (pkg in ("com.blazar.android.agent","moe.shizuku.privileged.api","com.termux","com.topjohnwu.magisk") or pkg.startswith("com.termux.")):raise ValueError("Protected package")
        elif action not in ("identity","memory","display","density","packages","user_packages","device_resources") or pkg:raise ValueError("Admin action")
    if op=="launch" and (not isinstance(args["package"],str) or not re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+",args["package"]) or len(args["package"])>200):raise ValueError("Package")
    if op.startswith("file"):
        path(args["path"])
        if op not in ("files_list","file_manage") and not args["path"]:raise ValueError("File required")
    if op in ("file_read","file_write"):integer(args["offset"],0,64*1024*1024)
    if op=="file_read":integer(args["length"],1,MAX_CHUNK)
    if op=="file_write":
        if args["offset"]+len(b64decode(args["data"],MAX_CHUNK))>64*1024*1024:raise ValueError("File size")
    if op=="file_manage":
        action=args["action"]
        if action not in ("stat","mkdir","copy","move","delete"):raise ValueError("File action")
        path(args["destination"])
        if action in ("copy","move"):
            if not args["destination"] or args["destination"]==args["path"]:raise ValueError("Destination")
        elif args["destination"]:raise ValueError("Unexpected destination")
        if any(type(args[k]) is not bool for k in ("recursive","overwrite")):raise ValueError("Flag")
        if action!="stat" and args["path"] in ("","storage","shared"):raise ValueError("Cannot change storage root")
        if args["destination"] in ("storage","shared"):raise ValueError("Cannot replace storage root")
    if op=="install_apk":
        path(args["path"])
        if not args["path"].lower().endswith(".apk") or not isinstance(args["sha256"],str) or not re.fullmatch(r"[0-9a-f]{64}",args["sha256"]):raise ValueError("APK or digest")
    if op=="uninstall_app":
        pkg=args["package"]
        if not isinstance(pkg,str) or len(pkg)>200 or not re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+",pkg):raise ValueError("Package")
        if pkg in ("com.blazar.android.agent","moe.shizuku.privileged.api","com.termux","com.topjohnwu.magisk","com.blazar.android.ime") or pkg.startswith("com.termux."):raise ValueError("Protected package")
    if op in ("install_status","uninstall_status"):
        if not isinstance(args["receipt"],str) or not re.fullmatch(r"[a-f0-9]{32}",args["receipt"]):raise ValueError("Receipt")
    if op=="service":service_args(args)
    if op=="workload":workload_args(args)
    if op=="termux_receipt":
        if not isinstance(args["receipt"],str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",args["receipt"]):raise ValueError("Termux receipt")
    if op=="termux_file_transfer":transfer_args(args)
    if op in ("termux","termux_durable"):
        argv=args["argv"]
        if not isinstance(argv,list) or not 1<=len(argv)<=32 or any(not isinstance(x,str) or "\x00" in x or len(x.encode("utf8"))>8192 for x in argv):raise ValueError("Termux argv")
        if not re.fullmatch(r"[A-Za-z0-9_+.-]{1,128}",argv[0]) or argv[0] in (".",".."):raise ValueError("Termux executable name")
        cwd=args["cwd"]
        if not isinstance(cwd,str) or len(cwd)>512 or "\x00" in cwd or not (cwd=="~" or cwd.startswith("~/") or cwd.startswith("/")):raise ValueError("Termux cwd")
        integer(args["timeout_seconds"],1,15)
    if op=="terminal":
        argv=args["argv"]
        if not isinstance(argv,list) or not 1<=len(argv)<=16 or any(not isinstance(x,str) or len(x)>512 or "\x00" in x for x in argv):raise ValueError("argv")
        if argv[0] not in ("pwd","ls","cat","echo","date","uname","id","df","wc","sha256sum"):raise ValueError("Unsupported workspace utility")
        if argv[0] in ("ls","cat","wc","sha256sum"):
            if len(argv)>2 or (argv[0]!="ls" and len(argv)!=2):raise ValueError("One relative path")
            if len(argv)==2:path(argv[1])
        elif argv[0] not in ("echo",) and len(argv)!=1:raise ValueError("Arguments")
    if len(json.dumps(args,ensure_ascii=False).encode())>48000:raise ValueError("Arguments too large")
    return args
def jpeg_dimensions(data):
    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):raise ValueError("JPEG")
    i=2
    sof={0xc0,0xc1,0xc2,0xc3,0xc5,0xc6,0xc7,0xc9,0xca,0xcb,0xcd,0xce,0xcf}
    while i<len(data)-4:
        if data[i]!=255:raise ValueError("JPEG marker")
        while i<len(data) and data[i]==255:i+=1
        if i>=len(data):break
        marker=data[i];i+=1
        if marker in (0xd9,0xda):break
        if i+2>len(data):break
        size=int.from_bytes(data[i:i+2],"big")
        if size<2 or i+size>len(data):raise ValueError("JPEG segment")
        if marker in sof:
            if size<8:raise ValueError("JPEG dimensions")
            return int.from_bytes(data[i+5:i+7],"big"),int.from_bytes(data[i+3:i+5],"big")
        i+=size
    raise ValueError("JPEG dimensions unavailable")
def admin_details(obj):
    if set(obj)!={"action","package","backend","details"}:raise ValueError("Structured admin result")
    action=obj["action"];args_for("admin",{"action":action,"package":obj["package"]})
    d=obj["details"]
    if not isinstance(d,dict):raise ValueError("Admin details")
    def fields(keys):
        if set(d)!=set(keys.split()):raise ValueError("Admin detail fields")
    def count(k,lo=0,hi=2**53-1,nullable=False):
        if nullable and d[k] is None:return
        integer(d[k],lo,hi)
    def flags(*keys):
        if any(type(d[k]) is not bool for k in keys):raise ValueError("Admin flags")
    def permission(v):
        return isinstance(v,str) and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.]{0,199}",v)
    if action=="device_resources":
        if obj["backend"]!="native":raise ValueError("Native backend")
        fields("memory_total_bytes memory_available_bytes memory_low_threshold_bytes low_memory logical_processors_available uptime_seconds battery_percent battery_temperature_deci_c battery_voltage_mv battery_current_now_ua charging")
        count("memory_total_bytes",1);count("memory_available_bytes",0,d["memory_total_bytes"]);count("memory_low_threshold_bytes")
        count("logical_processors_available",1,1024);count("uptime_seconds")
        count("battery_percent",0,100,True);count("battery_temperature_deci_c",-1000,2000,True)
        count("battery_voltage_mv",1,30000,True);count("battery_current_now_ua",-20000000,20000000,True)
        flags("low_memory","charging")
    elif action=="app_profile":
        if obj["backend"]!="shizuku_adb":raise ValueError("Shizuku backend")
        fields("version_name version_code min_sdk target_sdk installed hidden suspended stopped enabled_state requested_permissions install_permissions runtime_permissions")
        v=d["version_name"]
        if v is not None and (not isinstance(v,str) or len(v)>128 or any(ord(c)<32 or 127<=ord(c)<=159 for c in v)):raise ValueError("Version name")
        count("version_code");count("min_sdk",0,10000,True);count("target_sdk",0,10000,True)
        flags("installed","hidden","suspended","stopped");count("enabled_state",0,4)
        if not d["installed"]:raise ValueError("Package not installed")
        p=d["requested_permissions"]
        if not isinstance(p,list) or len(p)>256 or any(not permission(x) for x in p) or len(p)!=len(set(p)):raise ValueError("Requested permissions")
        for k in ("install_permissions","runtime_permissions"):
            p=d[k]
            if not isinstance(p,dict) or len(p)>256 or any(not permission(n) or type(v) is not bool for n,v in p.items()):raise ValueError("Permission map")
    elif action=="app_resources":
        if obj["backend"]!="shizuku_adb":raise ValueError("Shizuku backend")
        fields("process_count pss_kib rss_kib swap_pss_kib cpu_percent cpu_sample_age_ms cpu_sample_duration_ms")
        count("process_count",0,256)
        for k in ("pss_kib","rss_kib","swap_pss_kib"):
            count(k,nullable=True)
            if (d[k] is None)!=(d["process_count"]==0):raise ValueError("Memory availability")
        count("cpu_sample_age_ms",nullable=True);count("cpu_sample_duration_ms",1,600000,True)
        if (d["cpu_sample_age_ms"] is None)!=(d["cpu_sample_duration_ms"] is None):raise ValueError("CPU window")
        c=d["cpu_percent"]
        if d["process_count"]==0 and any(d[k] is not None for k in ("cpu_percent","cpu_sample_age_ms","cpu_sample_duration_ms")):raise ValueError("No process")
        if c is not None and (type(c) not in (int,float) or not math.isfinite(c) or not 0<=c<=12800 or d["cpu_sample_age_ms"] is None or d["cpu_sample_age_ms"]>300000):raise ValueError("CPU sample")
    else:raise ValueError("Structured admin action")

def result_for(op,obj):
    if not isinstance(obj,dict):raise ValueError("Result shape")
    if set(obj)=={"error"}:
        if obj["error"] not in ("permission_required","unavailable","unsupported","invalid_argument","failed","timeout","screen_locked","busy"):raise ValueError("Error")
        return obj
    if op=="screenshot":
        if set(obj)!={"mime","data","width","height"} or obj["mime"]!="image/jpeg":raise ValueError("Image")
        integer(obj["width"],1,1280);integer(obj["height"],1,1280)
        b=b64decode(obj["data"],512*1024)
        if jpeg_dimensions(b)!=(obj["width"],obj["height"]):raise ValueError("JPEG dimensions mismatch")
    elif op=="file_read":
        if set(obj)!={"data","offset","eof"}:raise ValueError("File")
        b64decode(obj["data"],MAX_CHUNK);integer(obj["offset"],0,64*1024*1024)
        if type(obj["eof"]) is not bool:raise ValueError("EOF")
    elif op=="termux_file_transfer":
        fields="transfer_id direction agent_path termux_path size offset sha256 state error executable overwrite part_count".split()
        if set(obj)!=set(fields):raise ValueError("Transfer receipt")
        if not isinstance(obj["transfer_id"],str) or not re.fullmatch(r"[a-f0-9]{32}",obj["transfer_id"]):raise ValueError("Transfer ID")
        if obj["direction"] not in ("to_termux","from_termux") or obj["state"] not in ("running","pausing","paused","failed","completed"):raise ValueError("Transfer state")
        integer(obj["size"],-1,2**53-1);integer(obj["offset"],0,2**53-1);integer(obj["part_count"],0,256)
        transfer_path(obj["agent_path"],empty=obj["part_count"]>0)
        termux_relative(obj["termux_path"])
        if not isinstance(obj["sha256"],str) or (obj["sha256"] and not re.fullmatch(r"[a-f0-9]{64}",obj["sha256"])):raise ValueError("Transfer checksum")
        if not isinstance(obj["error"],str) or len(obj["error"])>128 or any(type(obj[k]) is not bool for k in ("executable","overwrite")):raise ValueError("Transfer flags")
        if obj["state"]=="completed" and (obj["size"]<0 or obj["offset"]!=obj["size"] or not obj["sha256"] or obj["error"]):raise ValueError("Incomplete receipt")
    elif op=="service":service_result(obj)
    elif op=="workload":workload_result(obj)
    elif op=="termux_receipt":
        if set(obj)!={"receipt","state","result"}:raise ValueError("Termux receipt")
        args_for("termux_receipt",{"receipt":obj["receipt"]})
        if obj["state"] not in ("returned","uncertain","not_found"):raise ValueError("Receipt state")
        value=obj["result"]
        if obj["state"]=="returned":
            result_for("termux",value)
            if "error" in value or value["internal_error"] or value["exit_code"]<0:raise ValueError("Unconfirmed Termux result")
        elif value is not None:
            result_for("termux",value)
            if obj["state"]=="not_found" or ("error" not in value and not value["internal_error"] and value["exit_code"]>=0):raise ValueError("Receipt state mismatch")
    elif op in ("termux","termux_durable"):
        if set(obj)!={"stdout","stderr","exit_code","truncated","internal_error"} or any(not isinstance(obj[k],str) or len(obj[k].encode())>32768 for k in ("stdout","stderr")):raise ValueError("Termux result")
        integer(obj["exit_code"],-1,255)
        if any(type(obj[k]) is not bool for k in ("truncated","internal_error")):raise ValueError("Termux flags")
    elif op=="file_manage":
        if set(obj)=={"path","directory","size","modified_ms"}:
            path(obj["path"])
            if type(obj["directory"]) is not bool:raise ValueError("Directory")
            integer(obj["size"],0,2**53-1);integer(obj["modified_ms"],0,2**53-1)
        elif set(obj)=={"ok","affected"} and obj["ok"] is True:integer(obj["affected"],0,1000)
        else:raise ValueError("File management result")
    elif op in ("install_apk","install_status"):
        base={"receipt","package","status"}
        versions={"expected_version_code","previous_version_code","observed_version_code"}
        if set(obj) not in (base,base|versions) or not isinstance(obj["receipt"],str) or not re.fullmatch(r"[a-f0-9]{32}",obj["receipt"]):raise ValueError("Install receipt")
        if not isinstance(obj["package"],str) or len(obj["package"])>200 or obj["status"] not in ("submitted","awaiting_owner","installed","failed","abandoned","unknown"):raise ValueError("Install result")
        if versions<=set(obj):
            integer(obj["expected_version_code"],0,2**53-1)
            for k in ("previous_version_code","observed_version_code"):
                if obj[k] is not None:integer(obj[k],0,2**53-1)
            if obj["previous_version_code"] is not None and obj["previous_version_code"]>obj["expected_version_code"]:raise ValueError("Downgrade")
            if obj["status"]=="installed" and obj["observed_version_code"] is not None and obj["observed_version_code"]!=obj["expected_version_code"]:raise ValueError("Version mismatch")
            if obj["status"] in ("submitted","awaiting_owner") and obj["observed_version_code"] is not None:raise ValueError("Premature version")
    elif op in ("uninstall_app","uninstall_status"):
        if set(obj)!={"receipt","package","status","version_code"}:raise ValueError("Removal receipt")
        args_for("uninstall_status",{"receipt":obj["receipt"]})
        args_for("uninstall_app",{"package":obj["package"]})
        integer(obj["version_code"],0,2**53-1)
        if obj["status"] not in ("awaiting_owner","submitted","removed","not_removed","failed","expired","unknown"):raise ValueError("Removal state")
    elif op=="device_info":
        required={"agent_version","android_release","sdk","model","battery_percent","storage_total","storage_free","screen_width","screen_height","accessibility","screen_sharing","all_files","termux_installed","termux_permission","apk_install_permission"}
        if not required<=set(obj) or set(obj)-required-{"shizuku","delivery_trace"}:
            raise ValueError("Device info")
        if "delivery_trace" in obj:
            trace=obj["delivery_trace"]
            if not isinstance(trace,dict) or set(trace)!={"version","capacity","retention_s","records"}:
                raise ValueError("Delivery trace")
            for key,expected in (("version",1),("capacity",32),("retention_s",86400)):
                if type(trace[key]) is not int or trace[key]!=expected:raise ValueError("Delivery trace limits")
            records=trace["records"]
            if not isinstance(records,list) or len(records)>32:raise ValueError("Delivery trace records")
            phases={"received":1,"processing":2,"result_ready":4,"staged":8,"sending":16,"acknowledged":32,
                    "expired":0,"transport_error":0,"refused":0,"abandoned":0}
            receipts=set()
            for row in records:
                if not isinstance(row,dict) or set(row)!={"receipt_sha256","phase","updated_ms","seen","attempts","http_status"}:
                    raise ValueError("Delivery trace record")
                receipt=row["receipt_sha256"];phase=row["phase"]
                if not isinstance(receipt,str) or not re.fullmatch(r"[0-9a-f]{64}",receipt) or receipt in receipts:
                    raise ValueError("Delivery trace receipt")
                receipts.add(receipt)
                if not isinstance(phase,str) or phase not in phases:raise ValueError("Delivery trace phase")
                integer(row["updated_ms"],0,2**53-1);integer(row["seen"],0,63);integer(row["attempts"],0,4)
                integer(row["http_status"],0,599)
                if (row["seen"]&phases[phase])!=phases[phase] or 0<row["http_status"]<100:
                    raise ValueError("Delivery trace observation")
        if "shizuku" in obj:
            s=obj["shizuku"]
            flags={"installed","connected","permission_granted","adb_ready"}
            if not isinstance(s,dict) or set(s)!=flags|{"uid","api_version","permissions"}:raise ValueError("Shizuku info")
            if any(type(s[k]) is not bool for k in flags):raise ValueError("Shizuku flags")
            integer(s["uid"],-1,2147483647);integer(s["api_version"],-1,10000)
            if s["connected"] and not s["installed"] or s["permission_granted"] and not s["connected"]:raise ValueError("Shizuku state")
            if not s["permission_granted"] and (s["uid"]!=-1 or s["api_version"]!=-1):raise ValueError("Shizuku identity")
            if s["adb_ready"]!=(s["permission_granted"] and s["uid"]==2000 and s["api_version"]>=11):raise ValueError("Shizuku ADB gate")
            p=s["permissions"]
            if not isinstance(p,dict) or set(p)!={"dump","write_secure_settings","install_packages","delete_packages","grant_runtime_permissions","package_usage_stats"}:raise ValueError("Shizuku permissions")
            if any(type(v) is not bool for v in p.values()) or (not s["adb_ready"] and any(p.values())):raise ValueError("Shizuku permission flags")
        for k in ("agent_version","android_release","model"):
            if not isinstance(obj[k],str) or len(obj[k])>128:raise ValueError("Device info text")
        for k in ("sdk","battery_percent","storage_total","storage_free","screen_width","screen_height"):integer(obj[k],-1,2**53-1)
        for k in ("accessibility","screen_sharing","all_files","termux_installed","termux_permission","apk_install_permission"):
            if type(obj[k]) is not bool:raise ValueError("Device info flag")
    elif op=="admin":
        if "details" in obj:admin_details(obj)
        else:
            if set(obj)!={"action","package","uid","stdout","stderr","exit_code","truncated"}:raise ValueError("Admin result")
            if obj["action"] in ("device_resources","app_profile","app_resources"):raise ValueError("Structured admin required")
            args_for("admin",{"action":obj["action"],"package":obj["package"]})
            if type(obj["uid"]) is not int or obj["uid"]!=2000 or type(obj["truncated"]) is not bool:raise ValueError("Admin identity")
            if any(not isinstance(obj[k],str) or len(obj[k].encode("utf8"))>32768 for k in ("stdout","stderr")):raise ValueError("Admin output")
            integer(obj["exit_code"],0,255)
    elif op=="terminal":
        if set(obj)!={"stdout","stderr","exit_code"} or any(not isinstance(obj[k],str) or len(obj[k].encode())>32768 for k in ("stdout","stderr")):raise ValueError("Terminal")
        integer(obj["exit_code"],-1,255)
    elif op in ("apps","files_list","ui_tree"):
        if set(obj)!={"items"} or not isinstance(obj["items"],list) or len(obj["items"])>256:raise ValueError("Items")
    elif op=="file_write":
        if set(obj)!={"written","offset"}:raise ValueError("Write")
        integer(obj["written"],0,MAX_CHUNK);integer(obj["offset"],0,64*1024*1024)
    elif op in OPS:
        if obj!={"ok":True}:raise ValueError("Action result")
    else:raise ValueError("Operation")
    if len(json.dumps(obj,ensure_ascii=False).encode())>MAX_RAW:raise ValueError("Result size")
    return obj
