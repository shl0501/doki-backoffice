"""Voice generation pipeline: the four stages, the run state file and the scratch workspace.

Port of ``voice-lab/generation/`` (``run-pipeline.mjs`` plus ``stages/*.mjs``). The pure rules
live in :mod:`app.domain.voice`; this package owns the disk, the child-process-visible
``state.json`` and the calls out to Fish, ffmpeg and the speaker/prosody models.
"""
