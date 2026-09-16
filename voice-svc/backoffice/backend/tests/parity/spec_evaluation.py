"""Specs: ab-cli, ab-run, ab-tts (validation + prepare), fish-tts buildAuditionRequest."""

from typing import Any

from app.domain.voice import ab_cli, blind_ab, recipe
from app.domain.voice._js import UNDEFINED

from .golden import Spec, _Ctx, compare, error_problems, kwargs_of, named, positional, with_options


def _plain(values: list[Any]) -> list[Any]:
    return [None if value is UNDEFINED else value for value in values]


def _caller(inp: dict[str, Any]) -> Any:
    return recipe.create_ab_tts_preparer(**kwargs_of(inp["options"]))


def _caller_check(case: dict[str, Any], result: Any, exc: BaseException | None) -> list[str]:
    if "error" in case:
        return error_problems(case["error"], exc)
    if exc is not None:
        return [f"unexpected {exc!r}"]
    problems = compare(
        case["output"]["recipe_version"], result.recipe_version, "recipe_version", _Ctx(None, str)
    )
    # JS methods were [recipe_version, prepare, send]; `send` is the Task 4b HTTP client.
    if not callable(getattr(result, "prepare", None)):
        problems.append("prepare() missing")
    return problems


FILES = {
    "voice-lab-evaluation/ab-cli.json": {
        "functions": {
            "parseRouterCli": Spec(positional(ab_cli.parse_router_cli)),
            "numberOption": Spec(with_options(ab_cli.number_option, 5)),
            "usageText": Spec(named(ab_cli.usage_text)),
        },
    },
    "voice-lab-evaluation/ab-run.json": {
        "functions": {
            "chooseBlindMapping": Spec(lambda inp: blind_ab.choose_blind_mapping(inp["random"])),
            "chooseBlindMappings": Spec(
                lambda inp: blind_ab.choose_blind_mappings(
                    *_plain(inp["args"]), random=inp["random"]
                )
            ),
            "buildGenerationJobs": Spec(positional(blind_ab.build_generation_jobs)),
            "evaluationCsv": Spec(positional(blind_ab.evaluation_csv)),
        },
    },
    "voice-lab-evaluation/ab-tts.json": {
        "functions": {
            "createTtsCaller": Spec(_caller, check=_caller_check),
            "createTtsCaller.prepare": Spec(
                lambda inp: _caller(inp).prepare(**kwargs_of(inp["call"]))
            ),
        },
    },
    "backoffice-backend/fish-tts.json": {
        "functions": {"buildAuditionRequest": Spec(named(recipe.build_audition_request))},
    },
}
