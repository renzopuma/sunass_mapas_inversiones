"""Comando de gestión Django para vincular inversiones CUI con centros poblados (Oleada 3).

Cascada:
1. Reglas estrictas (Pista A) -> Si dan exactamente 1 CCPP: Nivel A.
2. Proponente LLM (Pista B) -> Si dan 0 o >= 2 CCPP: propone candidatos con json_schema.
3. Verificador JEV (Pista C) -> Evalúa cada propuesta con Noul en 2 órdenes barajados.
   - Ambas órdenes aceptan: Nivel B
   - Órdenes discrepan: Nivel C (revisar=True)
   - Ambas rechazan: Nivel D (no verificado, baja de nivel)

Reglas de seguridad:
- Por defecto corre en --dry-run (no escribe en BD).
- Si se desactiva dry-run (--no-dry-run / --aplicar), SOLO escribe en core_projectlink_v3.
- NUNCA escribe en core_projectcentropoblado ni altera datos en producción.
- La clave de OpenRouter se lee de la variable de entorno OPENROUTER_API_KEY.
"""
from django.core.management.base import BaseCommand
from apps.core.models import InvestmentProject
from apps.core.linking.orquestador import (
    formatear_reporte,
    guardar_links_en_db,
    orquestar_lote,
)


class Command(BaseCommand):
    help = (
        "Vincula inversiones CUI con CCPP usando cascada A->B->C (Reglas + LLM + Verificador JEV). "
        "Por defecto se ejecuta en modo --dry-run sin persistir datos."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=True,
            help="Ejecuta en modo simulación sin persistir en BD (por defecto: True).",
        )
        parser.add_argument(
            "--no-dry-run",
            dest="dry_run",
            action="store_false",
            help="Desactiva dry-run y persiste vínculos en core_projectlink_v3.",
        )
        parser.add_argument(
            "--aplicar",
            dest="dry_run",
            action="store_false",
            help="Alias de --no-dry-run para aplicar los vínculos en core_projectlink_v3.",
        )
        parser.add_argument(
            "--limite",
            type=int,
            default=None,
            help="Límite máximo de inversiones (CUIs) a procesar.",
        )
        parser.add_argument(
            "--ubigeo",
            type=str,
            default=None,
            help="Filtra inversiones por UBIGEO (código exacto o prefijo departmental/provincial).",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        limite = options["limite"]
        ubigeo = options["ubigeo"]

        self.stdout.write(
            self.style.NOTICE(
                f"Iniciando vincular_v3 (dry-run={dry_run}, limite={limite}, ubigeo={ubigeo})..."
            )
        )

        from django.db.models import Q
        from apps.core.linking.normalizar import normalizar_inversion

        qs = (
            InvestmentProject.objects.filter(active=True)
            .exclude(ubigeo="")
            .filter(
                Q(funcion__icontains="SANEAMIENTO")
                | Q(nombre__icontains="SANEAMIENTO")
                | Q(nombre__icontains="AGUA POTABLE")
                | Q(raw_payload__NOM_FUNCIO__iexact="SANEAMIENTO")
            )
            .order_by("codigo_inversion")
        )
        if ubigeo:
            qs = qs.filter(ubigeo__startswith=ubigeo)

        vistos = set()
        lote_cuis = []
        for p in qs.iterator():
            d = normalizar_inversion(p)
            cui = d["cui"].strip()
            if not cui or cui in vistos or d["tipo"] == "OTRO":
                continue
            vistos.add(cui)
            lote_cuis.append({"cui": cui, "texto": d["texto"], "ubigeo": d["ubigeo"]})
            if limite and len(lote_cuis) >= limite:
                break

        self.stdout.write(f"Inversiones seleccionadas para procesamiento: {len(lote_cuis)}")

        # Orquestar cascada
        links, reporte = orquestar_lote(lote_cuis=lote_cuis)

        # Mostrar reporte estructurado
        texto_reporte = formatear_reporte(reporte)
        self.stdout.write(texto_reporte)

        # Persistencia en BD
        if not dry_run:
            self.stdout.write(
                self.style.WARNING(
                    "Modo ejecución activa: escribiendo EXCLUSIVAMENTE en core_projectlink_v3..."
                )
            )
            guardados = guardar_links_en_db(links)
            self.stdout.write(
                self.style.SUCCESS(
                    f"Se guardaron/actualizaron {len(links)} vínculos ({guardados} nuevos) en core_projectlink_v3."
                )
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    "Modo --dry-run completado: no se realizaron modificaciones en la base de datos."
                )
            )
