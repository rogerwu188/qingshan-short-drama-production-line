import copy
import json
import tempfile
import unittest
from pathlib import Path
from tools.frozen_episode_authoring import digest, load_frozen_authoring

class FrozenAuthoringTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'lock.json'
        self.old = {'episode':'E67','source_generation_contract_sha256':'contract',
                    'source_episode_global_space_map_sha256':'map',
                    'shots':[{'shot_id':'S1','duration_seconds':3},{'shot_id':'S2','duration_seconds':3}]}
        self.payload = {'editorial':self.old, 'grouping_spec':{'episode':'E67','groups':[
            {'unit_id':'VU1','editorial_shot_ids':['S1']}, {'unit_id':'VU2','editorial_shot_ids':['S2']}]}}
    def write(self):
        self.path.write_text(json.dumps({'payload':self.payload,'payload_sha256':digest(self.payload)}))
    def test_new_episode_unchanged(self):
        self.assertEqual(load_frozen_authoring(self.path,self.old),(self.old,None))
    def test_resume_retains_timing_and_partition(self):
        self.write()
        fresh=copy.deepcopy(self.old)
        fresh['shots'][0]['duration_seconds']=4
        editorial,spec=load_frozen_authoring(self.path,fresh)
        self.assertEqual(editorial['shots'][0]['duration_seconds'],3)
        self.assertEqual(len(spec['groups']),2)
    def test_changed_source_is_not_silently_reused(self):
        self.write()
        for key in ('episode','source_generation_contract_sha256','source_episode_global_space_map_sha256'):
            fresh=copy.deepcopy(self.old);fresh[key]='changed'
            with self.assertRaisesRegex(ValueError,'SOURCE_CHANGED'):
                load_frozen_authoring(self.path,fresh)
    def test_tampered_snapshot_rejected(self):
        self.write();obj=json.loads(self.path.read_text());obj['payload']['editorial']['shots'][0]['duration_seconds']=9
        self.path.write_text(json.dumps(obj))
        with self.assertRaisesRegex(ValueError,'HASH_MISMATCH'):
            load_frozen_authoring(self.path,self.old)
    def test_partition_must_cover_shots_once_in_order(self):
        self.payload['grouping_spec']['groups'][1]['editorial_shot_ids']=['S1']
        self.write()
        with self.assertRaisesRegex(ValueError,'PARTITION_INVALID'):
            load_frozen_authoring(self.path,self.old)
    def test_reordered_shots_rejected(self):
        self.write();fresh=copy.deepcopy(self.old);fresh['shots'].reverse()
        with self.assertRaisesRegex(ValueError,'SHOT_ORDER_CHANGED'):
            load_frozen_authoring(self.path,fresh)
