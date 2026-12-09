"""Regression tests for bounded live job history and durable archival."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from openremote_agent.jobs import Jobs, JobAdmissionError, atomic_json

class JobArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state=Path(self.temp.name)
        self.jobs=Jobs(self.state)
    def record(self,i,finished=True,key=None):
        path=self.jobs.root/f"{i:032x}"
        path.mkdir(mode=0o700)
        atomic_json(path/"meta.json",{"job_id":path.name,"worker_pid":-1,"worker_start_ticks":"unreachable","started_at":i,"timeout_seconds":10,"task_label":"test","idempotency_hash":key})
        if finished:
            atomic_json(path/"result.json",{"status":"completed","exit_code":0})
        (path/"stdout.log").write_text(f"result {i}")
        return path
    def test_retention_and_lookup(self):
        rows=[self.record(i) for i in range(1,7)]
        unfinished=self.record(7,False)
        checkpoints=self.state/"checkpoints";checkpoints.mkdir(mode=0o700)
        atomic_json(checkpoints/"keep.json",{"job_id":rows[0].name})
        with self.jobs.coordinator.lock("jobs","admission"):
            retained=self.jobs._archive_finished([*rows,unfinished],3)
        self.assertEqual(len(retained),3)
        self.assertTrue(rows[0].exists())
        self.assertTrue(unfinished.exists())
        self.assertFalse(rows[1].exists())
        self.assertEqual(self.jobs.status(rows[1].name)["status"],"completed")
        self.assertEqual(self.jobs.output(rows[1].name)["text"],"result 2")
        self.assertFalse(self.jobs.cancel(rows[1].name)["signal_sent"])
    def test_legacy_batch(self):
        p=self.record(1)
        b=self.state/"jobs-archive"/"20261209T131423Z"
        b.mkdir(parents=True,mode=0o700);b.parent.chmod(0o700)
        p.rename(b/p.name)
        self.assertEqual(self.jobs.status(p.name)["exit_code"],0)
    def test_archive_collision_and_unexpected_file(self):
        p=self.record(1);q=self.record(2)
        (p/"unexpected").write_text("keep")
        b=self.state/"jobs-archive";b.mkdir(mode=0o700)
        (b/q.name).mkdir(mode=0o700)
        with self.jobs.coordinator.lock("jobs","admission"):
            retained=self.jobs._archive_finished([p,q],0)
        self.assertEqual(len(retained),2)
        self.assertTrue(p.exists() and q.exists())
    def test_bad_checkpoint_fails_closed(self):
        p=self.record(1)
        c=self.state/"checkpoints";c.mkdir(mode=0o700)
        (c/"invalid.json").write_text("{")
        with self.assertRaisesRegex(JobAdmissionError,"Unreadable checkpoint"):
            with self.jobs.coordinator.lock("jobs","admission"):
                self.jobs._archive_finished([p],0)
        self.assertTrue(p.exists())
    def test_start_archives_and_reuses_archived_job(self):
        import hashlib,json,time
        argv=["/usr/bin/true"];label="test";key="archive-replay-1"
        p=self.record(1,key=hashlib.sha256(key.encode()).hexdigest())
        m=self.jobs._load(p/"meta.json")
        m["request_fingerprint"]=hashlib.sha256(json.dumps([argv,str(self.state),10,label],separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
        atomic_json(p/"meta.json",m)
        self.record(2);self.record(3)
        with patch("openremote_agent.jobs.ARCHIVE_HIGH_WATER",3),patch("openremote_agent.jobs.ARCHIVE_TARGET",1):
            new=self.jobs.start(argv,str(self.state),10,task_label="new",idempotency_key="archive-new-1")
        self.assertFalse(p.exists())
        replay=self.jobs.start(argv,str(self.state),10,task_label=label,idempotency_key=key)
        self.assertTrue(replay["reused"]);self.assertEqual(replay["job_id"],p.name)
        with self.assertRaisesRegex(JobAdmissionError,"different command"):
            self.jobs.start(argv,str(self.state),10,task_label="different",idempotency_key=key)
        for _ in range(100):
            if self.jobs.status(new["job_id"])["status"] not in ("running","starting"):break
            time.sleep(.02)
        self.assertEqual(self.jobs.status(new["job_id"])["exit_code"],0)
    def test_engine_preserves_specific_error(self):
        from openremote_agent.config import Config
        from openremote_agent.engine import Agent
        root=self.state/"agent-root"
        state=self.state/"agent-state"
        a=Agent(Config("test",root,state,role="admin",ad_hoc_enabled=True))
        try:
            with self.assertRaisesRegex(ValueError,"Task label"):
                a.start_job(["/usr/bin/true"],timeout_seconds=10,task_label="x"*65)
        finally:
            a.close()
    def test_no_candidates_keeps_history_limit(self):
        p=self.record(1,False);q=self.record(2,False)
        with patch("openremote_agent.jobs.MAX_STORED_JOBS",2):
            with self.assertRaisesRegex(JobAdmissionError,"Job history is full"):
                self.jobs.start(["/usr/bin/true"],str(self.state),10)
        self.assertTrue(p.exists() and q.exists())

    def test_invalid_args_are_actionable(self):
        with self.assertRaisesRegex(JobAdmissionError,"absolute executable"):
            self.jobs.start(["true"],str(self.state),10)
        with self.assertRaisesRegex(JobAdmissionError,"Task label"):
            self.jobs.start(["/usr/bin/true"],str(self.state),10,task_label="x"*65)

if __name__=="__main__":unittest.main()
