"""Transferencia a la biblioteca: hardlink, copia o movimiento."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

VALID_MODES = {"hardlink", "copy", "move"}


class TransferError(Exception):
    pass


def transfer_file(source: Path, destination: Path, mode: str = "hardlink") -> str:
    mode = (mode or "hardlink").strip().lower()
    if mode not in VALID_MODES:
        raise TransferError(f"Modo de transferencia no válido: {mode}")
    source = Path(source)
    destination = Path(destination)
    if not source.is_file():
        raise TransferError(f"No existe el origen: {source}")
    if destination.exists():
        raise TransferError(f"El destino ya existe, no se sobrescribe: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if mode == "hardlink":
        try:
            os.link(source, destination)
        except OSError as exc:
            raise TransferError(
                "El hardlink falló. Origen y destino tienen que estar en el mismo volumen Cloud."
            ) from exc
    elif mode == "copy":
        shutil.copy2(source, destination)
    else:
        shutil.move(str(source), str(destination))
    return mode
