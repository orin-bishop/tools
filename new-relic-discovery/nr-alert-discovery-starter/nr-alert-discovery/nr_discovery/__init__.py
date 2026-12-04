"""Read-only New Relic alerting discovery.

Stages (see README.md): preflight -> collect (parallel with terraform) ->
normalize -> analyze (findings + gap) -> render -> publish (your existing
Confluence mechanism).
"""

__version__ = "0.1.0"
