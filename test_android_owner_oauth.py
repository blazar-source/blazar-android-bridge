"""End-to-end local HTTP lifecycle with fresh credentials, actual Android diagnostics."""
import base64,hashlib,json,secrets,tempfile,time,sys
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
from starlette.testclient import TestClient
import android_oauth_authority as a
from android_owner_gateway import OwnerPolicy,create_app
from oauth_security import digest_token,new_opaque_token
def main(native=False,commands=False,control=False):
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        allowed=root/"devices.json"
        allowed.write_text(json.dumps({"devices":["poco-pad","poco-phone"]}))
        password=secrets.token_urlsafe(32)
        store=a.OAuthStore(root/"fresh.sqlite3")
        provider=a.OwnerOAuthProvider(store,a.owner_password_hash(password))
        backend=None
        port=18769 if native else 18767
        if native:
            from agent_pairing import Store
            from native_registry import NativeRegistry
            registry=Store(root/"native.sqlite3")
            with registry.tx() as db:
                db.execute("INSERT INTO devices(id,alias,pub,last_seen) VALUES(?,?,?,?)",("fixture-id","poco-pad",b"fixture-key",int(time.time())))
            from publish_native_status import publish
            snapshot=root/"native-status.json"
            publish(root/"native.sqlite3",snapshot)
            backend=NativeRegistry(snapshot,snapshot=True)
            if commands:
                from test_command_ipc import fixture
                queue,key,dev,backend.command_client=fixture(root)
                backend.control_tools=control
        with TestClient(create_app(provider,OwnerPolicy(allowed,native=native),port,backend=backend),base_url=f"http://127.0.0.1:{port}",follow_redirects=False) as c:
            def check(r,status):
                assert r.status_code==status,(r.status_code,r.text[:300])
                return r
            discovery=check(c.get("/.well-known/oauth-authorization-server"),200).json()
            assert discovery["issuer"].rstrip("/")==a.ISSUER and "S256" in discovery["code_challenge_methods_supported"]
            assert check(c.get("/.well-known/oauth-protected-resource/mcp"),200).json()["resource"]==a.PUBLIC_MCP
            check(c.get("/mcp"),401)
            print("PASS issuer and resource discovery")
            redirect="https://client.example.org/callback"
            reg=check(c.post("/register",json={"redirect_uris":[redirect],"client_name":"Local test fixture","grant_types":["authorization_code","refresh_token"],"response_types":["code"],"token_endpoint_auth_method":"client_secret_post","scope":a.SCOPE}),201).json()
            auth={"client_id":reg["client_id"],"client_secret":reg["client_secret"]}
            verifier=secrets.token_urlsafe(48)
            challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            state=secrets.token_urlsafe(20)
            params={"response_type":"code","client_id":auth["client_id"],"redirect_uri":redirect,"code_challenge":challenge,"code_challenge_method":"S256","state":state,"scope":a.SCOPE,"resource":a.PUBLIC_MCP}
            bad=c.get("/authorize",params={**params,"resource":"https://different.example.test/mcp"})
            assert bad.status_code>=400 or "error=" in bad.headers.get("location","")
            bad=c.get("/authorize",params={**params,"redirect_uri":"https://other.example.org/callback"})
            assert bad.status_code>=400 or "error=" in bad.headers.get("location","")
            bad=c.get("/authorize",params={**params,"code_challenge_method":"plain"})
            assert bad.status_code>=400 or "error=" in bad.headers.get("location","")
            r=check(c.get("/authorize",params=params),302)
            ticket=parse_qs(urlsplit(r.headers["location"]).query)["request"][0]
            assert check(c.get("/owner/approve",params={"request":ticket}),200).headers["referrer-policy"]=="same-origin"
            form={"request":ticket,"password":password,"consent":"yes"}
            check(c.post("/owner/approve",data=form,headers={"Origin":"https://wrong.example.org"}),403)
            check(c.post("/owner/approve",data=form,headers={"Origin":"null"}),403)
            check(c.post("/owner/approve",data=form),403)
            check(c.post("/owner/approve",data={**form,"password":"wrong-password-for-test"},headers={"Origin":a.ISSUER}),401)
            r=check(c.post("/owner/approve",data=form,headers={"Origin":a.ISSUER}),303)
            q=parse_qs(urlsplit(r.headers["location"]).query)
            assert q["state"]==[state]
            code=q["code"][0]
            check(c.post("/owner/approve",data=form,headers={"Origin":a.ISSUER}),400)
            exchange={**auth,"grant_type":"authorization_code","code":code,"redirect_uri":redirect,"code_verifier":verifier,"resource":a.PUBLIC_MCP}
            check(c.post("/token",data={**exchange,"code_verifier":secrets.token_urlsafe(48)}),400)
            tokens=check(c.post("/token",data=exchange),200).json()
            check(c.post("/token",data=exchange),400)
            assert tokens["scope"]==a.SCOPE
            print("PASS DCR, owner approval, exact redirect, S256, resource binding, code replay")
            def rpc(token,method,params):
                r=check(c.post("/mcp",headers={"Authorization":"Bearer "+token,"Accept":"application/json, text/event-stream","MCP-Protocol-Version":"2025-11-25"},json={"jsonrpc":"2.0","id":1,"method":method,"params":params}),200)
                return r.json()["result"]
            access=tokens["access_token"]
            check(c.get("/mcp",headers={"Authorization":"Bearer "+new_opaque_token()}),401)
            init=rpc(access,"initialize",{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"fixture","version":"1"}})
            assert init["serverInfo"]["name"]=="BLAZAR Android OAuth Gateway"
            expected={"android_devices","android_status"}
            if commands:expected.add("android_live_diagnostics")
            if control:expected.update({"android_screenshot","android_ui_tree","android_tap","android_swipe","android_gesture","android_type","android_key","android_apps","android_launch","android_files","android_file_read","android_file_write","android_terminal","android_file_manage","android_device_info","android_termux","android_install","android_install_status","android_command_status","android_admin","android_app_uninstall","android_app_uninstall_status","android_termux_transfer","android_workload","android_service"})
            assert {t["name"] for t in rpc(access,"tools/list",{})["tools"]}==expected
            if commands:
                import threading
                from test_native_commands import sign,b64
                sample={"battery_percent":73,"android_release":"16","model":"Fixture tablet","uptime_seconds":456}
                def simulate():
                    nonce=queue.challenge(dev)["nonce"]
                    until=time.monotonic()+5
                    queue.authenticate_claim(dev,nonce,sign(key,"command-claim",dev,nonce))
                    while time.monotonic()<until:
                        j=queue.take_authenticated(dev)
                        if j:
                            raw=json.dumps(sample).encode()
                            queue.complete(dev,j["id"],b64(raw),sign(key,"command-result",dev,j["id"],hashlib.sha256(raw).hexdigest()))
                            return
                        time.sleep(.05)
                    raise RuntimeError("No fixture command")
                t=threading.Thread(target=simulate);t.start()
                r=rpc(access,"tools/call",{"name":"android_live_diagnostics","arguments":{"device":"poco-pad"}})
                t.join()
                assert not r.get("isError"),r
                assert (r.get("structuredContent") or json.loads(r["content"][0]["text"]))=={"state":"completed","result":sample}
                print("MCP_LIVE_DIAGNOSTICS_FIXTURE_PASS")
            if control:
                encoded='/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCADIAUADASIAAhEBAxEB/8QAHwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDz+iiivcPnQooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooAKKKKACiiigAooooA//2Q=='
                from test_admin_details import DEVICE,PROFILE,RESOURCES
                cases=[
                    *[("android_admin",{k:v for k,v in obj.items() if k in ("action","package")},"admin",{k:v for k,v in obj.items() if k in ("action","package")},obj) for obj in (DEVICE,PROFILE,RESOURCES)],
                    ("android_screenshot",{},"screenshot",{},{"mime":"image/jpeg","data":encoded,"width":320,"height":200}),
                    ("android_ui_tree",{},"ui_tree",{},{"items":[{"class":"fixture","text":"test"}]}),
                    ("android_tap",{"x":.2,"y":.3},"tap",{"x":.2,"y":.3},{"ok":True}),
                    ("android_swipe",{"x1":.1,"y1":.2,"x2":.3,"y2":.4},"swipe",{"x1":.1,"y1":.2,"x2":.3,"y2":.4,"duration_ms":350},{"ok":True}),
                    ("android_gesture",{"strokes":[[[.1,.2],[.3,.4]],[[.8,.7],[.6,.5]]]},"gesture",{"strokes":[[[.1,.2],[.3,.4]],[[.8,.7],[.6,.5]]],"duration_ms":350},{"ok":True}),
                    ("android_type",{"text":"\u041f\u0440\u0438\u0432\u0435\u0442\n\u043c\u0438\u0440"},"type",{"text":"\u041f\u0440\u0438\u0432\u0435\u0442\n\u043c\u0438\u0440"},{"ok":True}),
                    ("android_key",{"key":"home"},"key",{"key":"home"},{"ok":True}),
                    ("android_apps",{},"apps",{},{"items":[{"package":"org.example.fixture","label":"Fixture"}]}),
                    ("android_launch",{"package":"org.example.fixture"},"launch",{"package":"org.example.fixture"},{"ok":True}),
                    ("android_files",{},"files_list",{"path":""},{"items":[]}),
                    ("android_file_write",{"path":"fixture.txt","data":"YWJj"},"file_write",{"path":"fixture.txt","data":"YWJj","offset":0},{"written":3,"offset":3}),
                    ("android_file_read",{"path":"fixture.txt"},"file_read",{"path":"fixture.txt","offset":0,"length":24576},{"data":"YWJj","offset":3,"eof":True}),
                    ("android_admin",{"action":"identity"},"admin",{"action":"identity","package":""},{"action":"identity","package":"","uid":2000,"stdout":"uid=2000(shell)","stderr":"","exit_code":0,"truncated":False}),
                    ("android_terminal",{"argv":["echo","fixture"]},"terminal",{"argv":["echo","fixture"]},{"stdout":"fixture\n","stderr":"","exit_code":0}),
                    ("android_file_manage",{"action":"mkdir","path":"test-dir"},"file_manage",{"action":"mkdir","path":"test-dir","destination":"","recursive":False,"overwrite":False},{"ok":True,"affected":1}),
                    ("android_device_info",{},"device_info",{},dict(agent_version="0.8.0-dev",android_release="16",sdk=36,model="Fixture",battery_percent=73,storage_total=100000,storage_free=50000,screen_width=3200,screen_height=2136,accessibility=True,screen_sharing=True,all_files=True,termux_installed=True,termux_permission=True,apk_install_permission=True)),
                    ("android_termux",{"argv":["echo","hello"]},"termux",{"argv":["echo","hello"],"cwd":"~","timeout_seconds":10},{"stdout":"hello\n","stderr":"","exit_code":0,"truncated":False,"internal_error":False}),
                    ("android_termux",{"argv":["echo","durable"],"durable_receipt":True},"termux_durable",{"argv":["echo","durable"],"cwd":"~","timeout_seconds":10},{"stdout":"durable\n","stderr":"","exit_code":0,"truncated":False,"internal_error":False}),
                    ("android_command_status",{"job_id":"a"*43,"local_termux":True},"termux_receipt",{"receipt":"a"*43},{"receipt":"a"*43,"state":"returned","result":{"stdout":"durable\n","stderr":"","exit_code":0,"truncated":False,"internal_error":False}}),
                    ("android_install",{"path":"fixture.apk","sha256":"a"*64},"install_apk",{"path":"fixture.apk","sha256":"a"*64},{"receipt":"b"*32,"package":"org.example.fixture","status":"awaiting_owner"}),
                    ("android_install_status",{"receipt":"b"*32},"install_status",{"receipt":"b"*32},{"receipt":"b"*32,"package":"org.example.fixture","status":"installed"}),
                    ("android_install_status",{"receipt":"c"*32},"install_status",{"receipt":"c"*32},{"receipt":"c"*32,"package":"org.example.fixture","status":"installed","expected_version_code":2,"previous_version_code":1,"observed_version_code":2}),
                    ("android_app_uninstall",{"package":"org.example.fixture"},"uninstall_app",{"package":"org.example.fixture"},{"receipt":"d"*32,"package":"org.example.fixture","status":"awaiting_owner","version_code":2}),
                    ("android_app_uninstall_status",{"receipt":"d"*32},"uninstall_status",{"receipt":"d"*32},{"receipt":"d"*32,"package":"org.example.fixture","status":"removed","version_code":2}),
                    ("android_workload",{"action":"list","category":"profiles"},"workload",dict(action="list",profile_id="",job_id="",executable="",sha256="",cwd="",mode="",argv=[],extra_args=[],allow_extra_args=False,single_instance=False,timeout_seconds=0,replace=False,artifact_paths=[],stdout_offset=0,stderr_offset=0,category="profiles",after="",limit=10),{"state":"listed","category":"profiles","items":[],"next_after":""}),
                    ("android_service",{"action":"list"},"service",dict(action="list",service_id="",profile_id="",restart_policy="on_failure",restart_delay_seconds=10,restart_on_boot=False,health_url="",replace=False,operation_id="",after="",limit=10),{"state":"services","items":[],"next_after":""}),
                    ("android_termux_transfer",{"action":"status","transfer_id":"f"*32},"termux_file_transfer",{"action":"status","transfer_id":"f"*32,"direction":"","agent_path":"","termux_path":"","sha256":"","agent_parts":[],"executable":False,"overwrite":False},{"transfer_id":"f"*32,"direction":"to_termux","agent_path":"fixture.bin","termux_path":"project/fixture.bin","size":123,"offset":123,"sha256":"a"*64,"state":"completed","error":"","executable":True,"overwrite":False,"part_count":0}),
                ]
                for name,arguments,op,expected_args,payload in cases:
                    failures=[];job_ids=[]
                    def simulate_control():
                        try:
                            nonce=queue.challenge(dev)["nonce"]
                            queue.authenticate_claim(dev,nonce,sign(key,"command-claim",dev,nonce))
                            until=time.monotonic()+4
                            while time.monotonic()<until:
                                j=queue.take_authenticated(dev)
                                if j:
                                    assert j["operation"]==op and j["args"]==expected_args,j
                                    job_ids.append(j["id"])
                                    raw=json.dumps(payload,ensure_ascii=False).encode()
                                    queue.complete(dev,j["id"],b64(raw),sign(key,"command-result",dev,j["id"],hashlib.sha256(raw).hexdigest()))
                                    return
                                time.sleep(.02)
                            raise RuntimeError("No fixture command")
                        except BaseException as e:failures.append(e)
                    t=threading.Thread(target=simulate_control);t.start()
                    r=rpc(access,"tools/call",{"name":name,"arguments":{"device":"poco-pad",**arguments}})
                    t.join()
                    assert not failures,failures
                    assert not r.get("isError"),r
                    if op=="screenshot":
                        assert any(x["type"]=="image" and x["mimeType"]=="image/jpeg" and x["data"]==encoded for x in r["content"])
                    else:
                        expected={"state":"completed","result":payload}
                        if op=="termux_durable":expected["job_id"]=job_ids[0]
                        assert (r.get("structuredContent") or json.loads(r["content"][0]["text"]))==expected,r
                    print("PASS",name)
                    receipt=rpc(access,"tools/call",{"name":"android_command_status","arguments":{"device":"poco-pad","job_id":job_ids[0]}})
                    assert not receipt.get("isError"),receipt
                    if op=="screenshot":
                        assert any(x["type"]=="image" and x["mimeType"]=="image/jpeg" and x["data"]==encoded for x in receipt["content"])
                    else:
                        assert (receipt.get("structuredContent") or json.loads(receipt["content"][0]["text"]))=={"state":"completed","result":payload},receipt
                print("NATIVE_CONTROL_MCP_FIXTURE_PASS")
            if native:
                def status(alias):
                    r=rpc(access,"tools/call",{"name":"android_status","arguments":{"device":alias}})
                    assert not r.get("isError"),r
                    return r.get("structuredContent") or json.loads(r["content"][0]["text"])
                assert status("poco-pad")["connection"]=="recent_heartbeat"
                assert status("poco-pad")["live_command_channel"] is (None if commands else False)
                assert status("poco-phone")["connection"]=="not_enrolled"
                r=rpc(access,"tools/call",{"name":"android_devices","arguments":{}})
                assert (r.get("structuredContent") or json.loads(r["content"][0]["text"]))=={"poco-pad":"recent_heartbeat","poco-phone":"not_enrolled"}
                with registry.tx() as db: db.execute("UPDATE devices SET last_seen=?",(int(time.time())-4000,))
                publish(root/"native.sqlite3",snapshot)
                assert status("poco-pad")["connection"]=="heartbeat_stale"
                assert registry.revoke("poco-pad")
                publish(root/"native.sqlite3",snapshot)
                assert status("poco-pad")["connection"]=="revoked"
                assert "server" not in sys.modules
                print("PASS native registry freshness, unenrolled phone, revocation and no ADB import")
            else:
                for alias,code in [("poco-pad","uke"),("poco-phone","duchamp")]:
                    r=rpc(access,"tools/call",{"name":"android_status","arguments":{"device":alias}})
                    assert not r.get("isError"),r
                    assert (r.get("structuredContent") or json.loads(r["content"][0]["text"]))["codename"]==code
            allowed.write_text(json.dumps({"devices":["poco-pad"]}))
            assert rpc(access,"tools/call",{"name":"android_status","arguments":{"device":"poco-phone"}}).get("isError")
            if commands:
                assert rpc(access,"tools/call",{"name":"android_live_diagnostics","arguments":{"device":"poco-phone"}}).get("isError")
            if control:
                assert rpc(access,"tools/call",{"name":"android_tap","arguments":{"device":"poco-phone","x":.2,"y":.2}}).get("isError")
            print("PASS owner device allowlist")
            refresh={**auth,"grant_type":"refresh_token","refresh_token":tokens["refresh_token"],"scope":a.SCOPE}
            updated=check(c.post("/token",data=refresh),200).json()
            check(c.post("/token",data=refresh),400)
            assert updated["refresh_token"]!=tokens["refresh_token"]
            check(c.post("/revoke",data={**auth,"token":updated["access_token"],"token_type_hint":"access_token"}),200)
            for t in [access,updated["access_token"]]: check(c.get("/mcp",headers={"Authorization":"Bearer "+t}),401)
            check(c.post("/token",data={**refresh,"refresh_token":updated["refresh_token"]}),400)
            print("PASS refresh rotation, replay denial, whole-grant revocation")
            with store.connection() as db:
                for t in (access,updated["access_token"],tokens["refresh_token"],updated["refresh_token"]):
                    assert db.execute("SELECT COUNT(*) FROM access WHERE digest=?",(digest_token(t),)).fetchone()[0]==0
            print("NATIVE_OWNER_OAUTH_LIFECYCLE_PASS" if native else "ANDROID_OWNER_OAUTH_LIFECYCLE_PASS")
if __name__=="__main__": main("--native" in sys.argv,"--commands" in sys.argv,"--control" in sys.argv)
