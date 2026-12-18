import sqlite3,time,unittest
from types import SimpleNamespace
from unittest.mock import patch
import subscribers as s

class Subscriptions(unittest.TestCase):
 def setUp(self):
  self.db=sqlite3.connect(':memory:');self.state=SimpleNamespace(db=self.db)
  self.db.executescript("CREATE TABLE outbox(id TEXT PRIMARY KEY,text TEXT,status TEXT); CREATE TABLE timing(id TEXT,received REAL,ready REAL);")
  s.init(self.db);self.seq=0
 def message(self,chat,text,private=True,date=None):
  self.seq+=1
  with self.db:s.handle(self.db,{'update_id':self.seq,'message':{'date':date or time.time()+1,'chat':{'id':chat,'type':'private' if private else 'group'},'from':{'id':chat,'first_name':'Test'},'text':text}},'1')
 def status(self):return self.db.execute('SELECT status FROM subscribers WHERE chat="2"').fetchone()[0]
 def report(self,rid,status='sent'):
  with self.db:
   self.db.execute('INSERT INTO outbox VALUES (?,?,?)',(rid,'test',status));self.db.execute('INSERT INTO timing VALUES (?,?,?)',(rid,time.time(),time.time()))
 def approve(self):self.message(2,'/start');self.message(1,'/approve 2')
 def test_requires_owner(self):
  self.message(2,'/start');self.message(3,'/approve 2');self.message(1,'/approve 2',False)
  self.assertEqual(self.status(),'pending');self.message(1,'/approve 2');self.assertEqual(self.status(),'active')
 def test_no_history_or_unsent(self):
  self.report('old');self.approve();self.report('new');self.report('unsent','pending');s.fanout(self.db)
  self.assertEqual(self.db.execute('SELECT report FROM subscriber_messages WHERE report IS NOT NULL').fetchall(),[('new',)])
 def test_no_duplicate_after_repeat(self):
  self.approve();self.report('new');s.fanout(self.db);s.fanout(self.db)
  self.assertEqual(self.db.execute('SELECT count(*) FROM subscriber_messages WHERE report IS NOT NULL').fetchone()[0],1)
 def test_repeat_start_does_not_reset(self):
  self.approve();self.message(2,'/start');self.assertEqual(self.status(),'active')
 def test_stop_cancels_and_reapproval_skips_backlog(self):
  self.approve();self.report('first');s.fanout(self.db);self.message(2,'/stop')
  self.assertEqual(self.status(),'stopped');self.assertEqual(self.db.execute("SELECT status FROM subscriber_messages WHERE report='first'").fetchone()[0],'cancelled')
  self.report('gap');self.message(2,'/start');self.message(1,'/approve 2');s.fanout(self.db)
  self.assertFalse(self.db.execute("SELECT 1 FROM subscriber_messages WHERE report='gap'").fetchone())
 def test_historical_approval_ignored(self):
  self.message(2,'/start');self.message(1,'/approve 2',date=1);self.assertEqual(self.status(),'pending')
 def test_delivery_receipt_retry_and_owner_isolation(self):
  self.approve();self.db.execute("DELETE FROM subscriber_messages");self.db.commit();self.report('new')
  with patch.object(s,'api',return_value={'ok':False,'error_code':429,'parameters':{'retry_after':90}}):s.deliver(self.state,'fake','1')
  self.assertEqual(self.db.execute("SELECT status FROM outbox").fetchone()[0],'sent')
  self.assertEqual(self.db.execute("SELECT status FROM subscriber_messages").fetchone()[0],'pending')
  self.db.execute('UPDATE subscriber_messages SET due=0');self.db.commit()
  with patch.object(s,'api',return_value={'ok':True,'result':{'message_id':9}}) as api:
   s.deliver(self.state,'fake','1');s.deliver(self.state,'fake','1');self.assertEqual(api.call_count,1)
  self.assertEqual(self.db.execute('SELECT message_id FROM subscriber_messages').fetchone()[0],9)
 def test_blocked_does_not_block_others(self):
  self.approve();self.db.execute('DELETE FROM subscriber_messages');self.db.commit();self.report('new')
  with patch.object(s,'api',return_value={'ok':False,'error_code':403}):s.deliver(self.state,'fake','1')
  self.assertEqual(self.status(),'blocked');self.assertEqual(self.db.execute('SELECT status FROM outbox').fetchone()[0],'sent')
 def test_poll_cursor_persists(self):
  update={'update_id':100,'message':{'chat':{'id':2,'type':'private'},'from':{'id':2},'text':'/start'}}
  with patch.object(s,'api',return_value={'ok':True,'result':[update]}):s.poll(self.state,'fake','1')
  with patch.object(s,'api',return_value={'ok':True,'result':[]}) as api:s.poll(self.state,'fake','1');self.assertEqual(api.call_args.args[2]['offset'],101)
 def test_channel_creator_only(self):
  with patch.object(s,'api',return_value={'ok':True,'result':[{'status':'administrator','user':{'id':8}},{'status':'creator','user':{'id':1}}]}):
   self.assertEqual(s.resolve_owner('fake','@existing_channel'),'1')
  with patch.object(s,'api',return_value={'ok':False,'error_code':403}):
   self.assertIsNone(s.resolve_owner('fake','-100123'))
 def test_remove(self):
  self.approve();self.message(1,'/remove 2');self.assertEqual(self.status(),'rejected')

if __name__=='__main__':unittest.main()
