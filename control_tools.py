"""Native MCP control catalog, existing owner OAuth grant, explicit server opt-in and device allowlist."""
from mcp.types import ToolAnnotations
from mcp.server.fastmcp.utilities.types import Image
from control_contract import args_for,b64decode

def register_control_tools(mcp,backend,permitted,owner_scope):
    meta={"securitySchemes":[{"type":"oauth2","scopes":[owner_scope]}]}
    read=ToolAnnotations(readOnlyHint=True,destructiveHint=False,idempotentHint=True,openWorldHint=False)
    write=ToolAnnotations(readOnlyHint=False,destructiveHint=False,idempotentHint=False,openWorldHint=True)
    filewrite=ToolAnnotations(readOnlyHint=False,destructiveHint=True,idempotentHint=False,openWorldHint=False)
    def call(device,op,args):
        if device not in permitted():raise PermissionError("Control authorization required")
        return backend.command_client.request(device,op,args_for(op,args))
    @mcp.tool(meta=meta,annotations=read)
    def android_screenshot(device:str):
        """Get one JPEG from an owner-enabled screen sharing session."""
        r=call(device,"screenshot",{})
        if r["state"]!="completed" or not r.get("result") or "error" in r["result"]:return r
        return Image(data=b64decode(r["result"]["data"],512*1024),format="jpeg")
    @mcp.tool(meta=meta,annotations=read)
    def android_ui_tree(device:str)->dict:
        """Read visible UI nodes, excluding password text, using owner-enabled accessibility."""
        return call(device,"ui_tree",{})
    @mcp.tool(meta=meta,annotations=write)
    def android_tap(device:str,x:float,y:float)->dict:
        """Tap normalized coordinates between 0 and 1 on the active display."""
        return call(device,"tap",{"x":x,"y":y})
    @mcp.tool(meta=meta,annotations=write)
    def android_swipe(device:str,x1:float,y1:float,x2:float,y2:float,duration_ms:int=350)->dict:
        """Swipe between normalized display coordinates."""
        return call(device,"swipe",dict(x1=x1,y1=y1,x2=x2,y2=y2,duration_ms=duration_ms))
    @mcp.tool(meta=meta,annotations=write)
    def android_gesture(device:str,strokes:list[list[list[float]]],duration_ms:int=350)->dict:
        """Dispatch up to five simultaneous strokes of normalized coordinate pairs."""
        return call(device,"gesture",dict(strokes=strokes,duration_ms=duration_ms))
    @mcp.tool(meta=meta,annotations=write)
    def android_type(device:str,text:str)->dict:
        """Set Unicode text in a focused non-password editable field."""
        return call(device,"type",{"text":text})
    @mcp.tool(meta=meta,annotations=write)
    def android_key(device:str,key:str)->dict:
        """Perform back, home, recents, or notifications."""
        return call(device,"key",{"key":key})
    @mcp.tool(meta=meta,annotations=read)
    def android_apps(device:str)->dict:
        """List launchable apps visible to Android Agent."""
        return call(device,"apps",{})
    @mcp.tool(meta=meta,annotations=write)
    def android_launch(device:str,package:str)->dict:
        """Launch a user-visible application by package name."""
        return call(device,"launch",{"package":package})
    @mcp.tool(meta=meta,annotations=read)
    def android_files(device:str,path:str="")->dict:
        """List a directory in the Agent workspace, storage/ (all-files permission), or shared/ (selected folder)."""
        return call(device,"files_list",{"path":path})
    @mcp.tool(meta=meta,annotations=read)
    def android_file_read(device:str,path:str,offset:int=0,length:int=24576)->dict:
        """Read up to 24576 bytes as base64 from an authorized relative file path."""
        return call(device,"file_read",dict(path=path,offset=offset,length=length))
    @mcp.tool(meta=meta,annotations=filewrite)
    def android_file_write(device:str,path:str,data:str,offset:int=0)->dict:
        """Write a base64 chunk, offset zero replaces the file; later offsets append exactly."""
        return call(device,"file_write",dict(path=path,data=data,offset=offset))
    @mcp.tool(meta=meta,annotations=write)
    def android_terminal(device:str,argv:list[str])->dict:
        """Execute a supported workspace utility (pwd, ls, cat, echo, date, uname, id, df, wc, sha256sum), not a root shell."""
        return call(device,"terminal",{"argv":argv})

    @mcp.tool(meta=meta,annotations=read)
    def android_device_info(device:str)->dict:
        """Read device storage, Android version, screen dimensions and available permissions."""
        return call(device,"device_info",{})
    @mcp.tool(meta=meta,annotations=filewrite)
    def android_admin(device:str,action:str,package:str="")->dict:
        """Typed Android admin. device_resources: native RAM, battery and CPU count, no Shizuku. Shizuku ADB (UID 2000): app_profile and app_resources (named package, structured state/permissions or PSS/RSS/optional sampled CPU), identity, memory, display, density, packages, user_packages, app_info, app_stop, app_enable, app_disable. Mutations require an explicitly requested third-party package; never system packages or agent dependencies. No arbitrary shell or Root."""
        return call(device,"admin",{"action":action,"package":package})
    @mcp.tool(meta=meta,annotations=filewrite)
    def android_file_manage(device:str,action:str,path:str,destination:str="",recursive:bool=False,overwrite:bool=False)->dict:
        """Stat, mkdir, copy, move or delete within workspace or granted shared storage. Recursive directory operations must be explicit; never targets the storage root."""
        return call(device,"file_manage",dict(action=action,path=path,destination=destination,recursive=recursive,overwrite=overwrite))
    @mcp.tool(meta=meta,annotations=write)
    def android_termux(device:str,argv:list[str],cwd:str="~",timeout_seconds:int=10,durable_receipt:bool=False)->dict:
        """Run an explicitly requested command in Termux with separate stdout, stderr and exit status. Requires installed and locally authorized Termux. No root, no automatic replay. durable_receipt=true requires the updated Agent and retains the short command result in app-private device storage for up to seven days; inspect via android_command_status(local_termux=true). No command is run by older Agents for that option."""
        return call(device,"termux_durable" if durable_receipt else "termux",dict(argv=argv,cwd=cwd,timeout_seconds=timeout_seconds))
    @mcp.tool(meta=meta,annotations=write)
    def android_workload(device:str,action:str,profile_id:str="",job_id:str="",executable:str="",sha256:str="",cwd:str="",mode:str="",argv:list[str]|None=None,extra_args:list[str]|None=None,allow_extra_args:bool=False,single_instance:bool=False,timeout_seconds:int=0,replace:bool=False,artifact_paths:list[str]|None=None,stdout_offset:int=0,stderr_offset:int=0,category:str="",after:str="",limit:int=10)->dict:
        """Owner-authorized local Termux workloads, no root. register: profile_id, executable path (absolute or home-relative), SHA-256, cwd (default ~), mode direct or python, fixed argv; optional allow_extra_args, single_instance, timeout_seconds (0 unlimited), artifact_paths, replace. profile/revoke by profile_id; revoke does not stop existing jobs. list category profiles/jobs, after cursor. start with stable caller-chosen 32-hex job_id, profile_id, optional permitted extra_args; repeat same ID reads existing receipt, never relaunches. status/result/logs/cancel by job_id; logs return paged base64 stdout/stderr with byte offsets. acknowledge explicitly marks an uncertain job abandoned only when its saved processes are not observed; never restarts it. Requires installed Python in Termux and Agent 0.9.9+. Command delivery completed is not job completion."""
        if action=="register":
            cwd=cwd or "~";mode=mode or "direct"
        a=dict(action=action,profile_id=profile_id,job_id=job_id,executable=executable,sha256=sha256,cwd=cwd,mode=mode,argv=argv or [],extra_args=extra_args or [],allow_extra_args=allow_extra_args,single_instance=single_instance,timeout_seconds=timeout_seconds,replace=replace,artifact_paths=artifact_paths or [],stdout_offset=stdout_offset,stderr_offset=stderr_offset,category=category,after=after,limit=limit)
        r=call(device,"workload",a)
        value=r.get("result")
        if r.get("state")=="completed" and isinstance(value,dict):
            if value.get("state") in ("job","logs") and value["job"]["job_id"]!=job_id:raise RuntimeError("Workload receipt mismatch")
            if value.get("state")=="registered" and value["profile"]["profile_id"]!=profile_id:raise RuntimeError("Workload profile mismatch")
        return r
    @mcp.tool(meta=meta,annotations=write)
    def android_service(device:str,action:str,service_id:str="",profile_id:str="",restart_policy:str="on_failure",restart_delay_seconds:int=10,restart_on_boot:bool=False,health_url:str="",replace:bool=False,operation_id:str="",after:str="",limit:int=10)->dict:
        """Local supervisor for owner-registered single-instance Termux workload profiles. register: service_id, profile_id, restart_policy never/on_failure/always, restart_delay_seconds, optional restart_on_boot and loopback HTTP health_url. Register does not start. start/resume sets desired running; stop/maintenance stops the owned process and prevents restart; revoke disables and stops; status/list reports observed job, desired state, health, generation and reason. restart requires a stable 32-hex operation_id; repeated ID never repeats the restart. Healthy/unhealthy is informational; no kill merely due to health timeout. Auto recovery only after confirmed exit; uncertain outcomes held, not replayed. Boot opt-in requires local Agent Resume after restart and enabled control. Uses Agent 0.10.0+; ordinary workloads unchanged."""
        a=dict(action=action,service_id=service_id,profile_id=profile_id,restart_policy=restart_policy,restart_delay_seconds=restart_delay_seconds,restart_on_boot=restart_on_boot,health_url=health_url,replace=replace,operation_id=operation_id,after=after,limit=limit)
        r=call(device,"service",a)
        value=r.get("result")
        if r.get("state")=="completed" and isinstance(value,dict) and value.get("state")=="service" and value["service"]["service_id"]!=service_id:
            raise RuntimeError("Service receipt mismatch")
        return r
    @mcp.tool(meta=meta,annotations=write)
    def android_termux_transfer(device:str,action:str,transfer_id:str,direction:str="",agent_path:str="",termux_path:str="",sha256:str="",agent_parts:list[str]|None=None,executable:bool=False,overwrite:bool=False)->dict:
        """Background resumable streaming transfer between Agent local files (workspace or storage/) and Termux private home. Start with a caller-generated 32-character lowercase hex transfer_id, direction to_termux/from_termux, agent_path and termux_path (home relative or ~/...), optional expected sha256, executable for Termux destination, overwrite false by default. For to_termux, agent_parts can replace agent_path with an explicitly ordered list of local files to concatenate. Poll status with only device/action/transfer_id; pause preserves partial; resume reconciles actual partial length and rechecks SHA-256. No root, no shared-storage permission for Termux, no per-chunk confirmation. Completion means destination hash verified, not execution."""
        return call(device,"termux_file_transfer",dict(action=action,transfer_id=transfer_id,direction=direction,agent_path=agent_path,termux_path=termux_path,sha256=sha256,agent_parts=agent_parts or [],executable=executable,overwrite=overwrite))
    @mcp.tool(meta=meta,annotations=write)
    def android_install(device:str,path:str,sha256:str)->dict:
        """Stage a local APK whose SHA-256 matches, then request the Android owner installation confirmation. Submission does not mean installation succeeded."""
        return call(device,"install_apk",dict(path=path,sha256=sha256))
    @mcp.tool(meta=meta,annotations=read)
    def android_install_status(device:str,receipt:str)->dict:
        """Check the actual Android PackageInstaller result, with expected/previous/observed version when available."""
        return call(device,"install_status",dict(receipt=receipt))
    @mcp.tool(meta=meta,annotations=filewrite)
    def android_app_uninstall(device:str,package:str)->dict:
        """Request removal of one explicitly named visible non-system app. Posts an owner notification; local Android confirmation is mandatory, data may be deleted. No silent uninstall. Returns a durable receipt."""
        return call(device,"uninstall_app",dict(package=package))
    @mcp.tool(meta=meta,annotations=read)
    def android_app_uninstall_status(device:str,receipt:str)->dict:
        """Read a removal receipt; no new action or replay. Unknown is not success."""
        return call(device,"uninstall_status",dict(receipt=receipt))

    @mcp.tool(meta=meta,annotations=read)
    def android_command_status(device:str,job_id:str,local_termux:bool=False):
        """Inspect the existing command receipt after a pending or uncertain response, without executing anything again. Control result payloads are retained briefly in RAM. local_termux=true reads the original short Termux receipt from the updated device without executing the original command again."""
        if device not in permitted():raise PermissionError("Control authorization required")
        import re
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}",job_id):raise ValueError("Command receipt")
        if local_termux:
            r=call(device,"termux_receipt",{"receipt":job_id})
            result=r.get("result")
            if r.get("state")=="completed" and isinstance(result,dict) and "error" not in result and result.get("receipt")!=job_id:
                raise RuntimeError("Local receipt mismatch")
            return r
        r=backend.command_client.command_status(device,job_id)
        if r["state"]=="completed" and isinstance(r.get("result"),dict) and r["result"].get("mime")=="image/jpeg":
            return Image(data=b64decode(r["result"]["data"],512*1024),format="jpeg")
        return r
