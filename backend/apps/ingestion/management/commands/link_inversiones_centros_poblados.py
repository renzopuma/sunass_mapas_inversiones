from django.core.management.base import BaseCommand, CommandError

from apps.core.models import InvestmentProject
from apps.ingestion.linking import link_scope


class Command(BaseCommand):
    help = "Relaciona inversiones activas con centros poblados por UBIGEO o proximidad."

    def add_arguments(self, parser):
        parser.add_argument("--scope-key", default="", help="Ámbito MEF; vacío usa el último ámbito cargado.")
        parser.add_argument("--distance-m", type=int, default=10000)

    def handle(self, *args, **options):
        if options["distance_m"] <= 0:
            raise CommandError("--distance-m debe ser mayor que cero.")
        scope = options["scope_key"] or InvestmentProject.objects.order_by("-last_seen_at").values_list("scope_key", flat=True).first()
        if not scope:
            raise CommandError("No existen inversiones cargadas.")
        result = link_scope(scope, options["distance_m"])
        self.stdout.write(self.style.SUCCESS(
            f"Relaciones creadas: {result['links']} para {result['projects']} proyectos "
            f"({result['projects_with_geometry']} con geometría, "
            f"{result['projects_without_geometry']} sin geometría)."
        ))
