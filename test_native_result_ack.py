"""Signed acknowledgement tests. Disposable database and generated keys only."""
import hashlib
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from agent_pairing import Store,digest
from native_commands import CommandStore,RESULT_ACK_TTL
from test_native_commands import b64,sign

class ResultAckTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.registry=Store(Path(self.temp.name)/"fixture.sqlite3")
        self.clock=10000
        self.store=CommandStore(self.registry,lambda:self.clock)
        self.key,self.dev=self.enroll("fixture-pad")
        self.other_key,self.other=self.enroll("fixture-phone")
    def enroll(self,alias):
        key=ec.generate_private_key(ec.SECP256R1())
        pub=key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        code=self.registry.issue(alias)
        dev=self.registry.pair(code,b64(pub),sign(key,"pair",digest(code),hashlib.sha256(pub).hexdigest()))["device_id"]
        return key,dev
    def claim(self,job):
        nonce=self.store.challenge(self.dev)["nonce"]
        self.assertEqual(self.store.claim(self.dev,nonce,sign(self.key,"command-claim",self.dev,nonce))["id"],job)
    def allocate(self):
        job=self.store.enqueue("fixture-pad","file_write",{"path":"fixture.bin","offset":0,"data":"eA=="})
        self.claim(job)
        return job
    def envelope(self,job,obj=None,key=None,dev=None):
        raw=json.dumps({"written":1,"offset":1} if obj is None else obj,separators=(",",":")).encode()
        dev=self.dev if dev is None else dev
        return dev,job,b64(raw),sign(self.key if key is None else key,"command-result",dev,job,hashlib.sha256(raw).hexdigest())
    def test_exact_duplicate_and_conflict(self):
        job=self.allocate()
        body=self.envelope(job)
        self.assertEqual(self.store.complete(*body),{"ok":True})
        self.assertEqual(self.store.complete(*body),{"ok":True})
        with self.assertRaises(PermissionError):
            self.store.complete(*self.envelope(job,{"written":2,"offset":2}))
        with self.assertRaises(PermissionError):
            self.store.complete(*self.envelope(job,key=self.other_key))
        with self.assertRaises(PermissionError):
            self.store.complete(*self.envelope(job,key=self.other_key,dev=self.other))
        self.assertEqual(self.store.status("fixture-pad",job)["result"],{"written":1,"offset":1})
    def test_concurrent_ack(self):
        job=self.allocate(); body=self.envelope(job)
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(lambda _:self.store.complete(*body),range(2))),[{"ok":True}]*2)
        with self.registry.db() as c:
            self.assertEqual(c.execute("select count(*) from native_result_acks where id=?",(job,)).fetchone()[0],1)
    def test_restart_ack_without_payload_revival(self):
        job=self.allocate(); body=self.envelope(job)
        self.store.complete(*body)
        self.clock+=61
        self.store=CommandStore(self.registry,lambda:self.clock)
        self.assertEqual(self.store.status("fixture-pad",job)["state"],"result_unavailable")
        self.assertEqual(self.store.complete(*body),{"ok":True})
        self.assertEqual(self.store.status("fixture-pad",job)["state"],"result_unavailable")
        with self.registry.db() as c:
            self.assertIsNone(c.execute("select result from native_commands where id=?",(job,)).fetchone()[0])
            self.assertEqual(c.execute("select expires from native_result_acks where id=?",(job,)).fetchone()[0],10000+RESULT_ACK_TTL)
        self.clock=10000+RESULT_ACK_TTL
        with self.assertRaises(PermissionError):self.store.complete(*body)
        self.store.status("fixture-pad",job)
        with self.registry.db() as c:
            self.assertEqual(c.execute("select count(*) from native_result_acks").fetchone()[0],0)
    def test_no_late_completion_or_unclaimed_result(self):
        job=self.allocate();body=self.envelope(job);self.clock+=46
        self.assertEqual(self.store.status("fixture-pad",job)["state"],"unknown")
        with self.assertRaises(PermissionError):self.store.complete(*body)
        job=self.store.enqueue("fixture-pad","file_write",{"path":"fixture.bin","offset":0,"data":"eA=="})
        with self.assertRaises(PermissionError):self.store.complete(*self.envelope(job))
        self.assertEqual(self.store.status("fixture-pad",job)["state"],"queued")
    def test_revocation_and_legacy_no_digest(self):
        job=self.allocate();body=self.envelope(job);self.store.complete(*body)
        with self.registry.tx() as c:c.execute("delete from native_result_acks where id=?",(job,))
        with self.assertRaises(PermissionError):self.store.complete(*body)
        job=self.allocate();body=self.envelope(job);self.store.complete(*body)
        self.registry.revoke("fixture-pad")
        with self.assertRaises(PermissionError):self.store.complete(*body)
    def test_failed_result_validation_creates_no_ack(self):
        job=self.allocate()
        with self.assertRaises(ValueError):self.store.complete(*self.envelope(job,{"written":-1,"offset":1}))
        self.assertEqual(self.store.status("fixture-pad",job)["state"],"delivered")
        with self.registry.db() as c:self.assertEqual(c.execute("select count(*) from native_result_acks").fetchone()[0],0)

if __name__=="__main__":unittest.main(verbosity=2)
