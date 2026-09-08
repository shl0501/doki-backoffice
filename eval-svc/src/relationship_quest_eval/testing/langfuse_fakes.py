"""Recording test doubles for the Langfuse prompt/dataset/experiment client edge."""

from __future__ import annotations

import re
from types import SimpleNamespace


class NotFoundError(Exception):
    pass


class FakeChatPrompt:
    def __init__(self, **kwargs) -> None:
        self.name = kwargs["name"]
        self.version = kwargs.get("version", 1)
        self.prompt = kwargs["prompt"]
        self.labels = kwargs["labels"]
        self.config = kwargs["config"]

    def compile(self, **kwargs):
        result = []
        for message in self.prompt:
            if message.get("type") == "placeholder":
                result.extend(kwargs[message["name"]])
                continue
            content = re.sub(
                r"{{(\w+)}}",
                lambda match: str(kwargs[match.group(1)]),
                message["content"],
            )
            result.append({"role": message["role"], "content": content})
        return result


class FakeLangfusePromptClient:
    def __init__(self) -> None:
        self.by_name_and_label = {}
        self.create_calls = []
        self.flush_count = 0

    def get_prompt(self, name, **kwargs):
        key = (name, kwargs.get("label", "production"))
        try:
            return self.by_name_and_label[key]
        except KeyError as error:
            raise NotFoundError from error

    def create_prompt(self, **kwargs):
        self.create_calls.append(kwargs)
        prompt = FakeChatPrompt(version=len(self.create_calls), **kwargs)
        for label in kwargs["labels"]:
            self.by_name_and_label[(kwargs["name"], label)] = prompt
        return prompt

    def flush(self) -> None:
        self.flush_count += 1


class FakeLangfuseJourneyClient:
    """Recording double for the dataset/experiment edge; no network, no auth."""

    def __init__(self) -> None:
        self.dataset: SimpleNamespace | None = None
        self.items: list[SimpleNamespace] = []
        self.flush_count = 0
        self.experiments: list[dict[str, object]] = []
        self.created_datasets: list[dict[str, object]] = []

    def get_dataset(self, name: str):
        if self.dataset is None or self.dataset.name != name:
            raise NotFoundError(name)
        return self.dataset

    def create_dataset(self, **kwargs):
        self.created_datasets.append(dict(kwargs))
        self.dataset = SimpleNamespace(id="journey-dataset-1", items=self.items, **kwargs)
        return self.dataset

    def create_dataset_item(self, **kwargs):
        item = SimpleNamespace(status=SimpleNamespace(value="ACTIVE"), **kwargs)
        self.items.append(item)
        return item

    def create_prompt(self, **kwargs):  # pragma: no cover - must never run
        raise AssertionError("experiment execution must not create prompts")

    def get_prompt(self, *args, **kwargs):  # pragma: no cover - must never run
        raise AssertionError("experiment execution must not resolve prompts")

    def run_experiment(self, **kwargs):
        self.experiments.append(dict(kwargs))
        # Mirrors langfuse 4.14.2's real result contract:
        # .venv/lib/python3.12/site-packages/langfuse/experiment.py
        # ExperimentItemResult.__init__ (item, output, evaluations, trace_id,
        # dataset_run_id) and ExperimentResult.__init__ (run_name, item_results,
        # dataset_run_id, dataset_run_url). A raising task item is excluded from
        # item_results entirely — no per-item error field survives into the
        # returned result — exactly like
        # Langfuse._run_experiment_async
        # (.venv/lib/python3.12/site-packages/langfuse/_client/client.py,
        # asyncio.gather(..., return_exceptions=True), lines ~2832-2841).
        task = kwargs["task"]
        item_results: list[SimpleNamespace] = []
        for item in kwargs.get("data", []):
            try:
                task_output = task(item=item)
            except Exception:
                continue
            item_results.append(
                SimpleNamespace(
                    item=item,
                    output=task_output,
                    evaluations=[],
                    trace_id=None,
                    dataset_run_id=None,
                )
            )
        return SimpleNamespace(
            run_name=kwargs.get("run_name"),
            item_results=item_results,
            dataset_run_id=None,
            dataset_run_url=None,
        )

    def flush(self) -> None:
        self.flush_count += 1
