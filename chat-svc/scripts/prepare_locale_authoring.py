"""명시한 data tree와 플랫폼 원장으로 검증된 locale workspace 요청을 만든다.

DB·네트워크에 연결하지 않는다. 출력은 기존 PUT bundle API의 요청 본문이다.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.domain.authoring import AuthoringLedger  # noqa: E402
from app.services.canonical_content import SUPPORTED_CONTENT_LOCALES  # noqa: E402
from app.services.validation import validate_snapshot  # noqa: E402
from scripts.import_git_authoring import (  # noqa: E402
    DEFAULT_MODEL_CONFIG_REVISIONS,
    CanonicalGitCompiler,
    ImportSourceInvalid,
    _initial_revision,
)


class LocaleSource:
    """revision namespace를 자산 종류별로 유지하며 원문을 변형하지 않는다."""

    def __init__(self, data_dir: Path):
        self.definitions = {}
        for kind, directory, field in (
            ("persona", "personas", "revision"),
            ("quest", "quests", "questRevision"),
            ("chapter_definition", "chapter_definitions", "chapterRevision"),
            ("relationship_profile", "relationship_profiles", "revision"),
            ("chapter_asset", "chapters", "chapterAssetId"),
            ("split_prompt_bundle", "split_prompt_bundles", "splitPromptBundleRevision"),
            ("prompt_frame", "prompt_frames", "promptFrameRevision"),
            ("model_config", "models", "configVersion"),
        ):
            for path in (data_dir / directory).rglob("*.json"):
                body = json.loads(path.read_text(encoding="utf-8"))
                key = kind, body[field]
                if key in self.definitions:
                    raise ImportSourceInvalid("duplicate typed asset revision")
                self.definitions[key] = body

    def definition(self, kind, revision):
        try:
            return self.definitions[kind, revision]
        except KeyError:
            raise ImportSourceInvalid(f"missing {kind} revision") from None


def prepare(data_dir: Path, locale: str, ledger: AuthoringLedger, workspace_version: int):
    source = LocaleSource(data_dir)
    manifest = json.loads((data_dir / "pointers/content-pointers-v2.json").read_text())
    if manifest.get("schemaVersion") != "content-pointer-manifest-v2":
        raise ImportSourceInvalid("a v2 pointer manifest is required")
    matches = [
        p
        for p in manifest["pointers"]
        if p.get("kind") == "quest"
        and p.get("state") == "ACTIVE"
        and p.get("locale", "ko") == locale
        and p.get("key") == str(ledger.character_uid)
    ]
    if len(matches) != 1:
        raise ImportSourceInvalid("exactly one active character/locale quest is required")
    quest = source.definition("quest", matches[0]["revision"])
    compiler = CanonicalGitCompiler(DEFAULT_MODEL_CONFIG_REVISIONS)
    documents = compiler._documents(source, quest)
    candidate = _initial_revision(documents, ledger)
    validate_snapshot(candidate, ledger)
    return {
        "expectedWorkspaceVersion": workspace_version,
        "documents": [
            {"documentType": d.key.document_type, "documentKey": d.key.document_key, "body": d.body}
            for d in documents
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--locale", choices=sorted(SUPPORTED_CONTENT_LOCALES), required=True)
    parser.add_argument("--ledger-file", type=Path, required=True)
    parser.add_argument("--workspace-version", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.workspace_version < 1:
            raise ImportSourceInvalid("workspace version must be positive")
        ledger_body = json.loads(args.ledger_file.read_text(encoding="utf-8"))
        ledger = AuthoringLedger.from_json(ledger_body.get("ledgerSnapshot", ledger_body))
        body = prepare(args.data_dir, args.locale, ledger, args.workspace_version)
    except (OSError, KeyError, TypeError, ValueError, ImportSourceInvalid):
        parser.exit(1, "locale authoring preparation failed; no workspace was changed\n")
    # 기존 파일을 덮어쓰지 않는다. workspace에는 별도 CAS PUT이 필요하다.
    with args.output.open("x", encoding="utf-8") as output:
        output.write(json.dumps(body, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
