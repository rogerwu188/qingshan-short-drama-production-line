"""0899 E22 S6: an H3 SCENE_CHUNK may carry one audio reference per speaker (up to 3).

The submitter used to reject >= 3 audio references for every model ("Giggle accepts fewer
than 3"), even on the HopsAPI route whose omni window allows hopsapi.MAX_AUDIOS (3)."""
import unittest
from unittest import mock

from tools import submit_giggle_video_manifest_v2 as submit
from tools.h3_scene_chunk import MAX_SPEAKERS_PER_CHUNK

hopsapi = submit.hopsapi  # the module object the submitter actually calls


def _route(provider):
    return mock.patch.object(hopsapi, "video_provider", return_value=provider)


class AudioReferenceProviderLimitTests(unittest.TestCase):
    def test_hopsapi_h3_admits_one_reference_per_scene_chunk_speaker(self):
        task = {"task_key": "E22-VU-003", "model": "MiniMax-H3"}
        self.assertLessEqual(MAX_SPEAKERS_PER_CHUNK, hopsapi.MAX_AUDIOS)
        with _route(hopsapi.PROVIDER_HOPSAPI):
            self.assertIsNone(submit.audio_reference_limit_failure(task, MAX_SPEAKERS_PER_CHUNK))
            self.assertIn("HOPSAPI_OMNI_TOO_MANY_AUDIOS",
                          submit.audio_reference_limit_failure(task, hopsapi.MAX_AUDIOS + 1))

    def test_giggle_route_keeps_fewer_than_three(self):
        with _route(hopsapi.PROVIDER_GIGGLE):
            h3 = {"task_key": "E22-VU-003", "model": "MiniMax-H3"}
            self.assertIsNone(submit.audio_reference_limit_failure(h3, 2))
            self.assertIn("fewer than 3", submit.audio_reference_limit_failure(h3, 3))
        with _route(hopsapi.PROVIDER_HOPSAPI):
            sd2 = {"task_key": "E22-VU-004", "model": "seedance-2.0-pro"}
            self.assertIn("fewer than 3", submit.audio_reference_limit_failure(sd2, 3))


if __name__ == "__main__":
    unittest.main()
