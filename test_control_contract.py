"""Control bounds and nonpersistent results, independent of the production database."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json,hashlib,base64
from control_contract import args_for,result_for,MAX_CHUNK
from test_command_ipc import fixture
from test_native_commands import sign,b64
def deny(fn):
    try:fn()
    except (ValueError,TypeError,PermissionError,RuntimeError):return
    raise AssertionError("Expected denial")
def main():
    for path in ("../escape","/absolute","shared/../secret","x\\y"):
        deny(lambda:args_for("file_read",{"path":path,"offset":0,"length":1}))
    deny(lambda:args_for("tap",{"x":1.1,"y":0}))
    deny(lambda:args_for("terminal",{"argv":["cat","../secret"]}))
    deny(lambda:args_for("file_write",{"path":"a","offset":0,"data":base64.b64encode(b"x"*(MAX_CHUNK+1)).decode()}))
    deny(lambda:result_for("screenshot",{"mime":"image/jpeg","data":"/9j/2Q==","width":1280,"height":1280}))
    deny(lambda:args_for("file_manage",dict(action="delete",path="storage",destination="",recursive=True,overwrite=False)))
    deny(lambda:args_for("file_manage",dict(action="copy",path="file",destination="../escape",recursive=False,overwrite=False)))
    deny(lambda:args_for("install_apk",dict(path="fixture.apk",sha256="wrong")))
    deny(lambda:args_for("termux",dict(argv=["../bin/echo"],cwd="~",timeout_seconds=10)))
    deny(lambda:args_for("termux",dict(argv=["echo"],cwd="~",timeout_seconds=60)))
    termux_args={"argv":["echo","fixture"],"cwd":"~","timeout_seconds":10}
    assert args_for("termux_durable",termux_args)==termux_args
    deny(lambda:args_for("termux_durable",dict(termux_args,argv=["../local-binary"])))
    deny(lambda:args_for("termux_receipt",{"receipt":"../bad"}))
    result=dict(stdout="fixture",stderr="",exit_code=0,truncated=False,internal_error=False)
    receipt={"receipt":"a"*43,"state":"returned","result":result}
    assert result_for("termux_receipt",receipt)==receipt
    deny(lambda:result_for("termux_receipt",dict(receipt,state="not_found")))
    deny(lambda:result_for("termux_receipt",dict(receipt,result={"error":"timeout"})))
    deny(lambda:result_for("termux_receipt",dict(receipt,state="uncertain")))
    assert result_for("termux_receipt",dict(receipt,state="uncertain",result=None))["state"]=="uncertain"
    assert result_for("termux_receipt",dict(receipt,state="uncertain",result={"error":"timeout"}))["state"]=="uncertain"
    print("LOCAL_TERMUX_RECEIPT_CONTRACT_PASS")
    info=dict(agent_version="0.9.1-dev",android_release="16",sdk=36,model="Fixture",battery_percent=73,storage_total=100000,storage_free=50000,screen_width=3200,screen_height=2136,accessibility=True,screen_sharing=False,all_files=True,termux_installed=True,termux_permission=True,apk_install_permission=True)
    assert result_for("device_info",info)==info
    row=dict(receipt_sha256="a"*64,phase="acknowledged",updated_ms=1000,seen=63,attempts=2,http_status=200)
    trace=dict(version=1,capacity=32,retention_s=86400,records=[row])
    assert result_for("device_info",dict(info,delivery_trace=trace))["delivery_trace"]==trace
    for bad in (dict(trace,version=True),dict(trace,records=[row,row]),
                dict(trace,records=[dict(row,receipt_sha256="a"*43)]),
                dict(trace,records=[dict(row,phase="arbitrary")]),
                dict(trace,records=[dict(row,seen=1)]),
                dict(trace,records=[dict(row,attempts=5)]),
                dict(trace,records=[dict(row,http_status=50)]),
                dict(trace,records=[dict(row,arguments="private")] ),
                dict(trace,records=[dict(row,receipt_sha256="%064x"%i) for i in range(33)])):
        deny(lambda:result_for("device_info",dict(info,delivery_trace=bad)))
    print("DELIVERY_TRACE_CONTRACT_PASS")
    sh=dict(installed=True,connected=True,permission_granted=True,uid=2000,api_version=13,adb_ready=True,permissions={k:True for k in ("dump","write_secure_settings","install_packages","delete_packages","grant_runtime_permissions","package_usage_stats")})
    assert result_for("device_info",dict(info,shizuku=sh))["shizuku"]==sh
    deny(lambda:result_for("device_info",dict(info,shizuku=dict(sh,uid=0))))
    deny(lambda:result_for("device_info",dict(info,shizuku=dict(sh,permission_granted=False))))
    deny(lambda:result_for("device_info",dict(info,shizuku=dict(sh,permissions={"dump":True}))))
    assert result_for("device_info",dict(info,shizuku=dict(sh,uid=0,adb_ready=False,permissions={k:False for k in sh["permissions"]})))["shizuku"]["adb_ready"] is False
    print("SHIZUKU_STATUS_COMPATIBILITY_PASS")
    assert args_for("admin",{"action":"app_info","package":"org.example.fixture"})["package"]=="org.example.fixture"
    for action,pkg in [("exec",""),("identity","unexpected.pkg"),("app_stop","org.example;id"),("app_disable","com.blazar.android.agent"),("app_stop","com.termux.api"),("app_enable","moe.shizuku.privileged.api")]:
        deny(lambda:args_for("admin",{"action":action,"package":pkg}))
    fixture_admin=dict(action="identity",package="",uid=2000,stdout="uid=2000(shell)",stderr="",exit_code=0,truncated=False)
    assert result_for("admin",fixture_admin)==fixture_admin
    deny(lambda:result_for("admin",dict(fixture_admin,uid=0)))
    deny(lambda:result_for("admin",dict(fixture_admin,stdout="x"*32769)))
    print("ADMIN_CONTRACT_BOUNDS_PASS")
    with TemporaryDirectory() as tmp:
        store,key,dev,client=fixture(Path(tmp))
        data=base64.b64encode(b"x"*MAX_CHUNK).decode()
        args={"path":"fixture.bin","offset":0,"data":data}
        job=client._rpc({"op":"submit","alias":"poco-pad","operation":"file_write","args":args})["job"]
        nonce=store.challenge(dev)["nonce"]
        j=store.claim(dev,nonce,sign(key,"command-claim",dev,nonce))
        assert j["args"]==args
        raw=json.dumps({"written":MAX_CHUNK,"offset":MAX_CHUNK}).encode()
        sig=sign(key,"command-result",dev,job,hashlib.sha256(raw).hexdigest())
        assert store.complete(dev,job,b64(raw),sig)["ok"]
        with store.registry.db() as db:assert db.execute("SELECT result FROM native_commands WHERE id=?",(job,)).fetchone()[0] is None
        assert client._rpc({"op":"status","alias":"poco-pad","job":job})["result"]["written"]==MAX_CHUNK
        assert client._rpc({"op":"status","alias":"poco-pad","job":job})["result"]["written"]==MAX_CHUNK
        store._results[job]=(store._results[job][0],store.now()-1)
        assert client._rpc({"op":"status","alias":"poco-pad","job":job})["state"]=="result_unavailable"
        assert store.complete(dev,job,b64(raw),sig)=={"ok":True}
        assert client.command_status("poco-pad",job)["state"]=="result_unavailable"
        durable=client._rpc({"op":"submit","alias":"poco-pad","operation":"termux_durable","args":termux_args})["job"]
        nonce=store.challenge(dev)["nonce"]
        assert store.claim(dev,nonce,sign(key,"command-claim",dev,nonce))["id"]==durable
        raw=json.dumps(result).encode()
        sig=sign(key,"command-result",dev,durable,hashlib.sha256(raw).hexdigest())
        assert store.complete(dev,durable,b64(raw),sig)["ok"]
        with store.registry.db() as db:assert db.execute("SELECT result FROM native_commands WHERE id=?",(durable,)).fetchone()[0] is None
        store._results[durable]=(store._results[durable][0],store.now()-1)
        assert client.command_status("poco-pad",durable)["state"]=="result_unavailable"
        deny(lambda:store.enqueue("poco-pad","termux_durable",termux_args,job_id=durable))
        print("DURABLE_TERMUX_NO_SERVER_PERSISTENCE_NO_REPLAY_PASS")
    print("NATIVE_CONTROL_BOUNDS_PASS")
if __name__=="__main__":main()
