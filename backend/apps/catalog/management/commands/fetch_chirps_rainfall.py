"""Descarga mínima de CHIRPS v3.0 diario (UCSB CHC) sobre el recorte del Perú y arma una pila ``.npz``.

Comando de operador, fuera del camino web. Lee con peticiones HTTP Range solo las filas del Perú de cada TIFF diario
(unos 2 MB por día en vez de 13 MB globales; GDAL decodifica en memoria) y no toca la base de datos.

Pila de salida (``--out``): ``data`` (T, H, W) float32 con NaN = sin dato, ``dates`` (ISO), ``kind`` (``final`` o ``prelim`` por
fecha), ``urls``, ``transform`` (6 coeficientes afines), ``observed``, ``product`` y ``sha256_data``. La ventana de fechas es la
misma para todos los años base: ``fecha - before`` .. ``fecha + after`` (29-feb se trata como 28-feb); el año observado solo
llega de ``fecha - (before - after)`` a ``fecha``.

Licencia/atribución: CC BY 4.0 (el UCSB CHC lo declara también de dominio público, https://www.chc.ucsb.edu/data/chirps3); citar
CHIRPS3 Data Repository doi:10.15780/G2JQ0P (2025) y Funk et al. 2026, Sci. Data 13:718, doi:10.1038/s41597-026-07096-4.
"""

from __future__ import annotations

import hashlib
import struct
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import rasterio
import requests
from django.core.management.base import BaseCommand, CommandError
from rasterio.transform import Affine
from rasterio.windows import Window

BASE = "https://data.chc.ucsb.edu/products/CHIRPS/v3.0/daily"
PRODUCT = "CHIRPS-v3.0-daily-sat"
DEFAULT_BBOX = (-82.0, -19.1, -67.5, 2.1)  # lon_min, lat_min, lon_max, lat_max (Perú con margen)
NODATA = -9999.0


def anchor_for(year: int, observed: date) -> date:
    """Misma fecha calendario en otro año; 29-feb -> 28-feb."""
    day = 28 if (observed.month == 2 and observed.day == 29) else observed.day
    return date(year, observed.month, day)


def date_plan(observed: date, first_year: int, last_year: int, before: int, after: int) -> list[date]:
    """Años base completos (before+after+1 días) y año observado desde observed-(before-after) hasta observed."""
    plan: set[date] = set()
    for y in range(first_year, last_year + 1):
        a = anchor_for(y, observed)
        plan.update(a + timedelta(days=k) for k in range(-before, after + 1))
    plan.update(observed - timedelta(days=k) for k in range(0, max(before - after, 0) + 1))
    return sorted(plan)


def urls_for(d: date) -> list[tuple[str, str]]:
    yyyy, mm, dd = f"{d.year:04d}", f"{d.month:02d}", f"{d.day:02d}"
    return [("final", f"{BASE}/final/sat/{yyyy}/chirps-v3.0.sat.{yyyy}.{mm}.{dd}.tif"),
            ("prelim", f"{BASE}/prelim/sat/{yyyy}/chirps-v3.0.prelim.{yyyy}.{mm}.{dd}.tif")]


def _window(transform, bbox) -> Window:
    lon0, lat0, lon1, lat1 = bbox
    dx, dy = transform.a, -transform.e
    c0 = int(np.floor((lon0 - transform.c) / dx))
    c1 = int(np.ceil((lon1 - transform.c) / dx))
    r0 = int(np.floor((transform.f - lat1) / dy))
    r1 = int(np.ceil((transform.f - lat0) / dy))
    return Window(c0, r0, c1 - c0, r1 - r0)


TIFF_TAGS = {256: "width", 257: "height", 259: "compression", 273: "offsets", 279: "counts", 278: "rps"}
USER_AGENT = "sunass-t2-rainfall-offline/1.0"


def _get(session, url: str, rng: str, retries: int = 6):
    """GET con Range; respeta 429/5xx con espera creciente. Devuelve (bytes, total_del_archivo)."""
    wait = 3.0
    for _ in range(retries):
        r = session.get(url, headers={"Range": f"bytes={rng}", "User-Agent": USER_AGENT}, timeout=120)
        if r.status_code in (200, 206):
            total = int(r.headers.get("Content-Range", "/0").rsplit("/", 1)[-1] or 0) or len(r.content)
            return r.content, total
        if r.status_code == 404:
            raise FileNotFoundError(url)
        if r.status_code == 403 and _ >= 2:  # 403 también aparece como limitación del servidor: se reintenta antes de rendirse
            raise FileNotFoundError(url)
        time.sleep(float(r.headers.get("Retry-After", wait)))
        wait = min(wait * 2, 60)
    raise CommandError(f"{url}: HTTP {r.status_code} tras {retries} intentos.")


def _read_strips_tiff(session, url: str, bbox):
    """Lee solo la ventana ``bbox`` de un TIFF global CHIRPS (IDL, LZW, una fila por franja, IFD al final).

    Hace tres peticiones Range (cabecera, IFD+tablas de franjas, franjas contiguas de las filas del Perú), arma en memoria un
    TIFF del tamaño original con esas partes y deja que GDAL decodifique solo esa ventana.
    """
    head, _ = _get(session, url, "0-7")
    if head[:4] != b"II*\x00":
        raise CommandError(f"{url}: no es un TIFF little-endian clásico.")
    ifd_off = struct.unpack("<I", head[4:8])[0]
    tail, total = _get(session, url, f"{ifd_off}-")
    (n,) = struct.unpack("<H", tail[:2])
    tags: dict[str, tuple] = {}
    for i in range(n):
        tag, typ, cnt, val = struct.unpack("<HHII", tail[2 + 12 * i: 14 + 12 * i])
        if tag in TIFF_TAGS:
            tags[TIFF_TAGS[tag]] = (typ, cnt, val)
    if tags.get("compression", (0, 0, 0))[2] != 5 or tags["rps"][2] != 1 or tags["width"][2] != 7200 or tags["height"][2] != 2400:
        raise CommandError(f"{url}: diseño TIFF distinto del esperado (LZW, 1 fila/franja, 7200x2400).")
    offs = np.frombuffer(tail, dtype="<u4", count=tags["offsets"][1], offset=tags["offsets"][2] - ifd_off)
    cnts = np.frombuffer(tail, dtype="<u4", count=tags["counts"][1], offset=tags["counts"][2] - ifd_off)
    win = _window(Affine(0.05, 0, -180.0, 0, -0.05, 60.0), bbox)
    r0, r1 = int(win.row_off), int(win.row_off + win.height)
    if not np.all(np.diff(offs.astype("int64")) > 0):
        raise CommandError(f"{url}: franjas no contiguas/crecientes.")
    start, end = int(offs[r0]), int(offs[r1 - 1] + cnts[r1 - 1])
    body, _ = _get(session, url, f"{start}-{end - 1}")
    buf = bytearray(total)
    buf[:8] = head
    buf[ifd_off: ifd_off + len(tail)] = tail
    buf[start: start + len(body)] = body
    with rasterio.MemoryFile(bytes(buf)) as mem, mem.open() as ds:
        arr = ds.read(1, window=win).astype("float32")
        return arr, ds.window_transform(win)


def fetch_one(d: date, bbox):
    last = None
    session = requests.Session()
    for kind, url in urls_for(d):
        try:
            arr, t = _read_strips_tiff(session, url, bbox)
        except FileNotFoundError as exc:
            last = exc
            continue
        arr[(arr == NODATA) | ~np.isfinite(arr)] = np.nan
        if np.nanmin(arr) < 0:
            raise CommandError(f"{url}: valores negativos distintos de nodata.")
        return d, kind, url, arr, t
    raise CommandError(f"Sin CHIRPS para {d} (final ni prelim): {last}")


def fetch_cached(d: date, bbox, cache: Path | None, attempts: int = 3):
    """``fetch_one`` con caché por fecha (reanuda corridas interrumpidas) y reintentos."""
    f = cache / f"{d.isoformat()}.npz" if cache else None
    if f is not None and f.is_file():
        with np.load(f, allow_pickle=False) as z:
            return d, str(z["kind"]), str(z["url"]), z["arr"], Affine(*[float(x) for x in z["t"]])
    last = None
    for k in range(attempts):
        try:
            d, kind, url, arr, t = fetch_one(d, bbox)
            if f is not None:
                cache.mkdir(parents=True, exist_ok=True)
                np.savez_compressed(f, arr=arr, kind=np.array(kind), url=np.array(url), t=np.array(tuple(t)[:6]))
            return d, kind, url, arr, t
        except CommandError as exc:
            last = exc
            time.sleep(10 * (k + 1))
    raise last


class Command(BaseCommand):
    help = "Arma una pila diaria CHIRPS v3.0 recortada al Perú alrededor de una fecha (años base + año observado)."

    def add_arguments(self, p):
        p.add_argument("--observed-date", required=True)
        p.add_argument("--first-year", type=int, default=1998, help="CHIRPS v3 'sat' existe desde 1998.")
        p.add_argument("--last-year", type=int, required=True, help="Último año base (el año observado se excluye).")
        p.add_argument("--before", type=int, default=36, help="Días previos (30 de acumulado + 7 de ventana - 1).")
        p.add_argument("--after", type=int, default=7)
        p.add_argument("--bbox", type=float, nargs=4, metavar=("LON0", "LAT0", "LON1", "LAT1"), default=DEFAULT_BBOX)
        p.add_argument("--workers", type=int, default=2, help="Pocos: CHC bloquea (403) por actividad sospechosa si se le exige mucho.")
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--cache-dir", type=Path, help="Caché por fecha para reanudar (no se publica; datos no confiables).")

    def handle(self, *a, **o):
        try:
            observed = date.fromisoformat(o["observed_date"])
        except ValueError as exc:
            raise CommandError("--observed-date debe ser YYYY-MM-DD.") from exc
        if o["last_year"] >= observed.year:
            raise CommandError("--last-year debe ser anterior al año observado.")
        dates = date_plan(observed, o["first_year"], o["last_year"], o["before"], o["after"])
        self.stdout.write(f"{len(dates)} fechas a leer (recorte {tuple(o['bbox'])}).")
        results = {}
        with ThreadPoolExecutor(max_workers=o["workers"]) as ex:
            for k, (d, kind, url, arr, t) in enumerate(ex.map(lambda x: fetch_cached(x, o["bbox"], o["cache_dir"]), dates), 1):
                results[d] = (kind, url, arr, t)
                if k % 100 == 0:
                    self.stdout.write(f"  {k}/{len(dates)}")
        t0 = results[dates[0]][3]
        if len({r[2].shape for r in results.values()}) != 1 or any(
                not np.allclose(tuple(r[3]), tuple(t0)) for r in results.values()):
            raise CommandError("Las ventanas no comparten grilla.")
        data = np.stack([results[d][2] for d in dates])
        digest = hashlib.sha256(np.ascontiguousarray(data).view(np.uint8)).hexdigest()
        o["out"].parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(
            o["out"], data=data, dates=np.array([d.isoformat() for d in dates]),
            kind=np.array([results[d][0] for d in dates]), urls=np.array([results[d][1] for d in dates]),
            transform=np.array(tuple(t0)[:6], dtype="float64"), observed=np.array(observed.isoformat()),
            product=np.array(PRODUCT), sha256_data=np.array(digest))
        n_prelim = sum(results[d][0] == "prelim" for d in dates)
        self.stdout.write(self.style.SUCCESS(
            f"Pila {data.shape} -> {o['out']} (prelim: {n_prelim}, final: {len(dates) - n_prelim}); sha256 datos {digest}"))
