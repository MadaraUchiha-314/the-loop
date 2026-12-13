"""Command package. Importing it registers all built-in commands."""

from .base import Command, iter_commands, register  # noqa: F401

# Import command modules for their registration side effects.
from . import ask_cmd  # noqa: F401,E402
from . import channels_cmd  # noqa: F401,E402
from . import checkpoint  # noqa: F401,E402  (save/resume/show)
from . import collaborators_cmd  # noqa: F401,E402  (add-/remove-collaborator)
from . import critic_cmd  # noqa: F401,E402
from . import diagnose_cmd  # noqa: F401,E402
from . import events  # noqa: F401,E402
from . import gateway_cmd  # noqa: F401,E402  (the-loop gateway … — issue-496)
from . import github_cmd  # noqa: F401,E402  (comment, ticket, pr — issue-447)
from . import graph_cmd  # noqa: F401,E402
from . import handoff_cmd  # noqa: F401,E402  (the-loop handoff — issue-517)
from . import hooks_cmd  # noqa: F401,E402
from . import install_cmd  # noqa: F401,E402
from . import instances_cmd  # noqa: F401,E402
from . import instructions_cmd  # noqa: F401,E402
from . import lifecycle_cmd  # noqa: F401,E402  (start/stop/status/restart)
from . import migrate_cmd  # noqa: F401,E402
from . import models_cmd  # noqa: F401,E402
from . import scenarios  # noqa: F401,E402
from . import sessions_cmd  # noqa: F401,E402
from . import standing_cmd  # noqa: F401,E402
from . import workchannels_cmd  # noqa: F401,E402  (add-/remove-channel)
from . import wait_cmd  # noqa: F401,E402
from . import walkthrough_cmd  # noqa: F401,E402  (the-loop walkthrough — issue-568)

__all__ = ["Command", "iter_commands", "register"]
