"""Download and register one SENAMHI IDESEP WCS rainfall coverage offline.

This is an operator-run ingestion command.  It is deliberately not imported
by the API request path.  The command records the exact WCS URL, coverageId,
observed date, raster metadata and SHA-256 before creating a ``SourceAsset``.
SENAMHI license and attribution are left pending until the service metadata or
an explicit authorization confirms them.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

import rasterio
from django.core.management.base import BaseCommand, CommandError
from django.contrib.gis.geos import MultiPolygon, Polygon

from apps.catalog.models import SourceAsset
from apps.catalog.rainfall_sources import SENAMHI_WCS, validate_product


DEFAULT_WCS_URL = "https://idesep.senamhi.gob.pe/geoserver/monitoreo_meteorologico/wcs"
DEFAULT_PRODUCT = "SENAMHI-WCS-monitoreo-precipitacion"
DEFAULT_VERSION = "monitoreo_meteorologico-WCS"
COVERAGE_ID_RE = re.compile(r"^monitoreo_meteorologico:prec_[1-9][0-9]*$")
CHUNK_SIZE = 1024 * 1024


def build_wcs_url(
    wcs_url: str,
    coverage_id: str,
    *,
    observed_date: date | None = None,
    version: str = "2.0.1",
    output_format: str = "image/tiff",
) -> str:
    """Build a reproducible WCS GetCoverage URL without performing I/O."""

    parsed = urllib.parse.urlsplit(wcs_url)
    query = dict(urllib.parse.parse_qsl(parsed.query, keep_blank_values=True))
    query.update(
        {
            "service": "WCS",
            "version": version,
            "request": "GetCoverage",
            "format": output_format,
        }
    )
    query["coverageId" if version.startswith("2.") else "coverage"] = coverage_id
    if observed_date is not None:
        query["subset"] = f'time("{observed_date.isoformat()}")'
    return urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(query), parsed.fragment)
    )


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise CommandError("--observed-date debe tener formato YYYY-MM-DD.") from exc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_raster(path: Path) -> dict[str, Any]:
    """Validate the downloaded raster and return JSON-safe source metadata."""

    try:
        with rasterio.open(path) as dataset:
            if dataset.count < 1 or dataset.width < 1 or dataset.height < 1:
                raise CommandError("El GeoTIFF WCS está vacío.")
            if dataset.crs is None or dataset.crs.to_epsg() != 4326:
                raise CommandError("El GeoTIFF WCS debe declarar CRS EPSG:4326.")
            if dataset.transform.a <= 0 or dataset.transform.e >= 0:
                raise CommandError("La transformación del GeoTIFF WCS no es lon creciente/lat decreciente.")
            bounds = dataset.bounds
            if not all(math.isfinite(float(value)) for value in bounds):
                raise CommandError("El GeoTIFF WCS tiene una cobertura espacial inválida.")
            resolution = {
                "x_degrees": abs(float(dataset.transform.a)),
                "y_degrees": abs(float(dataset.transform.e)),
            }
            return {
                "crs": dataset.crs.to_string(),
                "bbox": [bounds.left, bounds.bottom, bounds.right, bounds.top],
                "width": dataset.width,
                "height": dataset.height,
                "count": dataset.count,
                "dtype": dataset.dtypes[0],
                "nodata": dataset.nodata,
                "resolution": resolution,
                "transform": list(dataset.transform),
            }
    except rasterio.errors.RasterioIOError as exc:
        raise CommandError(f"No se pudo abrir el GeoTIFF WCS: {exc}") from exc


def _bbox_geometry(bbox: list[float]) -> MultiPolygon:
    left, bottom, right, top = bbox
    return MultiPolygon(
        Polygon(
            (
                (left, bottom),
                (right, bottom),
                (right, top),
                (left, top),
                (left, bottom),
            ),
            srid=4326,
        ),
        srid=4326,
    )


def _download(url: str, output: Path, timeout: int, user_agent: str) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        raise CommandError(f"Ya existe --output={output}; elimínalo o usa --force.")
    partial = output.with_name(f".{output.name}.part")
    try:
        request = urllib.request.Request(url, headers={"User-Agent": user_agent})
        with urllib.request.urlopen(request, timeout=timeout) as response, partial.open("wb") as target:
            status = getattr(response, "status", None)
            if status is not None and not 200 <= int(status) < 300:
                raise CommandError(f"WCS respondió HTTP {status}.")
            while True:
                chunk = response.read(CHUNK_SIZE)
                if not chunk:
                    break
                target.write(chunk)
        if not partial.stat().st_size:
            raise CommandError("WCS devolvió un archivo vacío.")
        partial.replace(output)
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        raise CommandError(f"No se pudo descargar el GeoTIFF WCS: {exc}") from exc
    finally:
        if partial.exists():
            partial.unlink()


def register_source_asset(
    *,
    output: Path,
    observed_date: date,
    product: str,
    product_version: str,
    coverage_id: str,
    source_url: str,
    raster: dict[str, Any],
    checksum: str,
) -> SourceAsset:
    bbox = raster["bbox"]
    metadata = {
        "source_type": "SENAMHI_IDESEP_WCS",
        "product_family": SENAMHI_WCS.family,
        "product": product,
        "product_version": product_version,
        "observed_date": observed_date.isoformat(),
        "coverage_id": coverage_id,
        "wcs_url": source_url,
        "crs": raster["crs"],
        "bbox": bbox,
        "checksum_sha256": checksum,
        "license_status": "pending_confirmation",
        "license_url": None,
        "attribution_status": "pending_confirmation",
        "attribution": "Confirmar con SENAMHI/IDESEP antes de publicación productiva.",
        "raster": raster,
    }
    asset, _ = SourceAsset.objects.update_or_create(
        source="SENAMHI_IDESEP_WCS",
        product=product,
        version=product_version,
        storage_uri=output.resolve().as_uri(),
        defaults={
            "acquisition_date": observed_date,
            "coverage": _bbox_geometry(bbox),
            "crs": raster["crs"],
            "resolution": json.dumps(raster["resolution"], sort_keys=True),
            "size_bytes": output.stat().st_size,
            "checksum": f"sha256:{checksum}",
            "license": "PENDING_CONFIRMATION",
            "status": "RAW",
            "process_version": "senamhi-wcs-download-v1",
            "metadata": metadata,
        },
    )
    return asset


class Command(BaseCommand):
    help = "Descarga offline una cobertura diaria WCS de SENAMHI y registra su SourceAsset auditable."

    def add_arguments(self, parser):
        parser.add_argument("--observed-date", required=True)
        parser.add_argument("--coverage-id", required=True, help="Ejemplo: monitoreo_meteorologico:prec_1")
        parser.add_argument("--output", type=Path, required=True, help="GeoTIFF local de salida.")
        parser.add_argument("--wcs-url", default=DEFAULT_WCS_URL)
        parser.add_argument("--wcs-version", choices=("1.0.0", "2.0.1"), default="2.0.1")
        parser.add_argument("--format", dest="output_format", default="image/tiff")
        parser.add_argument("--product", default=DEFAULT_PRODUCT)
        parser.add_argument("--product-version", default=DEFAULT_VERSION)
        parser.add_argument("--timeout", type=int, default=120)
        parser.add_argument("--user-agent", default="sunass-t2-rainfall-offline/1.0")
        parser.add_argument("--no-register", action="store_true")
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--force", action="store_true")

    def handle(self, *args, **options):
        observed_date = _parse_date(options["observed_date"])
        coverage_id = options["coverage_id"].strip()
        if not COVERAGE_ID_RE.fullmatch(coverage_id):
            raise CommandError("--coverage-id debe tener formato monitoreo_meteorologico:prec_N.")
        if options["timeout"] <= 0:
            raise CommandError("--timeout debe ser positivo.")
        product = options["product"].strip()
        try:
            source = validate_product(product)
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        if source.family != SENAMHI_WCS.family:
            raise CommandError("Este comando solo registra productos SENAMHI-WCS; no use PISCO ni IMERG aquí.")
        url = build_wcs_url(
            options["wcs_url"],
            coverage_id,
            observed_date=observed_date,
            version=options["wcs_version"],
            output_format=options["output_format"],
        )
        if options["dry_run"]:
            self.stdout.write(f"URL WCS (no descargada): {url}")
            return
        output: Path = options["output"]
        if output.exists() and options["force"]:
            output.unlink()
        _download(url, output, options["timeout"], options["user_agent"])
        raster = inspect_raster(output)
        checksum = _sha256(output)
        asset = None
        if not options["no_register"]:
            asset = register_source_asset(
                output=output,
                observed_date=observed_date,
                product=product,
                product_version=options["product_version"].strip(),
                coverage_id=coverage_id,
                source_url=url,
                raster=raster,
                checksum=checksum,
            )
        self.stdout.write(
            self.style.SUCCESS(
                f"GeoTIFF WCS guardado en {output}; fecha={observed_date}; "
                f"coverageId={coverage_id}; CRS={raster['crs']}; sha256={checksum}; "
                f"SourceAsset={asset.pk if asset else 'no registrado'}. "
                "Licencia/atribución: pendientes de confirmar."
            )
        )
