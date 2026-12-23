"""Riot ID helpers."""
import re


def norm(riot_id: str) -> str:
    """Compare Riot IDs ignoring case and spaces ('Some One #BR1' == 'someone#br1')."""
    return re.sub(r"\s+", "", riot_id).lower()
