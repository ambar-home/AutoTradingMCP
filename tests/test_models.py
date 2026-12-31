"""Verify model selection and agent wiring without calling a model."""
import asyncio
import os
import runpy
import unittest
from unittest.mock import patch


class ModelSelectionTests(unittest.TestCase):
    def configure(self, model=None, mixed=False):
        self.enterContext(patch("dotenv.load_dotenv"))
        self.enterContext(patch.dict(os.environ, {"USE_MANY_MODELS": str(mixed)}))
        if model is None:
            os.environ.pop("OPENAI_MODEL", None)
        else:
            os.environ["OPENAI_MODEL"] = model
        return runpy.run_module("trading_floor")

    def test_missing_and_blank_use_nano(self):
        for model in (None, "   "):
            with self.subTest(model=model):
                floor = self.configure(model)
                self.assertEqual(floor["model_names"], ["gpt-5.4-nano"] * 4)
                self.assertEqual(floor["Trader"]("fixture").model_name, "gpt-5.4-nano")

    def test_override_reaches_dashboard_traders_and_research(self):
        floor = self.configure("  gpt-4.1-nano  ")
        from traders import get_researcher

        self.assertEqual(floor["short_model_names"], ["gpt-4.1-nano"] * 4)
        for trader in floor["create_traders"]():
            agent = asyncio.run(trader.create_agent([], []))
            researcher = asyncio.run(get_researcher([], trader.model_name))
            self.assertEqual(agent.model, "gpt-4.1-nano")
            self.assertEqual(researcher.model, agent.model)

    def test_mixed_mode_keeps_other_providers(self):
        floor = self.configure("gpt-5-nano", mixed=True)
        self.assertEqual(floor["model_names"][0], "gpt-5-nano")
        self.assertEqual(floor["short_model_names"][0], "gpt-5-nano")
        self.assertEqual(floor["model_names"][1:], [
            "deepseek-chat", "gemini-2.5-flash-preview-04-17", "grok-3-mini-beta",
        ])
