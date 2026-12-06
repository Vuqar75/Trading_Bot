import json,os,sqlite3,tempfile,unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from cryptography.exceptions import InvalidTag
from research.adaptive_budget_resilience import APP_ID,backup
from research.adaptive_regular_backup import BUDGET_ENVELOPE,pack,run,unseal,verify_plain,transfer
class RegularBackupTests(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.p=Path(self.t.name)
  for name in ('interactive-once.lock','approved-followup-once.lock','adaptive-next-once.lock'):(self.p/name).write_text('lock')
  (self.p/'server-owner.json').write_text(json.dumps({'role':'ACTIVE_SERVER','migration_id':'test'}))
  with closing(sqlite3.connect(self.p/'experiment-budget.db')) as db:
   db.execute(f'pragma application_id={APP_ID}');db.execute('create table api_attempts(request_id text primary key,reserved_micro_usd integer,created_at real,result_json text)');db.execute("insert into api_attempts values('x',7806,1,NULL)");db.commit()
 def test_archive_restores_and_failed_transfer_is_rejected(self):
  folder,m=backup(self.p);raw=pack(folder,self.p);self.assertEqual(verify_plain(raw),m)
  self.assertTrue(transfer(b'encrypted',m,lambda n,b:b)[0].startswith('paper-backups/daily/adaptive-ai-budget/regular/'))
  with self.assertRaisesRegex(ValueError,'readback'):transfer(b'encrypted',m,lambda n,b:b'corrupt')
 def test_uncommitted_concurrent_write_not_in_archive(self):
  db=sqlite3.connect(self.p/'experiment-budget.db');db.execute("insert into api_attempts values('pending',100,2,NULL)")
  try:folder,m=backup(self.p);self.assertEqual(verify_plain(pack(folder,self.p))['attempts'],1)
  finally:db.rollback();db.close()
 def test_corrupt_archive_rejected(self):
  folder,_=backup(self.p);raw=pack(folder,self.p)
  with self.assertRaises(Exception):verify_plain(raw[:20])
 def test_large_archive_wraps_only_the_data_key_and_restores(self):
  with closing(sqlite3.connect(self.p/'experiment-budget.db')) as db:
   db.execute('create table large_payload (payload blob)')
   db.execute('insert into large_payload values (?)',(os.urandom(1_200_000),))
   db.commit()
  def host(action,data):
   if action=='encrypt':
    self.assertEqual(len(data),32)
    return b'wrapped:'+data
   self.assertTrue(data.startswith(b'wrapped:'))
   return data[8:]
  received=[]
  def cloud(name,blob):
   self.assertTrue(blob.startswith(BUDGET_ENVELOPE))
   self.assertGreater(len(blob),1_048_576)
   received.append(blob)
   return bytes(blob)
  with patch('research.adaptive_regular_backup.host_credential',side_effect=host):
   result=run(self.p,self.p,transport=cloud)
   self.assertEqual((result['attempts'],result['reserved_micro_usd']),(1,7806))
   self.assertEqual(json.loads((self.p/'success.json').read_text()),result)
   blob=received[0]
   with self.assertRaises(InvalidTag):unseal(blob[:-1]+bytes([blob[-1]^1]))
   with self.assertRaisesRegex(ValueError,'envelope'):unseal(BUDGET_ENVELOPE+b'\x00')
 def test_legacy_archive_uses_host_decrypt(self):
  with patch('research.adaptive_regular_backup.host_credential',return_value=b'original') as host:
   self.assertEqual(unseal(b'legacy'),b'original')
   host.assert_called_once_with('decrypt',b'legacy')
