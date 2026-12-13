"""Built-in hooks. Importing the package registers every one of them.

Same shape as ``the_loop/commands/__init__.py``: new behaviour is a new module
imported here for its registration side effect.
"""

from . import adhoc  # noqa: F401
from . import artifacts  # noqa: F401
from . import assignment  # noqa: F401
from . import lint  # noqa: F401
from . import loops  # noqa: F401
from . import tests as _tests  # noqa: F401
from . import sideeffects  # noqa: F401
from . import feedback  # noqa: F401
from . import goal  # noqa: F401
from . import handoff  # noqa: F401
from . import review  # noqa: F401
from . import selection  # noqa: F401
from . import mcp  # noqa: F401
from . import pr_spec  # noqa: F401
from . import walkthrough  # noqa: F401
from . import quiz  # noqa: F401

__all__ = [
    "adhoc",
    "artifacts",
    "assignment",
    "feedback",
    "goal",
    "handoff",
    "lint",
    "loops",
    "mcp",
    "pr_spec",
    "walkthrough",
    "quiz",
    "review",
    "selection",
    "sideeffects",
]
