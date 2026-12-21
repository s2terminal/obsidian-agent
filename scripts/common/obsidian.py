from pathlib import Path
from urllib.parse import quote


def build_obsidian_open_url(vault_relative_path: Path, *, vault: str = "RemoteVault") -> str:
    """vault ルートからの相対パスを Obsidian の open URL に変換する。"""
    return (
        f"obsidian://open?vault={quote(vault, safe='')}&file="
        f"{quote(vault_relative_path.as_posix(), safe='/')}"
    )
