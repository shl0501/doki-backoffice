"""Specs: runner-lib."""

from app.domain.voice import runner_decisions as rd

from .golden import Spec, named, positional, with_options

FILES = {
    "voice-lab-runner/runner-lib.json": {
        "functions": {
            "validateConfigSet": Spec(positional(rd.validate_config_set)),
            "validateBaseOverrideFlags": Spec(positional(rd.validate_base_override_flags)),
            "buildPipelineArgs": Spec(with_options(rd.build_pipeline_args, 2)),
            "mapResultToStatus": Spec(positional(rd.map_result_to_status)),
            "buildSnapshot": Spec(named(rd.build_snapshot)),
            "candidateAssetName": Spec(positional(rd.candidate_asset_name)),
            "pendingCandidateUploads": Spec(positional(rd.pending_candidate_uploads)),
            "withCandidateAssets": Spec(positional(rd.with_candidate_assets)),
            "clipReviewAssetName": Spec(positional(rd.clip_review_asset_name)),
            "pendingClipReviewUploads": Spec(positional(rd.pending_clip_review_uploads)),
            "withClipReviewAssets": Spec(positional(rd.with_clip_review_assets)),
        },
    },
}
