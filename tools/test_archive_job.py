"""Bound the dormant reusable-workflow seam without contacting GitHub."""

from pathlib import Path
import tempfile
import unittest
import json

import archive_job
from archived_source import SourceError
import pin_archive_workflow


ROOT = Path(__file__).resolve().parents[1]
SHA = "1" * 40


class ArchiveJob(unittest.TestCase):
    def test_only_original_dispatch_data_is_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory, "event")
            record = {"id": 5, "game": "fixture", "sha512": "a"*128}
            payload = dict(inputs=dict(release=json.dumps(record), archived_source_bytes="110000000"),
                           arbitrary_caller_input="ignored")
            path.write_text(json.dumps(payload), encoding="utf-8")
            self.assertEqual(archive_job.dispatch_event(path),(json.dumps(record),"110000000"))
            for fields in [
                dict(payload["inputs"], restore_legacy_icons=True), dict(payload["inputs"], archived_source_bytes=""),
                dict(payload["inputs"], release=json.dumps(dict(record,kind="listing"))),
                dict(payload["inputs"], release=json.dumps(dict(record,sha512="Z"*128))),
                "not-an-object",
            ]:
                path.write_text(json.dumps(dict(inputs=fields)), encoding="utf-8")
                with self.assertRaises((SourceError, ValueError)):
                    archive_job.dispatch_event(path)

    def test_state_data_rejects_symlink_before_following(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            good, state = root/"trusted", root/"caller"
            good.mkdir()
            state.mkdir()
            (state/"reviewed-releases.json").write_text('{"game":{"id":12}}')
            (state/"reviewed-listings.json").write_text("{}")
            archive_job.copy_registries(state,good)
            self.assertEqual(json.loads((good/"reviewed-releases.json").read_text()),{"game":{"id":12}})
            (state/"reviewed-releases.json").unlink()
            (state/"reviewed-releases.json").symlink_to(state/"reviewed-listings.json")
            with self.assertRaisesRegex(SourceError,"regular file"):
                archive_job.copy_registries(state,good)

    def test_immutable_overlay_keeps_only_one_deploying_builder(self):
        original=(ROOT/".github/workflows/publish.yml").read_text()
        result=pin_archive_workflow.pinned_caller(original,SHA)
        legacy=result[result.index("  build:"):result.index("  archive:")]
        uploader=result[result.index("  archive:"):result.index("  deploy:")]
        deploy=result[result.index("  deploy:"):]
        self.assertIn("|| inputs.archived_source_bytes == ''",legacy)
        self.assertNotIn("id-token",legacy)
        self.assertNotIn("ARCLET_STORE_ARCHIVED_SOURCE_BYTES",legacy)
        self.assertIn("restore_legacy_icons",legacy)
        self.assertIn("mode=\"",legacy)
        self.assertIn(f"publish-archived.yml@{SHA}",uploader)
        self.assertIn("id-token: write",uploader)
        self.assertNotIn("secrets: inherit",uploader)
        self.assertNotIn("with:",uploader)
        self.assertIn("needs: [build, archive]",deploy)
        self.assertIn("needs.build.result == 'success' && needs.archive.result == 'skipped'",deploy)
        self.assertIn("needs.build.result == 'skipped' && needs.archive.result == 'success'",deploy)
        refreshed="2"*40
        self.assertEqual(pin_archive_workflow.pinned_caller(result,refreshed), result.replace(SHA,refreshed))
        for ref in ("main","refs/heads/main",SHA[:7],"0"*40):
            with self.assertRaisesRegex(ValueError,"full commit"):
                pin_archive_workflow.pinned_caller(original,ref)

    def test_dormant_workflow_uses_called_job_identity_and_no_unpinned_actions(self):
        workflow=(ROOT/".github/workflows/publish-archived.yml").read_text()
        self.assertIn("  workflow_call:\n    secrets:",workflow)
        self.assertNotIn("  workflow_dispatch:",workflow)
        self.assertNotIn("    inputs:",workflow)
        self.assertIn("ref: ${{ job.workflow_sha }}",workflow)
        self.assertIn("ref: ${{ github.sha }}\n          sparse-checkout:",workflow)
        self.assertNotIn("secrets: inherit",workflow)
        for line in workflow.splitlines():
            if "uses: " in line:
                self.assertRegex(line, r"@([a-f0-9]{40})$")
        self.assertNotIn("platformio",workflow.lower())
        self.assertIn('path: ${{ runner.temp }}/artifact.tar',workflow)


if __name__ == "__main__":
    unittest.main()
