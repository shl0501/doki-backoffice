import json
import logging
import sys


_OPERATIONAL_FIELDS = (
    "admitted",
    "character_id",
    "duration_ms",
    "error_code",
    "event_id",
    "generation_job_id",
    "member_id",
    "run_id",
    "status",
    "status_code",
    "turn_id",
)


class OperationalFormatter(logging.Formatter):
    """Append an allowlisted JSON object for structured operational fields."""

    def format(self, record: logging.LogRecord) -> str:
        rendered = super().format(record)
        fields = {
            name: getattr(record, name)
            for name in _OPERATIONAL_FIELDS
            if getattr(record, name, None) is not None
        }
        if not fields:
            return rendered
        return rendered + " | " + json.dumps(
            fields,
            default=str,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        )


def configure_logging(debug: bool) -> None:
    level = logging.DEBUG if debug else logging.INFO
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        OperationalFormatter(
            "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    logging.basicConfig(
        level=level,
        handlers=[handler],
        force=True,
    )

    logging.getLogger("uvicorn.access").setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
