import io
import json
import os
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from coffeeops import model
from coffeeops.calendar import intake as calendar
from coffeeops.config import load_environment
from coffeeops.studio import intake as studio


class ModelConfigurationTest(unittest.TestCase):
    def test_env_precedence_and_offline_default(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {"COFFEEOPS_MODEL": "existing"}, clear=True):
            path = Path(directory) / ".env"
            path.write_text("# example\nCOFFEEOPS_MODEL=file\nCOFFEEOPS_PORT='8765'\n", encoding="utf-8")
            load_environment(path)
            self.assertEqual(os.environ["COFFEEOPS_PORT"], "8765")
            self.assertEqual(os.environ["COFFEEOPS_MODEL"], "existing")

    def test_structured_model_contract(self):
        response = {"choices": [{"message": {"content": json.dumps({"question": "哪一天？"})}}]}
        with patch.dict(os.environ, {"COFFEEOPS_MODEL": "example"}, clear=True), patch.object(
                model, "urlopen", return_value=io.BytesIO(json.dumps(response).encode())) as call:
            parsed, mode = studio.parse(["林可请假"], ["林可"])
            self.assertEqual((mode, parsed["question"]), ("模型解析", "哪一天？"))
            request = call.call_args.args[0]
            body = json.loads(request.data)
            self.assertEqual(body["response_format"], {"type": "json_object"})
            self.assertEqual(body["messages"][-1]["content"], "林可请假")

    def test_calendar_local_fallback_on_provider_failure(self):
        with patch.dict(os.environ, {"COFFEEOPS_MODEL": "example"}, clear=True), patch.object(
                model, "urlopen", side_effect=TimeoutError):
            week = date(2030, 1, 7)
            parsed, mode = calendar.parse(["林可周一早班请假"], ["林可"], week, week)
            self.assertIn("本地解析", mode)
            self.assertEqual(parsed["leaves"][0]["date"], week.isoformat())
            with self.assertRaises(RuntimeError):
                calendar.parse(["不完整"], ["林可"], week, week)

