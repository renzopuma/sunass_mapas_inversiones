"""Geocodificación pluggable por lotes para TrassSuministro.geom (Propuesta 1 Nivel 2)."""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from apps.trass.models import TrassSuministro


class Command(BaseCommand):
    help = "Geocodifica direcciones de TrassSuministro (interfaz pluggable: noop|nominatim)."

    def add_arguments(self, parser):
        parser.add_argument("--provider", choices=("noop", "nominatim"), default="noop")
        parser.add_argument("--limit", type=int, default=100)
        parser.add_argument("--nominatim-url", default="http://localhost:8080/search")

    def handle(self, *args, **options):
        provider = options["provider"]
        limit = max(1, options["limit"])
        pending = list(
            TrassSuministro.objects.filter(geom__isnull=True, geocode_status="pending")
            .exclude(dir_sum="")
            .select_related("ubigeo")[:limit]
        )
        if provider == "noop":
            self.stdout.write(
                self.style.SUCCESS(
                    f"geocode_trass_suministros (noop): {len(pending)} suministros pendientes listos."
                )
            )
            return

        import requests

        updated = 0
        url = options["nominatim_url"]
        for s in pending:
            parts = [s.dir_sum]
            if s.ubigeo:
                parts.extend([s.ubigeo.des_dst, s.ubigeo.des_prv, s.ubigeo.des_dpt, "PERU"])
            query = ", ".join(p for p in parts if p)
            try:
                resp = requests.get(
                    url, params={"q": query, "format": "json", "limit": 1}, timeout=10
                )
                resp.raise_for_status()
                items = resp.json()
                if items:
                    lat = float(items[0]["lat"])
                    lon = float(items[0]["lon"])
                    if -19.0 <= lat <= 0.5 and -82.0 <= lon <= -68.0:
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
