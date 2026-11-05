"""Glow DCC: smart meter data from the Hildebrand Glowmarkt (Bright) API.

This is an early alpha. The API client lives in ``api.py``; setup through the
UI (config flow), statistics import and sensors arrive in later releases.

The domain is ``ha_glow_dcc`` so it can be installed next to the existing
``hildebrandglow_dcc`` integration without either one touching the other.
"""

from __future__ import annotations

from .const import DOMAIN

__all__ = ["DOMAIN"]
