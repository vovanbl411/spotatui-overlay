import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).parents[1] / "scripts"))
import prepare_release as p

class PrepareTests(unittest.TestCase):
    def test_dry_run_does_not_clone_or_publish(self):
        with patch.dict(os.environ, {"GITHUB_SHA": "a"*40}), \
             patch.object(p, "verify_checkout"), patch.object(p.overlay_policy, "validate_overlay"), \
             patch.object(p, "accepted", return_value=("0.48.0", "0.49.0")), \
             patch.object(p, "resolve_tag", return_value="b"*40), \
             patch.object(p.subprocess, "run") as run:
            p.prepare("v0.50.0", "b"*40, True)
            run.assert_not_called()

    def test_moved_tag_stops_preparation(self):
        with patch.dict(os.environ, {"GITHUB_SHA": "a"*40}), \
             patch.object(p, "verify_checkout"), patch.object(p.overlay_policy, "validate_overlay"), \
             patch.object(p, "accepted", return_value=("0.48.0", "0.49.0")), \
             patch.object(p, "resolve_tag", return_value="c"*40), \
             patch.object(p.subprocess, "run") as run:
            with self.assertRaises(RuntimeError):
                p.prepare("v0.50.0", "b"*40, False)
            run.assert_not_called()
