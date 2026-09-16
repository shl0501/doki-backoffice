"""Optional ML adapters (extra ``ml``): speaker embedding and prosody measurement.

Importing this package — or either submodule — must stay cheap: torch, speechbrain, soundfile,
numpy, scikit-learn and parselmouth are imported **inside** the functions that need them, so the
API image (built without the extra) can still import anything that mentions these modules.

``app.api``, ``app.services`` and ``app.db`` never import this package.
"""

from app.ml.errors import MlDependencyError, MlError

__all__ = ["MlDependencyError", "MlError"]
