"""Geocodificación pluggable por lotes para TrassSuministro.geom (Propuesta 1 Nivel 2).

Opera exclusivamente sobre nuestra base local PostgreSQL/PostGIS (TrassSuministro).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count

from apps.trass.models import TrassSuministro

ARCGIS_GEOCODE_URL = (
    "https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates"
)


def _is_valid_peru_coord(lat: float, lon: float) -> bool:
    return -19.0 <= lat <= 0.5 and -82.0 <= lon <= -68.0


def _build_query(s: TrassSuministro) -> str:
    parts = [s.dir_sum.strip(" ,")]
    if s.ubigeo:
        parts.extend([s.ubigeo.des_dst, s.ubigeo.des_prv, s.ubigeo.des_dpt, "PERU"])
    else:
        parts.append("PERU")
    return ", ".join(p for p in parts if p)


def _geocode_arcgis_one(item: tuple[int, str], timeout: int = 10) -> tuple[int, float | None, float | None]:
    import requests

    ide_sum, query = item
    try:
        resp = requests.get(
            ARCGIS_GEOCODE_URL,
            params={
                "SingleLine": query,
                "countryCode": "PER",
                "f": "json",
                "maxLocations": 1,
                "outSR": 4326,
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        candidates = resp.json().get("candidates") or []
        if candidates and float(candidates[0].get("score") or 0) >= 65.0:
            loc = candidates[0].get("location") or {}
            lon = float(loc.get("x"))
            lat = float(loc.get("y"))
            if _is_valid_peru_coord(lat, lon):
                return (ide_sum, lat, lon)
    except Exception:
        return (ide_sum, None, None)
    return (ide_sum, None, None)


class Command(BaseCommand):
    help = "Geocodifica direcciones de TrassSuministro (interfaz pluggable: noop|arcgis|nominatim)."

    def add_arguments(self, parser):
        parser.add_argument("--provider", choices=("noop", "arcgis", "nominatim"), default="noop")
        parser.add_argument("--limit", type=int, default=100)
        parser.add_argument(
            "--prioritize-top",
            action="store_true",
            help="Prioriza los suministros con mayor número de expedientes (focos y puntos crónicos).",
        )
        parser.add_argument("--workers", type=int, default=8)
        parser.add_argument("--nominatim-url", default="http://localhost:8080/search")

    def handle(self, *args, **options):
        provider = options["provider"]
        limit = max(1, options["limit"])
        qs = (
            TrassSuministro.objects.filter(geom__isnull=True, geocode_status="pending")
            .exclude(dir_sum="")
            .exclude(dir_sum=",")
            .select_related("ubigeo")
        )
        if options["prioritize_top"]:
            qs = qs.annotate(n_exp=Count("expedientes")).order_by("-n_exp", "ide_sum")
        pending = list(qs[:limit])

        if provider == "noop":
            self.stdout.write(
                self.style.SUCCESS(
                    f"geocode_trass_suministros (noop): {len(pending)} suministros pendientes listos."
                )
            )
            return

        if provider == "arcgis":
            work = [(s.ide_sum, _build_query(s)) for s in pending]
            by_id = {s.ide_sum: s for s in pending}
            updated = 0
            not_found = 0
            to_update: list[TrassSuministro] = []
            workers = max(1, min(16, int(options["workers"])))
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futures = [ex.submit(_geocode_arcgis_one, item) for item in work]
                for idx, fut in enumerate(as_completed(futures), start=1):
                    ide_sum, lat, lon = fut.result()
                    obj = by_id[ide_sum]
                    if lat is not None and lon is not None:
                        obj.geom = f"SRID=4326;POINT({lon:.6f} {lat:.6f})"
                        obj.geocode_status = "ok"
                        obj.geocode_source = "arcgis"
                        updated += 1
                    else:
                        obj.geocode_status = "not_found"
                        obj.geocode_source = "arcgis"
                        not_found += 1
                    to_update.append(obj)
                    if len(to_update) >= 200:
                        TrassSuministro.objects.bulk_update(
                            to_update, ["geom", "geocode_status", "geocode_source"]
                        )
                        to_update.clear()
                    if idx % 250 == 0:
                        self.stdout.write(
                            f"geocode_trass_suministros (arcgis): {idx}/{len(pending)} procesados ({updated} ok)..."
                        )
            if to_update:
                TrassSuministro.objects.bulk_update(
                    to_update, ["geom", "geocode_status", "geocode_source"]
                )
            self.stdout.write(
                self.style.SUCCESS(
                    f"geocode_trass_suministros (arcgis): {updated}/{len(pending)} geocodificados ({not_found} not_found)."
                )
            )
            return

        import requests

        updated = 0
        url = options["nominatim_url"]
        for s in pending:
            query = _build_query(s)
            try:
                resp = requests.get(
                    url, params={"q": query, "format": "json", "limit": 1}, timeout=10
                )
                resp.raise_for_status()
                items = resp.json()
                if items:
                    lat = float(items[0]["lat"])
                    lon = float(items[0]["lon"])
                    if _is_valid_peru_coord(lat, lon):
                        s.geom = f"SRID=4326;POINT({lon:.6f} {lat:.6f})"
                        s.geocode_status = "ok"
                        s.geocode_source = "nominatim"
                        s.save(update_fields=["geom", "geocode_status", "geocode_source"])
                        updated += 1
                        continue
                s.geocode_status = "not_found"
                s.save(update_fields=["geocode_status"])
            except Exception as exc:
                raise CommandError(f"Error consultando Nominatim: {exc}") from exc

        self.stdout.write(
            self.style.SUCCESS(f"geocode_trass_suministros: {updated}/{len(pending)} actualizados.")
        )
