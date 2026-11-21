import json,tempfile,unittest
from pathlib import Path
from tools import submit_giggle_video_manifest_v2 as video

class TerminalVideoReentry(unittest.TestCase):
 def test_new_empty_window_never_overwrites_existing_task_state(self):
  for state in ['TERMINAL_FAILED_REFUNDED','SUBMITTED_TASK_ID_BOUND','CHARGE_STATE_UNRESOLVED_BATCH']:
   with self.subTest(state=state),tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/'tx.json';p.write_text(json.dumps({'task_id':'prior-task','state':state,'credit_evidence':{'sha256':'original'}}));before=p.read_bytes()
    failures=[{'transaction':str(p),'error':'blocked by transaction state '+state}]
    video.classify_failures(failures,0,0,Path(tmp))
    self.assertEqual(p.read_bytes(),before)
    self.assertEqual(failures[0]['prior_transaction_state'],state)
