"""Descarga mínima de NOAA PSL / CPC Global Unified Gauge-Based Precipitation (diario, 0,5°) vía OPeNDAP y arma una pila ``.npz``.

Una petición ``.ascii`` por año pide solo el recorte del Perú y los días de la ventana (``fecha - before`` .. ``fecha + after``;
el año observado llega hasta ``--observed-date``). El producto es de análisis de pluviómetros (GTS) interpolado, 1979 a hoy con ~1 día
de retraso (``CPC GLOBAL PRCP V1.0 RT``); el valor faltante (-9,97e36) es NaN, nunca cero. Mismo formato de salida que
``fetch_chirps_rainfall`` (``data``, ``dates``, ``kind``, ``urls``, ``transform``, ``observed``, ``product``, ``sha256_data``).

Fuente: https://psl.noaa.gov/data/gridded/data.cpc.globalprecip.html (NOAA PSL; datos de uso libre, citar a NOAA CPC / PSL).
Cita: Chen, M. et al. 2008, JGR 113, D04110 (análisis diario global de pluviómetros) y Xie, P. et al. 2007, J. Hydrometeor. 8, 607.
"""

from __future__ import annotations

import hashlib
import time
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import requests
from django.core.management.base import BaseCommand, CommandError

BASE = "https://psl.noaa.gov/thredds/dodsC/Datasets/cpc_global_precip/precip.{year}.nc"
PRODUCT = "CPC-global-unified-gauge-daily"
DEFAULT_BBOX = (-82.0, -19.1, -67.5, 2.1)
LAT0, LON0, STEP = 89.75, 0.25, 0.5  # centros de la primera fila (norte) y columna (lon 0..360)
FILL = -9.96921e36
USER_AGENT = "sunass-t2-rainfall-offline/1.0"


def grid_indices(bbox):
    lon0, lat0, lon1, lat1 = bbox
    c0 = int(np.floor((lon0 % 360 - (LON0 - STEP / 2)) / STEP))
    c1 = int(np.ceil((lon1 % 360 - (LON0 - STEP / 2)) / STEP)) - 1
    r0 = int(np.floor(((LAT0 + STEP / 2) - lat1) / STEP))
    r1 = int(np.ceil(((LAT0 + STEP / 2) - lat0) / STEP)) - 1
    return r0, r1, c0, c1


def parse_ascii(text: str, n_t: int, n_r: int, n_c: int) -> np.ndarray:
    """Cuerpo ``precip.precip[t][r][c]`` del ``.ascii`` de DAP2 -> array (t, r, c) con NaN en el valor faltante."""
    body = text.split("precip.precip", 1)[1]
    rows = []
    for line in body.splitlines():
        if line.startswith("["):
            rows.append(np.array(line.split(",")[1:], dtype="float64"))
        elif line.strip() and rows:
            break  # siguiente variable
    arr = np.concatenate(rows).reshape(n_t, n_r, n_c)
    arr[(arr < -1e30) | ~np.isfinite(arr)] = np.nan
    return arr


def fetch_year(session, year: int, days: list[date], idx, retries: int = 5):
    r0, r1, c0, c1 = idx
    d0 = (days[0] - date(year, 1, 1)).days
    d1 = (days[-1] - date(year, 1, 1)).days
    url = BASE.format(year=year)
    query = f"{url}.ascii?precip[{d0}:{d1}][{r0}:{r1}][{c0}:{c1}]".replace("[", "%5B").replace("]", "%5D")
    wait = 5.0
    for _ in range(retries):
        r = session.get(query, headers={"User-Agent": USER_AGENT}, timeout=180)
        if r.status_code == 200 and "precip.precip" in r.text:
            return url, parse_ascii(r.text, d1 - d0 + 1, r1 - r0 + 1, c1 - c0 + 1)
        if r.status_code == 404:
            raise CommandError(f"CPC no tiene el año {year}: {url}")
        time.sleep(float(r.headers.get("Retry-After", wait)))
        wait = min(wait * 2, 120)
    raise CommandError(f"{url}: HTTP {r.status_code} tras {retries} intentos.")


class Command(BaseCommand):
    help = "Arma una pila diaria CPC (0,5°) recortada al Perú alrededor de una fecha (años base + año observado)."

    def add_arguments(self, p):
        p.add_argument("--observed-date", required=True)
        p.add_argument("--first-year", type=int, default=1979)
        p.add_argument("--last-year", type=int, required=True)
        p.add_argument("--before", type=int, default=36)
        p.add_argument("--after", type=int, default=7)
        p.add_argument("--bbox", type=float, nargs=4, default=DEFAULT_BBOX)
        p.add_argument("--out", type=Path, required=True)

    def handle(self, *a, **o):
        from apps.catalog.rainfall_monitor import anchor_for

        observed = date.fromisoformat(o["observed_date"])
        if o["last_year"] >= observed.year:
            raise CommandError("--last-year debe ser anterior al año observado.")
        idx = grid_indices(o["bbox"])
        session = requests.Session()
        dates, blocks, urls = [], [], []
        for y in list(range(o["first_year"], o["last_year"] + 1)) + [observed.year]:
            if y == observed.year:
                days = [observed - timedelta(days=k) for k in range(max(o["before"] - o["after"], 0), -1, -1)]
            else:
                anchor = anchor_for(y, observed)
                days = [anchor + timedelta(days=k) for k in range(-o["before"], o["after"] + 1)]
            days = [d for d in days if d.year == y]  # la ventana no cruza de año salvo cerca de enero
            if not days:
                continue
            url, arr = fetch_year(session, y, days, idx)
            dates += days
            blocks.append(arr)
            urls += [url] * len(days)
            time.sleep(0.5)
        data = np.concatenate(blocks).astype("float32")
        r0, r1, c0, c1 = idx
        west = (LON0 - STEP / 2 + c0 * STEP) - 360.0
        north = LAT0 + STEP / 2 - r0 * STEP
        digest = hashlib.sha256(np.ascontiguousarray(data).view(np.uint8)).hexdigest()
        o["out"].parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            o["out"], data=data, dates=np.array([d.isoformat() for d in dates]),
            kind=np.array(["cpc-rt"] * len(dates)), urls=np.array(urls),
            transform=np.array([STEP, 0.0, west, 0.0, -STEP, north], dtype="float64"), observed=np.array(observed.isoformat()),
            product=np.array(PRODUCT), sha256_data=np.array(digest))
        valid = float(np.isfinite(data).mean())
        self.stdout.write(self.style.SUCCESS(
            f"Pila {data.shape} -> {o['out']}; celdas con dato {valid:.1%}; sha256 datos {digest}"))
