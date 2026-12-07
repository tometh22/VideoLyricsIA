#!/usr/bin/env python3
"""Arma THIRD_PARTY_LICENSES.md desde el lock de Python y el del frontend.

No instala paquetes. Las licencias de Python salen de la API pública de PyPI;
las del frontend, del campo `license` de package-lock.json.
"""

from __future__ import annotations

import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_LOCK = ROOT / "lyricgen" / "backend" / "requirements.lock"
FE_LOCK = ROOT / "lyricgen" / "frontend" / "package-lock.json"
OUTPUT = ROOT / "THIRD_PARTY_LICENSES.md"

NAME_VERSION = re.compile(r"^([A-Za-z0-9_.-]+)==([^ \\\\;]+)")


def parse_python_lock(path: Path) -> list[tuple[str, str]]:
    seen: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip().rstrip("\\").strip()
        if not line or line.startswith("#") or line.startswith("--"):
            continue
        match = NAME_VERSION.match(line)
        if not match:
            continue
        name, version = match.group(1), match.group(2)
        seen.setdefault(name, version)
    return sorted(seen.items())


def pypi_license(name: str, version: str) -> str:
    candidates = [version]
    base = version.split("+", 1)[0]
    if base != version:
        candidates.append(base)
    for candidate in candidates:
        url = f"https://pypi.org/pypi/{name}/{candidate}/json"
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                info = json.load(response)["info"]
        except Exception:
            continue
        expression = (info.get("license_expression") or "").strip()
        if expression:
            return expression
        classifiers = []
        for item in info.get("classifiers") or []:
            if not str(item).startswith("License ::"):
                continue
            label = str(item).split("::")[-1].strip()
            if label and label != "OSI Approved":
                classifiers.append(label)
        if classifiers:
            return "; ".join(classifiers)
        text = " ".join(str(info.get("license") or "").split())
        if text and text.upper() not in {"UNKNOWN", "NONE"}:
            return text[:160]
        return "no declarada en PyPI"
    return "no encontrada en PyPI"


def parse_frontend_lock(path: Path) -> list[tuple[str, str, str]]:
    lock = json.loads(path.read_text(encoding="utf-8"))
    rows: dict[tuple[str, str], str] = {}
    for key, meta in lock.get("packages", {}).items():
        if not key or meta.get("dev") or meta.get("devOptional"):
            continue
        if meta.get("link") and not meta.get("license"):
            continue
        version = str(meta.get("version") or "")
        license_name = meta.get("license") or "no declarada en el lockfile"
        if not isinstance(license_name, str):
            license_name = json.dumps(license_name, ensure_ascii=False)
        name = key.split("node_modules/")[-1].split("/")[-1]
        rows[(name, version)] = license_name
    return sorted((name, version, license_name) for (name, version), license_name in rows.items())


def copyleft_kind(license_name: str) -> str | None:
    text = license_name or ""
    if re.search(r"LGPL", text, re.I):
        return "LGPL"
    if re.search(r"\bAGPL\b|\bGPL-", text, re.I):
        return "GPL"
    return None


def table(headers: list[str], rows: list[tuple[str, ...]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for row in rows:
        cells = [cell.replace("|", "\\|") for cell in row]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def main() -> None:
    python_packages = parse_python_lock(PY_LOCK)
    licenses: dict[tuple[str, str], str] = {}
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = {pool.submit(pypi_license, name, version): (name, version) for name, version in python_packages}
        for future in as_completed(futures):
            licenses[futures[future]] = future.result()

    frontend = parse_frontend_lock(FE_LOCK)
    python_rows = [(name, version, licenses[(name, version)]) for name, version in python_packages]

    notes = []
    for origin, rows in (("Python", [(n, v, lic) for n, v, lic in python_rows]), ("Frontend", frontend)):
        for name, version, license_name in rows:
            kind = copyleft_kind(license_name)
            if kind:
                notes.append((kind, origin, name, version, license_name))
    notes.sort()

    lgpl = [row for row in notes if row[0] == "LGPL"]
    gpl = [row for row in notes if row[0] == "GPL"]

    def bullet(rows: list[tuple[str, str, str, str, str]]) -> str:
        if not rows:
            return "- Ninguno.\n"
        return "".join(
            f"- `{name}` {version} ({origin}) — {license_name}\n"
            for _, origin, name, version, license_name in rows
        )

    body = f"""# Licencias de terceros

Resumen generado por `scripts/third_party_licenses.py` a partir de
`lyricgen/backend/requirements.lock` y `lyricgen/frontend/package-lock.json`.
Sirve para la due diligence. No reemplaza una opinión legal.

`rvfc-polyfill` (GPL-3.0) no está en el árbol de producción. `jassub` 2.5.38
está vendido en `lyricgen/frontend/vendor/jassub` e importa `rvfc-stub`
(MIT, código original, `lyricgen/frontend/vendor/rvfc-stub`). En navegadores
con `requestVideoFrameCallback` nativo el stub no cambia el método.

La expresión SPDX de jassub incluye `(FTL OR GPL-2.0-or-later)` por FreeType.
Esa cláusula es una alternativa: este proyecto usa la opción FTL, no la GPL.
El runtime de jassub sigue siendo LGPL-2.1-or-later.

ffmpeg y libass se instalan con apt en las imágenes y no figuran en estos
manifiestos.

## Copyleft

### LGPL

{bullet(lgpl)}
### GPL y AGPL

{bullet(gpl)}
## Python ({len(python_rows)} paquetes)

{table(["Paquete", "Versión", "Licencia"], python_rows)}

## Frontend de producción ({len(frontend)} paquetes)

{table(["Paquete", "Versión", "Licencia"], frontend)}

## Regenerar

```bash
python3 scripts/third_party_licenses.py
```
"""
    OUTPUT.write_text(body, encoding="utf-8")
    print(f"Escribí {OUTPUT.relative_to(ROOT)} ({len(python_rows)} Python, {len(frontend)} frontend, {len(notes)} copyleft)")


if __name__ == "__main__":
    main()
