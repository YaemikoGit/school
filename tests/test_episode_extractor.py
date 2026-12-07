from pathlib import Path
import unittest

from src.parser.log_parser.assembler import assemble_messages
from src.parser.log_parser.episodes.episode_extractor import extract_candidate_episodes
from src.parser.log_parser.reader import iter_log_lines


ROOT = Path(__file__).resolve().parents[1]


class EpisodeExtractorTests(unittest.TestCase):
    def test_synthetic_log_produces_two_candidate_episodes(self):
        log_path = ROOT / "data" / "synthetic_logs" / "configuration_service.log"
        records = list(assemble_messages(iter_log_lines([log_path])))
        episodes = extract_candidate_episodes(records)
        self.assertEqual(len(episodes), 2)
        self.assertEqual([episode.trigger_count for episode in episodes], [3, 2])
        self.assertTrue(episodes[0].recovery_detected)
        self.assertFalse(episodes[1].recovery_detected)
        self.assertEqual(episodes[0].root_cause, "UNCONFIRMED")


if __name__ == "__main__":
    unittest.main()
