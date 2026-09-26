"""Constants shared by the pipeline entry point and its stages (no imports from either side)."""

# Script language of a run when neither --language nor state["language"] says otherwise.
# Every run before 2026-09-25 was Korean, so an old state without the field resumes as ko.
DEFAULT_SCRIPT_LANGUAGE = "ko"
