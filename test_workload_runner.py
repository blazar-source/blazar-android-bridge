"""Real Linux workload runner integration; all files/processes are temporary."""
import os, sys, json, time, subprocess, tempfile, hashlib, shutil, gzip, base64
from pathlib import Path
from control_contract import args_for, result_for
ROOT=Path(__file__).resolve().parent
RUNNER=ROOT/"agent/assets/workload_runner.py"
NS="a"*43
DEFAULTS=dict(profile_id="",job_id="",executable="",sha256="",cwd="",mode="",argv=[],extra_args=[],allow_extra_args=False,single_instance=False,timeout_seconds=0,replace=False,artifact_paths=[],stdout_offset=0,stderr_offset=0,category="",after="",limit=10)
BOOTSTRAP="import sys,base64,gzip; s=None; n=int(sys.argv[2]); q=base64.b64decode(''.join(sys.argv[3:3+n])).decode('utf-8'); s=gzip.decompress(base64.b64decode(''.join(sys.argv[3+n:]))).decode('utf-8'); sys.argv=[sys.argv[0],sys.argv[1],q]; exec(compile(s,'blazar-workloads','exec'),{'__name__':'__main__','_SOURCE':s})"
def chunks(s):return [s[i:i+4000] for i in range(0,len(s),4000)]
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
    with tempfile.TemporaryDirectory(prefix="blazar-workload-fixture-") as t:
        home=Path(t)
        env=dict(os.environ,HOME=t)
        def run(action,**kw):
            q={**DEFAULTS,"action":action,**kw}
            args_for("workload",q)
            request=chunks(base64.b64encode(json.dumps(q).encode()).decode())
            source=chunks(base64.b64encode(gzip.compress(RUNNER.read_bytes())).decode())
            r=subprocess.run([sys.executable,"-c",BOOTSTRAP,NS,str(len(request)),*request,*source],env=env,capture_output=True,text=True,timeout=15,check=True)
            result=json.loads(r.stdout)
            result_for("workload",result)
            return result
        def wait(jid,states,seconds=12):
            end=time.monotonic()+seconds
            while time.monotonic()<end:
                r=run("status",job_id=jid)["job"]
                if r["state"] in states:return r
                time.sleep(.15)
            raise AssertionError(("not observed",r))
        prog=home/"test.py"
        prog.write_text("import sys,time,pathlib\nprint('hello '+sys.argv[1],flush=True)\nprint('stderr',file=sys.stderr,flush=True)\ntime.sleep(float(sys.argv[2]))\npathlib.Path('artifact.txt').write_text(sys.argv[1])\n",encoding="utf-8")
        profile=dict(profile_id="fixture",executable=str(prog),sha256=digest(prog),cwd=t,mode="python",argv=["workload"],allow_extra_args=True,single_instance=True,artifact_paths=["artifact.txt"])
        assert run("register",**profile)["state"]=="registered"
        assert run("register",**profile)["state"]=="registered"
        assert run("register",**{**profile,"argv":["changed"]})["reason"]=="profile_conflict"
        assert run("profile",profile_id="fixture")["profile"]["sha256"]==digest(prog)
        assert run("list",category="profiles",limit=1)["items"][0]["profile_id"]=="fixture"
        j="1"*32
        assert run("start",profile_id="fixture",job_id=j,extra_args=["2"])["state"]=="job"
        first=wait(j,{"running"})
        again=run("start",profile_id="fixture",job_id=j,extra_args=["2"])["job"]
        assert again["worker"]==first["worker"] and again["created_at"]==first["created_at"]
        assert run("start",profile_id="fixture",job_id=j,extra_args=["3"])["reason"]=="job_id_conflict"
        assert run("start",profile_id="fixture",job_id="2"*32,extra_args=["1"])["reason"]=="instance_active_or_uncertain"
        done=wait(j,{"completed"})
        assert done["exit_code"]==0 and done["artifacts"][0]["sha256"]==digest(home/"artifact.txt")
        logs=run("logs",job_id=j)
        assert base64.b64decode(logs["stdout"]["data"])==b"hello workload\n"
        assert base64.b64decode(logs["stderr"]["data"])==b"stderr\n"
        assert run("logs",job_id=j,stdout_offset=3)["stdout"]["offset"]==len(b"hello workload\n")
        print("REGISTERED_PYTHON_LONG_JOB_LOGS_ARTIFACT_IDEMPOTENCE_PASS")
        j2="3"*32
        run("start",profile_id="fixture",job_id=j2,extra_args=["60"])
        wait(j2,{"running"})
        run("cancel",job_id=j2)
        assert wait(j2,{"cancelled"})["exit_code"] is not None
        print("WORKLOAD_CANCEL_PASS")
        # No shell: a real executable with a fixed argv and an optional deadline.
        binary=home/"echo"
        shutil.copy2(shutil.which("echo") or "/bin/echo",binary)
        binary.chmod(0o700)
        p=dict(profile_id="native",executable=str(binary),sha256=digest(binary),cwd=t,mode="direct",argv=["native-fixture"])
        assert run("register",**p)["state"]=="registered"
        j3="4"*32
        assert run("start",profile_id="native",job_id=j3,extra_args=["not-approved"])["reason"]=="extra_args_not_registered"
        run("start",profile_id="native",job_id=j3)
        assert wait(j3,{"completed"})["exit_code"]==0
        assert b"native-fixture" in base64.b64decode(run("logs",job_id=j3)["stdout"]["data"])
        binary.write_bytes(b"modified")
        assert run("start",profile_id="native",job_id="5"*32)["reason"]=="digest_mismatch"
        shutil.copy2(shutil.which("echo") or "/bin/echo",binary)
        binary.chmod(0o700)
        assert run("register",**{**p,"sha256":digest(binary),"argv":["updated"],"replace":True})["profile"]["argv"]==["updated"]
        assert run("revoke",profile_id="native")["existed"]
        assert run("start",profile_id="native",job_id="6"*32)["reason"]=="profile_not_found"
        print("NATIVE_BINARY_HASH_REVALIDATION_AND_REVOCATION_PASS")
        # Simulate persisted unknown state without starting or killing an unrelated process.
        record=home/".blazar-workloads-v1"/NS/"jobs"/("7"*32)
        record.mkdir()
        original=json.loads((home/".blazar-workloads-v1"/NS/"jobs"/j/"receipt.json").read_text())
        original.update(job_id="7"*32,state="running",worker=None,process=None,exit_code=None,finished_at=None)
        (record/"receipt.json").write_text(json.dumps(original))
        assert run("status",job_id="7"*32)["job"]["state"]=="uncertain"
        assert run("start",profile_id="fixture",job_id="7"*32,extra_args=["2"])["job"]["state"]=="uncertain"
        assert run("acknowledge",job_id="7"*32)["job"]["state"]=="abandoned"
        assert run("start",profile_id="fixture",job_id="7"*32,extra_args=["2"])["job"]["state"]=="abandoned"
        assert run("list",category="jobs",limit=2)["next_after"]
        print("UNKNOWN_NO_REPLAY_EXPLICIT_ACKNOWLEDGE_AND_PAGING_PASS")
        # Python timeout is a profile choice; default unlimited.
        p2={**profile,"profile_id":"deadline","timeout_seconds":1}
        run("register",**p2)
        j4="8"*32
        run("start",profile_id="deadline",job_id=j4,extra_args=["30"])
        assert wait(j4,{"failed"})["reason"]=="timeout"
        print("WORKLOAD_EXPLICIT_TIMEOUT_PASS")
        parallel={**profile,"profile_id":"parallel","single_instance":False}
        run("register",**parallel)
        a,b="9"*32,"a"*32
        run("start",profile_id="parallel",job_id=a,extra_args=["60"])
        run("start",profile_id="parallel",job_id=b,extra_args=["60"])
        first,second=wait(a,{"running"}),wait(b,{"running"})
        assert first["process"]["pid"]!=second["process"]["pid"]
        run("cancel",job_id=a);run("cancel",job_id=b)
        wait(a,{"cancelled"});wait(b,{"cancelled"})
        print("INDEPENDENT_PARALLEL_WORKLOADS_PASS")
        print("WORKLOAD_LINUX_E2E_PASS")
if __name__=="__main__":main()
